"""События для бизнеса: значимость (relevance), влияние в ₽, лента, «Пульс», тревоги. Задача очереди score_events.

Значимость события для бизнеса (0..1) = сумма вкладов с весами из configs/events.yaml:
  регион       – регион бизнеса назван в событии (1), событие общероссийское (country_region_credit), другой регион (0);
  ОКВЭД        – основной вид деятельности совпал по коду из словаря (1.0) или по сходству e5 (0.6), дополнительный (0.7 от этого),
                 смежная ниша (adjacent_credit); события «для всех» (налоги, ставка, ЧС…) – общий вклад 0.4;
  фактор       – чувствительность бизнеса к фактору события: оценка в ₽ при типовом сдвиге относительно 0,5% годовой выручки;
                 для налогов и господдержки – 0.6 (касаются любого МСП), для санкций – доля импорта из анкеты;
  сила         – сила события 1..3;
  свежесть     – 2^(−возраст / полураспад).
Показываются события со значимостью не ниже min_show, тревога (alerts) – выше alert при силе не ниже alert_min_strength.
Тревога одна на историю: повтор определяется по id события и по ссылкам из also_in.
"""

from __future__ import annotations

import base64
import logging
import re
from functools import lru_cache
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import Alert, Business, BusinessProfile
from engine.business import jobs
from engine.business import service as bsvc
from engine.business.series import load_data
from engine.config import load_config
from engine.events import impact, kinds, okved, regions, store

log = logging.getLogger("events.service")
BROAD_KINDS = {"tax_law", "tariffs", "key_rate", "fx", "inflation", "labor", "sme_support", "emergency"}
FLAT_FACTOR = {"tax_law": 0.3, "sme_support": 0.4, "tariffs": 0.4, "labor": 0.3}
TAX_SPECIFIC = re.compile(r"УСН|ПСН|АУСН|НПД|НДС|страхов\w* взнос|\bИП\b|самозанят|малого|предпринимател|бизнес|патент|торговл|розниц|маркетплейс", re.I)
SOCIAL = re.compile(r"соцвыплат|пенси|пособи|выплат\w* (?:семьям|пенсионер)", re.I)
INDIVIDUALS = re.compile(r"физлиц|ИИС|граждан|пенси|вычет|физическ\w* лиц", re.I)
IMPORT_SPECIFIC = re.compile(r"импорт|ввоз|пошлин|параллельн|поставк|запрет\w* на (?:ввоз|продаж)|логист", re.I)
SCORE_STORE_MIN = 0.15


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


# ---------------------------------------------------------------- контекст бизнеса

def business_ctx(db: Session, biz: Business) -> impact.BizCtx:
    ctx = impact.BizCtx(business_id=biz.id, okved_main=biz.okved_main, okved_extra=list(biz.okved_extra or []),
                        region_code=biz.region_code, region_name=regions.region_name(biz.region_code) if biz.region_code else "",
                        tax_regime=biz.tax_regime)
    try:
        from engine.niches import links
        lk = links.link_for(biz.okved_main) if biz.okved_main else None
        ctx.input_cat = tuple(lk.cpi_input) if lk else None
    except Exception:       # noqa: BLE001
        ctx.input_cat = None
    prof: BusinessProfile | None = db.get(BusinessProfile, biz.id)
    if prof is not None:
        ctx.import_share = float(prof.import_share) if prof.import_share is not None else None
        cr = prof.credit or {}
        ctx.floating_credit = float(cr.get("amount") or 0) if cr.get("floating") else 0.0
    try:
        data = load_data(db, biz.id)
        if data.revenue is not None and len(data.revenue) >= 3:
            fcs = bsvc._stored_forecasts(db, biz, data, compute_if_missing=False)
            ctx.inp = bsvc.sens_inputs(db, biz, data, fcs)
            ctx.macro = bsvc.macro_ctx(biz.region_code)
            ctx.annual_revenue = float(ctx.inp.revenue_month.sum()) if len(ctx.inp.revenue_month) else 0.0
        else:
            ctx.notes.append("Нет истории продаж за 3 месяца: влияние в рублях не считается, только качественная оценка.")
    except Exception as e:      # noqa: BLE001  без расчёта рублей лента всё равно работает
        log.warning("events_ctx_failed  business=%s %s", biz.id, e)
        ctx.notes.append("Расчёт в рублях временно недоступен.")
    try:
        from engine.niches import adjacency
        if biz.okved_main:
            ctx.adjacent = adjacency.adjacent(biz.okved_main)
    except Exception:       # noqa: BLE001  нет таблиц ниш – смежных ниш нет
        ctx.adjacent = []
    return ctx


