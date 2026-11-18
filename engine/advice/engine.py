"""Движок рекомендаций: правила (configs/advice_rules.yaml) × факты бизнеса (engine/advice/facts.py) -> действия (actions) и тревоги (alerts).

Приоритет = эффект (₽, середина диапазона) × вес срочности × доверие. Доверие = доверие к правилу × достоверность данных
(длина истории продаж). Если эффект в рублях оценить нельзя, берётся условный вес defaults.qualitative_effect_rub.
Повторы: у бизнеса не бывает двух открытых действий с одним rule_id; после «Сделано» / «Не актуально» правило молчит
cooldown_days; «Отложить» скрывает действие до даты. Открытое действие, чьё условие перестало выполняться, получает
статус obsolete. Записи налогового модуля (rule_id tax_switch_<из>_<в>) продолжаются, а не дублируются.
Задача очереди advice_recompute ставится после изменения фактов (прогноз, налоги, события) и каждую ночь.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import Action, Alert, Business
from engine.advice import expr, facts as F
from engine.business import jobs
from engine.config import CONFIGS_DIR

log = logging.getLogger("advice.engine")
RULES_PATH = CONFIGS_DIR / "advice_rules.yaml"
CATEGORIES = ["сезон", "закупки", "цены", "издержки", "налоги", "кредиты и деньги", "господдержка", "смежные ниши", "данные"]
URGENCIES = ["сейчас", "в этом месяце", "в квартале"]
EFFECT_NOTE = "Оценка, а не гарантия: расчёт по вашим данным и прогнозам CiVion, реальный результат может отличаться."
FORMATS = {"rub", "int", "pct", "frac", "num1", "date", "month", "month_in", "text"}
_PH = re.compile(r"\{([^{}|]+?)(?:\|(\w+))?\}")
_OPT = re.compile(r"\[\[(.+?)::(.+?)\]\]", re.S)
MONTH_NOM = F.MONTHS_RU
MONTH_IN = ["январе", "феврале", "марте", "апреле", "мае", "июне", "июле", "августе", "сентябре", "октябре", "ноябре", "декабре"]


class RuleError(ValueError):
    """Ошибка в каталоге правил."""


# ---------------------------------------------------------------- каталог

def _validate(rule: dict, seen: set[str]) -> None:
    rid = rule.get("id")
    if not rid or rid in seen:
        raise RuleError(f"правило без id или с повторным id: {rid!r}")
    seen.add(rid)
    if rule.get("category") not in CATEGORIES:
        raise RuleError(f"{rid}: неизвестная категория {rule.get('category')!r}")
    urg = rule.get("urgency", "")
    if not urg.startswith("=") and urg not in URGENCIES:
        raise RuleError(f"{rid}: неизвестная срочность {urg!r}")
    for k in ("title", "text", "when", "sources"):
        if not rule.get(k):
            raise RuleError(f"{rid}: нет поля {k}")
    exprs: list[str] = []
    w = rule["when"]
    exprs += w if isinstance(w, list) else [w]
    exprs += list((rule.get("vars") or {}).values())
    eff = rule.get("effect_rub")
    if eff is not None:
        if isinstance(eff, str):
            eff = [eff]
        if len(eff) not in (1, 2):
            raise RuleError(f"{rid}: effect_rub – одно выражение или пара")
        exprs += eff
    for k in ("due", "rule_id_from"):
        if rule.get(k):
            exprs.append(rule[k])
    if urg.startswith("="):
        exprs.append(urg[1:])
    for e in exprs:
        try:
            expr.compile_expr(str(e))
        except expr.UnsafeExpression as err:
            raise RuleError(f"{rid}: небезопасное выражение {e!r}: {err}") from None
    for tpl in (rule["title"], rule["text"]):
        for m in _OPT.finditer(tpl):
            expr.compile_expr(m.group(1))
        for m in _PH.finditer(_OPT.sub(lambda m: m.group(2), tpl)):
            if m.group(1) not in ("effect_text", "effect_lo", "effect_hi", "due_date"):
                try:
                    expr.compile_expr(m.group(1))
                except expr.UnsafeExpression as err:
                    raise RuleError(f"{rid}: небезопасный шаблон {m.group(1)!r}: {err}") from None
            if m.group(2) and m.group(2) not in FORMATS:
                raise RuleError(f"{rid}: неизвестный формат {m.group(2)!r}")


def load_catalogue(path: Path | None = None) -> dict:
    with open(path or RULES_PATH, encoding="utf-8") as fh:
        cat = yaml.safe_load(fh)
    seen: set[str] = set()
    for r in cat["rules"]:
        _validate(r, seen)
    return cat


@lru_cache(maxsize=1)
def _cached(mtime: float) -> dict:
    return load_catalogue()


def catalogue() -> dict:
    return _cached(RULES_PATH.stat().st_mtime)


def rules() -> list[dict]:
    return catalogue()["rules"]


def rule_counts() -> dict[str, int]:
    out = {c: 0 for c in CATEGORIES}
    for r in rules():
        out[r["category"]] += 1
    return out


# ---------------------------------------------------------------- форматирование

def _rub(v: float) -> str:
    return f"{round(v):,}".replace(",", " ") + " ₽"


def fmt(value: Any, f: str | None) -> str:
    if value is None:
        return "н/д"
    if f is None or f == "text":
        if isinstance(value, date):
            return f"{value:%d.%m.%Y}"
        if isinstance(value, float):
            return f"{value:.1f}"
        if isinstance(value, list):
            return ", ".join(str(x) for x in value)
        return str(value)
    if f == "rub":
        return _rub(float(value))
    if f == "int":
        return f"{round(float(value))}"
    if f == "pct":
        return f"{float(value):.0f}%"
    if f == "frac":
        return f"{float(value) * 100:.0f}%"
    if f == "num1":
        return f"{float(value):.1f}".replace(".0", "") if abs(float(value)) >= 10 else f"{float(value):.1f}"
    if f == "date":
        return f"{value:%d.%m.%Y}" if isinstance(value, date) else str(value)
    if f in ("month", "month_in"):
        m = value.month if isinstance(value, date) else int(value)
        return (MONTH_NOM if f == "month" else MONTH_IN)[m - 1] + (f" {value.year}" if isinstance(value, date) else "")
    return str(value)


def render(tpl: str, env: dict[str, Any], today: date) -> str:
    def opt(m: re.Match) -> str:
        try:
            return m.group(2) if expr.evaluate(m.group(1), env, today) else ""
        except (expr.Unavailable, expr.UnsafeExpression):
            return ""
    s = _OPT.sub(opt, tpl)

    def ph(m: re.Match) -> str:
        try:
            v = expr.evaluate(m.group(1), env, today)
        except expr.Unavailable:
            v = None
        return fmt(v, m.group(2))
    return _PH.sub(ph, s)


# ---------------------------------------------------------------- вычисление правила

@dataclass
class Candidate:
    rule_id: str
    base_id: str
    category: str
    urgency: str
    title: str
    text: str
    effect_lo: float | None
    effect_hi: float | None
    due: date
    priority: float
    confidence: float
    cooldown_days: int
    explanation: dict = field(default_factory=dict)

    @property
    def effect_mid(self) -> float | None:
        return None if self.effect_lo is None else (self.effect_lo + self.effect_hi) / 2


def data_confidence(facts: F.Facts) -> tuple[float, str]:
    n = facts.get("rev.history_months") or 0
    if n >= 24:
        return 1.0, f"история продаж {n} мес."
    if n >= 12:
        return 0.9, f"история продаж {n} мес."
    if n >= 6:
        return 0.75, f"история продаж {n} мес. (мало)"
    return 0.6, f"история продаж {n} мес. (очень мало)"


def effect_text(lo: float | None, hi: float | None) -> str:
    if lo is None:
        return "оценить в рублях нельзя"
    if hi - lo <= max(1000.0, 0.08 * hi):
        return f"около {_rub((lo + hi) / 2)}"
    return f"от {_rub(lo)} до {_rub(hi)}"


def _json_val(v: Any) -> Any:
    if isinstance(v, date):
        return v.isoformat()
    return v


def build_env(facts: F.Facts) -> dict[str, Any]:
    ns = facts.to_env()
    roots = {k.split(".", 1)[0] for k in facts.values}
    return {r: getattr(ns, r) for r in roots}


def evaluate_rule(rule: dict, facts: F.Facts, env: dict[str, Any] | None = None) -> Candidate | None:
    """Кандидат-действие по правилу или None, если условие не выполнено (или нужных фактов нет)."""
    cfg = catalogue()["defaults"]
    today = facts.today
    env = dict(env if env is not None else build_env(facts))
    for name, src in (rule.get("vars") or {}).items():
        try:
            env[name] = expr.evaluate(str(src), env, today)
        except expr.Unavailable:
            env[name] = None
    conds = rule["when"] if isinstance(rule["when"], list) else [rule["when"]]
    try:
        if not all(bool(expr.evaluate(str(c), env, today)) for c in conds):
            return None
    except expr.Unavailable:
        return None
    rid = rule["id"]
    if rule.get("rule_id_from"):
        try:
            rid = str(expr.evaluate(rule["rule_id_from"], env, today) or rule["id"])
        except expr.Unavailable:
            rid = rule["id"]
    urg = rule["urgency"]
    if urg.startswith("="):
        try:
            urg = expr.evaluate(urg[1:], env, today)
        except expr.Unavailable:
            urg = "в квартале"
        if urg not in URGENCIES:
            urg = "в квартале"
    lo = hi = None
    eff = rule.get("effect_rub")
    if eff is not None:
        parts = [eff] if isinstance(eff, str) else list(eff)
        try:
            vals = [abs(float(expr.evaluate(str(p), env, today))) for p in parts]
            lo, hi = min(vals), max(vals)
            lo, hi = round(lo, -2), round(hi, -2)
            if hi <= 0:
                lo = hi = None
        except (expr.Unavailable, TypeError, ValueError):
            lo = hi = None
    due = None
    if rule.get("due"):
        try:
            due = expr.evaluate(rule["due"], env, today)
        except expr.Unavailable:
            due = None
    if not isinstance(due, date):
        due = today + timedelta(days=int(cfg["due_days"][urg]))
    due = max(due, today)
    env.update({"effect_lo": lo, "effect_hi": hi, "effect_text": effect_text(lo, hi), "due_date": due})
    try:
        title = render(rule["title"], env, today)
        text = render(rule["text"], env, today)
    except Exception as e:      # noqa: BLE001  кривой шаблон одного правила не должен ронять остальные
        log.warning("advice_render_failed  rule=%s %s", rule["id"], e)
        return None
    title = title if len(title) <= 250 else title[:247] + "…"
    dconf, dnote = data_confidence(facts)
    conf = float(rule.get("confidence", cfg["confidence"])) * dconf
    mid = cfg["qualitative_effect_rub"] if lo is None else (lo + hi) / 2
    prio = mid * float(cfg["urgency_weight"][urg]) * conf
    used = []
    for key in rule["sources"]:
        if key in facts.values:
            m = facts.meta[key]
            used.append({"key": key, "label": m["label"], "value": _json_val(facts.values[key]),
                         "display": F.display(facts.values[key], m["unit"]), "source": m["source"]})
    expl = {"rule": rule["id"], "facts": used, "when": conds if len(conds) > 1 else conds[0],
            "effect_formula": eff, "effect_note": EFFECT_NOTE,
            "confidence": {"rule": float(rule.get("confidence", cfg["confidence"])), "data": dconf, "data_note": dnote, "total": round(conf, 3)},
            "priority": round(prio, 1), "overlap_group": rule.get("overlap_group")}
    return Candidate(rule_id=rid, base_id=rule["id"], category=rule["category"], urgency=urg, title=title, text=text, effect_lo=lo,
                     effect_hi=hi, due=due, priority=prio, confidence=conf, cooldown_days=int(rule.get("cooldown_days", cfg["cooldown_days"])),
                     explanation=expl)


def evaluate_all(facts: F.Facts, rule_list: list[dict] | None = None) -> list[Candidate]:
    env = build_env(facts)
    out = []
    for r in (rule_list if rule_list is not None else rules()):
        c = evaluate_rule(r, facts, env)
        if c is not None:
            out.append(c)
    out.sort(key=lambda c: (-c.priority, c.rule_id))
    return out


# ---------------------------------------------------------------- запись в базу

def _now() -> datetime:
    return datetime.now(UTC)


def _aware(dt: datetime | None) -> datetime | None:
    return None if dt is None else (dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt)


def _dec(v: float | None) -> Decimal | None:
    return None if v is None else Decimal(str(round(v, 2)))


def _fill(a: Action, c: Candidate) -> None:
    a.category, a.urgency, a.title, a.text = c.category, c.urgency, c.title, c.text
    a.effect_low, a.effect_high = _dec(c.effect_lo), _dec(c.effect_hi)
    a.effect_rub = _dec(c.effect_mid)
    a.due, a.priority, a.confidence, a.explanation = c.due, round(c.priority, 1), round(c.confidence, 3), c.explanation
    a.updated_at = _now()


def _alert_for(db: Session, business_id: int, rid: str) -> Alert | None:
    for al in db.scalars(select(Alert).where(Alert.business_id == business_id, Alert.kind == "advice", Alert.done_at.is_(None))):
        if any(s.get("rule_id") == rid for s in (al.sources or [])):
            return al
    return None


def _sync_alert(db: Session, a: Action) -> None:
    al = _alert_for(db, a.business_id, a.rule_id)
    if a.status != "open" or a.urgency != "сейчас":
        if al is not None:
            al.done_at = _now()
        return
    mid = float(a.effect_rub) if a.effect_rub is not None else 0.0
    if al is None:
        al = Alert(business_id=a.business_id, kind="advice")
        db.add(al)
    al.severity = "high" if mid >= 100_000 else "warn"
    al.title = a.title[:255]
    al.body = a.text
    al.amount_rub = a.effect_rub
    al.action = f"Срок: до {a.due:%d.%m.%Y}." if a.due else None
    srcs = [{"rule_id": a.rule_id}] + [{"source": f["source"], "label": f["label"]} for f in ((a.explanation or {}).get("facts") or [])[:3]]
    al.sources = srcs


def sync(db: Session, business_id: int, cands: list[Candidate], today: date | None = None) -> dict:
    """Записать кандидатов в actions: создать, обновить, отложить по правилам повторов, закрыть устаревшие."""
    today = today or date.today()
    now = _now()
    rows = list(db.scalars(select(Action).where(Action.business_id == business_id)))
    by_rule: dict[str, list[Action]] = {}
    for a in rows:
        by_rule.setdefault(a.rule_id, []).append(a)
    created = refreshed = reopened = skipped = 0
    keep: set[str] = set()
    for c in cands:
        keep.add(c.rule_id)
        group = sorted(by_rule.get(c.rule_id, []), key=lambda a: -a.id)
        open_ = next((a for a in group if a.status == "open"), None)
        if open_ is not None:
            _fill(open_, c)
            refreshed += 1
            _sync_alert(db, open_)
            continue
        snoozed = next((a for a in group if a.status == "snoozed"), None)
        if snoozed is not None:
            if snoozed.snoozed_until and snoozed.snoozed_until > today:
                skipped += 1
                continue
            snoozed.status, snoozed.snoozed_until = "open", None
            _fill(snoozed, c)
            reopened += 1
            _sync_alert(db, snoozed)
            continue
        closed = next((a for a in group if a.status in ("done", "dismissed")), None)
        if closed is not None:
            ref = _aware(closed.closed_at) or _aware(closed.updated_at) or now
            if (now - ref).days < c.cooldown_days:
                skipped += 1
                continue
        a = Action(business_id=business_id, rule_id=c.rule_id, status="open", title=c.title, created_at=now)
        _fill(a, c)
        db.add(a)
        db.flush()
        created += 1
        _sync_alert(db, a)
    static_ids = {r["id"] for r in rules() if not r.get("rule_id_from")}
    obsolete = 0
    for a in rows:
        if a.status == "open" and a.rule_id in static_ids and a.rule_id not in keep:
            a.status, a.closed_at, a.status_reason, a.updated_at = "obsolete", now, "условие правила больше не выполняется", now
            _sync_alert(db, a)
            obsolete += 1
    db.commit()
    return {"created": created, "refreshed": refreshed, "reopened": reopened, "skipped": skipped, "obsolete": obsolete}


def recompute(db: Session, business_id: int, today: date | None = None) -> dict | None:
    biz = db.get(Business, business_id)
    if biz is None:
        return None
    facts = F.build(db, biz, today)
    cands = evaluate_all(facts)
    res = sync(db, business_id, cands, facts.today)
    res.update({"business_id": business_id, "candidates": len(cands)})
    log.info("advice_recompute  business=%s %s", business_id, res)
    return res


# ---------------------------------------------------------------- статусы и чтение

def set_status(db: Session, a: Action, status: str, until: date | None = None, reason: str | None = None) -> Action:
    now = _now()
    if status == "snoozed":
        a.status, a.snoozed_until, a.status_reason = "snoozed", until, None
    elif status in ("done", "dismissed"):
        a.status, a.closed_at, a.snoozed_until = status, now, None
        a.status_reason = reason if status == "dismissed" else None
    elif status == "open":
        a.status, a.closed_at, a.snoozed_until, a.status_reason = "open", None, None, None
    else:
        raise ValueError(status)
    a.updated_at = now
    _sync_alert(db, a)
    db.commit()
    return a


def to_dict(a: Action, full: bool = False) -> dict:
    out = {"id": a.id, "business_id": a.business_id, "rule_id": a.rule_id,
           "category": a.category or ("налоги" if a.rule_id.startswith("tax_") else "данные"), "urgency": a.urgency or "в квартале",
           "title": a.title, "text": a.text, "status": a.status,
           "effect_rub": float(a.effect_rub) if a.effect_rub is not None else None,
           "effect_low": float(a.effect_low) if a.effect_low is not None else None,
           "effect_high": float(a.effect_high) if a.effect_high is not None else None,
           "due": a.due.isoformat() if a.due else None, "priority": a.priority, "confidence": a.confidence,
           "snoozed_until": a.snoozed_until.isoformat() if a.snoozed_until else None, "status_reason": a.status_reason,
           "created_at": a.created_at.isoformat() if a.created_at else None,
           "closed_at": a.closed_at.isoformat() if a.closed_at else None,
           "effect_note": EFFECT_NOTE if a.effect_rub is not None else None}
    if full:
        out["explanation"] = a.explanation
    return out


def list_actions(db: Session, business_id: int, view: str = "plan", category: str | None = None, today: date | None = None) -> list[Action]:
    """view: plan – открытые и отложенные; history – выполненные и отклонённые. Порядок: срочность, затем приоритет."""
    today = today or date.today()
    q = select(Action).where(Action.business_id == business_id)
    rows = list(db.scalars(q))
    if view == "history":
        rows = [a for a in rows if a.status in ("done", "dismissed")]
        rows.sort(key=lambda a: _aware(a.closed_at) or _now(), reverse=True)
    else:
        rows = [a for a in rows if a.status in ("open", "snoozed")]
        rows.sort(key=lambda a: (a.status != "open", URGENCIES.index(a.urgency) if a.urgency in URGENCIES else 9, -(a.priority or 0)))
    if category:
        rows = [a for a in rows if a.category == category]
    return rows


def group_of(a: Action) -> str | None:
    return (a.explanation or {}).get("overlap_group")


def group_open(rows: list[Action]) -> list[dict]:
    """Открытые действия -> главные действия групп-альтернатив. В группе главное – с наибольшим приоритетом, остальные лежат в
    alternatives (остаются действиями со своими кнопками). Эффект группы – максимум по членам, а не сумма."""
    groups: dict[str, list[Action]] = {}
    for a in rows:
        groups.setdefault(group_of(a) or f"_single_{a.id}", []).append(a)
    out = []
    for members in groups.values():
        members.sort(key=lambda a: (-(a.priority or 0), a.id))
        d = to_dict(members[0])
        d["overlap_group"] = group_of(members[0])
        d["alternatives"] = [to_dict(x) for x in members[1:]]
        for k, src in (("group_effect_rub", "effect_rub"), ("group_effect_low", "effect_low"), ("group_effect_high", "effect_high")):
            vals = [float(getattr(x, src)) for x in members if getattr(x, src) is not None]
            d[k] = max(vals) if vals else None
        out.append(d)
    return out


def _urg_idx(d: dict) -> int:
    return URGENCIES.index(d["urgency"]) if d["urgency"] in URGENCIES else 9


def plan_view(db: Session, business_id: int, category: str | None = None) -> dict:
    """План: главные действия групп по срочности и приоритету, затем отложенные; итог – только по главным (оценка)."""
    rows = list(db.scalars(select(Action).where(Action.business_id == business_id)))
    primaries = group_open([a for a in rows if a.status == "open"])
    primaries.sort(key=lambda d: (_urg_idx(d), -(d["priority"] or 0)))
    snoozed = [dict(to_dict(a), alternatives=[], overlap_group=group_of(a)) for a in rows if a.status == "snoozed"]
    snoozed.sort(key=lambda d: d["snoozed_until"] or "")
    counts = {c: sum(1 for d in primaries if d["category"] == c) for c in CATEGORIES}
    vals = [d["group_effect_rub"] for d in primaries if d["group_effect_rub"] is not None]
    items = primaries + snoozed
    if category:
        items = [d for d in items if d["category"] == category]
    return {"items": items, "counts": counts, "total_effect_rub": round(sum(vals), -2) if vals else None,
            "total_note": "Оценка: сумма по главным действиям каждой группы; альтернативы друг к другу не прибавляются и не гарантируют результат."}


def top_actions(db: Session, business_id: int, n: int = 3) -> list[dict]:
    """Главные действия недели: не больше одного из группы-альтернатив; «сейчас» выше, если его эффект не меньше половины
    наибольшего эффекта среди кандидатов."""
    rows = list(db.scalars(select(Action).where(Action.business_id == business_id, Action.status == "open")))
    prim = group_open(rows)
    mids = [d["effect_rub"] for d in prim if d["effect_rub"] is not None]
    ref = max(mids) if mids else None
    qual = catalogue()["defaults"]["qualitative_effect_rub"]

    def key(d: dict) -> tuple:
        mid = d["effect_rub"] if d["effect_rub"] is not None else qual
        near = ref is None or mid >= 0.5 * ref
        return (0 if (d["urgency"] == "сейчас" and near) else 1, -(d["priority"] or 0))
    prim.sort(key=key)
    return prim[:n]


# ---------------------------------------------------------------- очередь

@jobs.handler("advice_recompute")
def _job_advice(db: Session, payload: dict) -> None:
    recompute(db, int(payload["business_id"]))


def enqueue(db: Session, business_id: int) -> None:
    jobs.enqueue(db, "advice_recompute", {"business_id": business_id}, dedupe=True)