# ---------------------------------------------------------------- значимость

def _okved_part(ctx: impact.BizCtx, ev: dict, w_adj: float, region_hit: bool = False) -> tuple[float, str | None]:
    kw, sim = ev.get("okveds") or [], ev.get("okveds_sim") or []
    if kw or sim:
        for codes, cred in ((kw, 1.0), (sim, 0.6)):
            if any(okved.matches(c, ctx.okved_main) for c in codes):
                return cred, "main"
        for codes, cred in ((kw, 0.7), (sim, 0.42)):
            if any(okved.matches(c, x) for c in codes for x in ctx.okved_extra):
                return cred, "extra"
        adj = [a["okved"] for a in ctx.adjacent]
        for codes, cred in ((kw, w_adj), (sim, w_adj * 0.6)):
            if any(okved.matches(c, a) for c in codes for a in adj):
                return cred, "adjacent"
        return 0.0, None
    if ev["kind"] in BROAD_KINDS:
        return (0.7 if region_hit else 0.25), "general"          # событие в вашем регионе касается всех видов деятельности в нём
    return 0.0, None


def _factor_part(ctx: impact.BizCtx, ev: dict, est: dict | None) -> float:
    kind = ev["kind"]
    if est is not None and est.get("ref_effect") is not None:
        if not est.get("applies", True):
            return 0.0
        base = ctx.annual_revenue * 0.005
        return min(1.0, est["ref_effect"] / base) if base > 0 else 0.0
    if kind in FLAT_FACTOR:
        if kind == "tax_law" and INDIVIDUALS.search(ev["title"]):
            return 0.1                 # налоги физлиц и инвестиционные вычеты малый бизнес не затрагивают
        extra = 0.4 if kind in ("tax_law", "sme_support") and TAX_SPECIFIC.search(ev["title"]) else 0.0
        return min(1.0, FLAT_FACTOR[kind] + extra)
    if kind == "import_sanctions":
        if not IMPORT_SPECIFIC.search(ev["title"]):
            return 0.0                 # санкции против лиц и учреждений бизнес напрямую не затрагивают
        return float(min(1.0, ctx.import_share)) if ctx.import_share else 0.2
    if kind in ("key_rate", "fx", "fuel_logistics", "inflation") and not ctx.can_quantify:
        return 0.3
    return 0.0


@lru_cache(maxsize=1)
def _appl() -> dict:
    a = load_config("events")["relevance"]["applicability"]
    rx = lambda lst: re.compile("|".join(lst), re.I)  # noqa: E731
    return {"common": rx(a["tax_common"]), "regimes": {k: rx(v) for k, v in a["tax_regimes"].items()}, "retail": rx(a["tax_retail"]),
            "sme": rx(a["sme_terms"]), "unrelated": rx(a["unrelated_industries"]), "pen": a["unrelated_penalty"], "generic": a["generic_penalty"]}


def applicability(ctx: impact.BizCtx, ev: dict, ok_m: str | None, reg_m: bool) -> tuple[float | None, float]:
    """Касается ли общероссийское событие этого бизнеса. -> (вклад «фактора» или None – не менять, множитель значимости).
    Налоги и господдержка: нужны слова своего режима или МСП; чужая отрасль штрафуется, если это не ваш ОКВЭД или смежная ниша.
    Цены конкретного товара: только если товар относится к вашему ОКВЭД, закупкам (cpi_input) или смежной нише."""
    a, kind, title = _appl(), ev["kind"], ev["title"]
    direct = ok_m in ("main", "extra", "adjacent") or reg_m
    if kind in ("tax_law", "sme_support"):
        if direct:
            return None, 1.0
        if a["unrelated"].search(title):
            return 0.0, a["pen"]
        regime = a["regimes"].get(ctx.tax_regime or "")
        retail = a["retail"].search(title) if (ctx.okved_main or "").startswith("47") else None
        ok = bool(a["sme"].search(title)) if kind == "sme_support" else bool(a["common"].search(title) or (regime and regime.search(title)) or retail)
        return (0.8, 1.0) if ok else (0.0, a["generic"])
    if kind == "inflation" and ev.get("factor") and SOCIAL.search(title):
        return 0.0, 0.0                            # индексация пособий и пенсий – не общая инфляция для бизнеса
    if kind == "inflation" and not ev.get("factor"):
        if ok_m in ("main", "extra") or reg_m:
            return None, 1.0
        try:
            from engine.niches import links
            cat = {x for c in (ev.get("okveds") or []) if links.link_for(c) for x in links.link_for(c).cpi_output}
        except Exception:       # noqa: BLE001
            cat = set()
        if cat & set(ctx.input_cat or ()):
            return 0.5, 1.0                        # товар из группы цен ваших закупок
        return 0.0, 0.0
    return None, 1.0


def score_event(ctx: impact.BizCtx, ev: dict, cfg: dict, now: datetime, est: dict | None = None) -> tuple[float, dict]:
    w = cfg["weights"]
    regs = ev.get("regions") or []
    if ctx.region_code and ctx.region_code in regs:
        reg, reg_m = 1.0, True
    elif not regs:
        reg, reg_m = cfg["country_region_credit"], False
    else:
        reg, reg_m = 0.0, False
    ok, ok_m = _okved_part(ctx, ev, cfg["adjacent_credit"], reg_m)
    fac = _factor_part(ctx, ev, est)
    fac_override, mult = applicability(ctx, ev, ok_m, reg_m)
    if fac_override is not None:
        fac = fac_override
    age_days = max(0.0, (now - datetime.fromisoformat(ev["published_at"].rstrip("Z"))).total_seconds() / 86400)
    rec = 0.5 ** (age_days / cfg["recency_half_life_days"])
    st = ev["strength"] / 3.0
    # региональное событие чужого региона не может быть значимым: гасим, а не просто не добавляем вклад
    gate = 0.0 if (regs and ctx.region_code and ctx.region_code not in regs and ev["kind"] not in ("key_rate", "fx")) else 1.0
    comp = {"region": round(reg, 3), "okved": round(ok, 3), "factor": round(fac, 3), "strength": round(st, 3), "recency": round(rec, 3)}
    score = gate * (w["region"] * reg + w["okved"] * ok + w["factor"] * fac + w["strength"] * st + w["recency"] * rec)
    score *= mult
    # событие без знака, без оценки в рублях и без совпадения по региону и виду деятельности – справочное: значимость ниже
    if ev.get("sign", 0) == 0 and est is None and not reg_m and ok_m not in ("main", "extra"):
        score *= 0.8
    parts = {"region_match": reg_m, "okved_match": ok_m if ok_m in ("main", "extra", "adjacent") else None, "components": comp}
    return round(score, 4), parts


def score_business(db: Session, business_id: int, now: datetime | None = None) -> dict:
    """Пересчитать значимость и влияние всех недавних событий для бизнеса, сохранить, создать тревоги."""
    biz = db.get(Business, business_id)
    if biz is None:
        store.replace_scores(business_id, [])
        return {"business_id": business_id, "scored": 0}
    cfg = load_config("events")["relevance"]
    now = now or _now()
    since = now - timedelta(days=int(cfg["recent_days"]) * 2)
    events = [e for e in store.read_events("published_at >= ? and kind <> 'other'", [since]) if e["strength"] > 0]
    ctx = business_ctx(db, biz)
    rows, alerts_made = [], 0
    for ev in events:
        est = None
        try:
            est = impact.estimate(ctx, ev)
        except Exception as e:      # noqa: BLE001  оценка одного события не должна ронять пересчёт
            log.warning("impact_failed  event=%s %s", ev["id"], e)
        score, parts = score_event(ctx, ev, cfg, now, est)
        if score < SCORE_STORE_MIN:
            continue
        imp = impact.build_text(ctx, ev, est, parts)
        imp["factor"] = ev.get("factor")
        imp["notes"] = ctx.notes[:1] if (est is None and ev.get("factor") and ctx.notes) else []
        rows.append({"business_id": business_id, "event_id": ev["id"], "score": score,
                     "components": {**parts["components"], "region_match": parts["region_match"], "okved_match": parts["okved_match"]},
                     "impact": imp, "published_at": datetime.fromisoformat(ev["published_at"].rstrip("Z")), "scored_at": now})
        if score >= cfg["alert"] and ev["strength"] >= cfg["alert_min_strength"]:
            alerts_made += _make_alert(db, biz, ev, score, imp)
    store.replace_scores(business_id, rows)
    db.commit()
    shown = sum(1 for r in rows if r["score"] >= cfg["min_show"])
    log.info("score_events  business=%s events=%s stored=%s shown=%s alerts=%s", business_id, len(events), len(rows), shown, alerts_made)
    return {"business_id": business_id, "scored": len(events), "stored": len(rows), "shown": shown, "alerts": alerts_made}


def _make_alert(db: Session, biz: Business, ev: dict, score: float, imp: dict) -> int:
    urls = {ev["url"], *(a["url"] for a in ev.get("also_in", []))}
    for a in db.scalars(select(Alert).where(Alert.business_id == biz.id, Alert.kind == "event")):
        have = {s.get("event_id") for s in (a.sources or [])} | {s.get("url") for s in (a.sources or [])}
        if ev["id"] in have or urls & have:
            return 0
    amount = imp.get("amount_rub")
    sev = "high" if (score >= 0.8 or (amount is not None and amount <= -50_000)) else "warn"
    db.add(Alert(business_id=biz.id, kind="event", severity=sev, title=ev["title"][:255], body=imp["text"],
                 amount_rub=abs(amount) if amount else None, action=None,
                 sources=[{"event_id": ev["id"], "url": ev["url"], "title": ev["title"], "source": ev["source"]}]
                 + [{"url": a["url"], "source": a["source"]} for a in ev.get("also_in", [])]))
    return 1


# ---------------------------------------------------------------- лента

def _card(ev: dict, sc: dict | None) -> dict:
    sources = [{"source": ev["source"], "url": ev["url"]}] + [{"source": a["source"], "url": a["url"]} for a in ev.get("also_in", [])]
    out = {"id": ev["id"], "title": ev["title"], "url": ev["url"], "published_at": ev["published_at"], "source": ev["source"],
           "sources": sources, "kind": ev["kind"], "kind_name": kinds.kind_name(ev["kind"]), "kind_prob": ev["kind_prob"],
           "regions": [{"code": c, "name": regions.region_name(c)} for c in ev["regions"]], "okveds": ev["okveds"],
           "sign": ev["sign"], "strength": ev["strength"], "confidence": ev["confidence"], "kind_raw": ev["kind_raw"]}
    if sc is not None:
        out["relevance"] = round(sc["score"], 3)
        out["relevance_parts"] = sc["components"]
        out["impact"] = sc["impact"]
    return out


def _encode(c: str) -> str:
    return base64.urlsafe_b64encode(c.encode()).decode().rstrip("=")


def _decode(c: str) -> str:
    return base64.urlsafe_b64decode(c + "=" * (-len(c) % 4)).decode()


def feed(db: Session, business_id: int | None, kind: str | None = None, region: str | None = None, q: str | None = None,
         cursor: str | None = None, limit: int = 20, sort: str = "time", days: int | None = None) -> dict:
    """Страница ленты. С бизнесом – только значимые для него события (с оценкой влияния); без – общая лента событий.
    sort: time (по времени, курсор – ключ последней записи) или relevance (по значимости, курсор – смещение)."""
    cfg = load_config("events")["relevance"]
    days = days or int(cfg["recent_days"])
    since = _now() - timedelta(days=days)
    scores: dict[str, dict] = {}
    if business_id is not None:
        rows = store.read_scores(business_id)
        if not rows and db.get(Business, business_id) is not None:
            score_business(db, business_id)
            rows = store.read_scores(business_id)
        scores = {r["event_id"]: r for r in rows if r["score"] >= cfg["min_show"]}
        evs = [e for e in store.read_events("published_at >= ?", [since]) if e["id"] in scores]
    else:
        evs = [e for e in store.read_events("published_at >= ?", [since]) if e["kind"] != "other" or kind == "other"]
    facets_src = evs
    if kind:
        evs = [e for e in evs if e["kind"] == kind]
    if region:
        evs = [e for e in evs if not e["regions"]] if region == "country" else [e for e in evs if region in e["regions"]]
    if q:
        ql = q.lower().replace("ё", "е")
        evs = [e for e in evs if ql in e["title"].lower().replace("ё", "е")
               or any(ql in a["title"].lower().replace("ё", "е") for a in e.get("also_in", []))]
    total = len(evs)
    if sort == "relevance" and business_id is not None:
        evs.sort(key=lambda e: (-scores[e["id"]]["score"], e["id"]))
        off = int(_decode(cursor)[2:]) if cursor and _decode(cursor).startswith("o:") else 0
        page, nxt = evs[off:off + limit], (_encode(f"o:{off + limit}") if off + limit < len(evs) else None)
    else:
        evs.sort(key=lambda e: (e["published_at"], e["id"]), reverse=True)
        if cursor and _decode(cursor).startswith("t:"):
            ts, _, last = _decode(cursor)[2:].partition("|")
            evs = [e for e in evs if (e["published_at"], e["id"]) < (ts, last)]
        page = evs[:limit]
        nxt = _encode(f"t:{page[-1]['published_at']}|{page[-1]['id']}") if page and len(evs) > limit else None
    kc: dict[str, int] = {}
    rc: dict[str, int] = {}
    for e in facets_src:
        kc[e["kind"]] = kc.get(e["kind"], 0) + 1
        for c in (e["regions"] or ["country"]):
            rc[c] = rc.get(c, 0) + 1
    return {"items": [_card(e, scores.get(e["id"])) for e in page], "next_cursor": nxt, "total": total,
            "facets": {"kinds": [{"id": k, "name": kinds.kind_name(k), "n": n} for k, n in sorted(kc.items(), key=lambda x: -x[1])],
                       "regions": [{"code": c, "name": "Вся страна" if c == "country" else regions.region_name(c), "n": n}
                                   for c, n in sorted(rc.items(), key=lambda x: -x[1])]},
            "business_id": business_id, "window_days": days}


def get_event(db: Session, event_id: str, business_id: int | None = None) -> dict | None:
    ev = store.get_event(event_id)
    if ev is None:
        return None
    sc = None
    if business_id is not None:
        sc = next((r for r in store.read_scores(business_id) if r["event_id"] == event_id), None)
        if sc is None and db.get(Business, business_id) is not None:
            score_business(db, business_id)
            sc = next((r for r in store.read_scores(business_id) if r["event_id"] == event_id), None)
    card = _card(ev, sc)
    card["also_in"] = ev.get("also_in", [])
    card["magnitude"] = ev.get("magnitude") or {}
    return card


def top_for_pulse(db: Session, biz: Business, n: int = 3, days: int = 7) -> list[dict]:
    """Три самых значимых события недели для «Пульса»."""
    res = feed(db, biz.id, sort="relevance", limit=50, days=days)
    return res["items"][:n]


# ---------------------------------------------------------------- очередь

def enqueue_all(db: Session) -> int:
    n = 0
    for bid in db.scalars(select(Business.id)):
        jobs.enqueue(db, "score_events", {"business_id": bid}, dedupe=True)
        n += 1
    return n


@jobs.handler("score_events")
def _job_score(db: Session, payload: dict) -> None:
    score_business(db, int(payload["business_id"]))
    jobs.enqueue(db, "advice_recompute", {"business_id": int(payload["business_id"])}, dedupe=True)

