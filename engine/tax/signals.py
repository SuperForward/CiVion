"""Сигналы налогового модуля: «Переплата» (выгоднее другой режим или форма) и «Порог» (выход за порог НДС или лимит режима).

«Переплата»: если другой допустимый режим или форма экономит не менее 30 000 ₽ в год и не менее 5% текущей нагрузки –
создаются запись в actions (rule_id tax_switch_<из>_<в>) и в alerts. Перейти на УСН можно только со следующего года
(уведомление до 31 декабря), поэтому сравнение для решения считается по правилам следующего года.
«Порог»: прогнозное пересечение порога НДС или лимита режима в ближайшие 12 месяцев (engine/tax/timeline.py)."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import Action, Alert, Business
from engine.tax import calc
from engine.tax import rules as R

log = logging.getLogger("tax.signals")
MIN_SAVING_RUB = 30_000
MIN_SAVING_SHARE = 0.05
HORIZON_MONTHS = 12
DISCLAIMER = "Ориентир, а не налоговая консультация: проверьте расчёт с бухгалтером."

FORM_SLUG = {"ИП": "ip", "ООО": "ooo"}
REGIME_SLUG = {"НПД": "npd", "УСН 6%": "usn6", "УСН 15%": "usn15", "АУСН": "ausn", "ПСН": "psn", "ОСНО": "osno"}


def slug(form: str, regime: str) -> str:
    return f"{FORM_SLUG[form]}_{REGIME_SLUG[regime]}"


def rule_id(cur: tuple[str, str], alt: tuple[str, str]) -> str:
    return f"tax_switch_{slug(*cur)}_{slug(*alt)}"


def switch_plan(cur: tuple[str, str], alt: tuple[str, str], today: date) -> dict:
    """Что сделать и до какого срока для перехода; due – дата или None."""
    (cf, _), (af, ar) = cur, alt
    steps: list[str] = []
    due: date | None = None
    norm = ""
    url = ""
    if af != cf:
        steps.append("Смена формы: зарегистрировать " + ("ИП" if af == "ИП" else "ООО") +
                     " (или закрыть прежнее лицо) – это перерегистрация, учтите договоры, лицензии, остатки и налоговые последствия закрытия.")
    year_next = today.year + 1
    if ar in ("УСН 6%", "УСН 15%"):
        due = date(today.year, 12, 31)
        steps.append(f"Подать уведомление о переходе на УСН ({ar}) в ИФНС до 31 декабря {today.year}: режим начнёт действовать с 1 января {year_next}.")
        norm, url = "п. 1 ст. 346.13 НК РФ", "https://www.consultant.ru/document/cons_doc_LAW_28165/d4ddf64a8dd3e5ca9a2357aabbf32bcf7abcc5f8/"
    elif ar == "ОСНО":
        due = date(year_next, 1, 15)
        steps.append(f"Если сейчас вы на УСН: уведомить ИФНС об отказе от УСН не позднее 15 января {year_next} (п. 6 ст. 346.13 НК РФ); "
                     "с НДС и налогом на прибыль (НДФЛ) придётся вести учёт.")
        norm, url = "п. 6 ст. 346.13 НК РФ", "https://www.consultant.ru/document/cons_doc_LAW_28165/d4ddf64a8dd3e5ca9a2357aabbf32bcf7abcc5f8/"
    elif ar == "АУСН":
        due = date(today.year, 12, 31)
        steps.append(f"Подать уведомление о переходе на АУСН через личный кабинет ФНС; для перехода с {year_next} года срок – до 31 декабря {today.year} "
                     "(срок и условия сверьте на ausn.nalog.gov.ru – в справочнике правил они не подтверждены).")
        norm, url = "Федеральный закон от 25.02.2022 N 17-ФЗ", "https://www.consultant.ru/document/cons_doc_LAW_501491/"
    elif ar == "ПСН":
        steps.append("Подать заявление на патент в ИФНС не позднее чем за 10 рабочих дней до начала его действия; стоимость патента проверьте "
                     "в калькуляторе ФНС для вашего региона.")
        norm, url = "ст. 346.45 НК РФ", "https://www.consultant.ru/document/cons_doc_LAW_28165/"
    elif ar == "НПД":
        steps.append("Зарегистрироваться как самозанятый в приложении «Мой налог» и уведомить ИФНС о прекращении УСН в течение месяца.")
        norm, url = "Федеральный закон от 27.11.2018 N 422-ФЗ", "https://npd.nalog.ru/faq/"
    return {"steps": steps, "deadline": due.isoformat() if due else None, "norm": norm, "source_url": url}


def decision(db: Session, biz: Business, inp: calc.TaxInput, today: date) -> dict | None:
    """Решение о смене режима: inp – вход на год вступления (следующий календарный год). None – текущий режим не задан."""
    cur = (biz.legal_form, biz.tax_regime)
    if cur[0] not in calc.FORMS or cur[1] not in calc.REGIMES:
        return None
    eff = inp.year
    comp = calc.compare(inp, cur)
    rows = {r["id"]: r for r in comp["rows"]}
    cur_row = rows.get(f"{cur[0]}|{cur[1]}")
    out: dict = {"year": eff, "current": {"id": f"{cur[0]}|{cur[1]}", "total": cur_row["total"] if cur_row else None,
                                          "eligible": cur_row["eligible"] if cur_row else None},
                 "signal": False, "disclaimer": DISCLAIMER}
    if not cur_row or cur_row["total"] is None:
        out["reason"] = "Текущий режим не рассчитан (недоступен или нужны данные)."
        return out
    alts = [r for r in comp["rows"] if r["id"] != cur_row["id"] and r["eligible"] and r["total"] is not None]
    if not alts:
        return out
    best = min(alts, key=lambda r: r["total"])
    saving = cur_row["total"] - best["total"]
    share = saving / cur_row["total"] if cur_row["total"] > 0 else 0.0
    out.update({"alternative": {"id": best["id"], "legal_form": best["legal_form"], "regime": best["regime"], "total": best["total"],
                                "variant": best["variant"]},
                "saving": saving, "saving_share": round(share, 4)})
    if saving >= MIN_SAVING_RUB and share >= MIN_SAVING_SHARE:
        out["signal"] = True
        out["rule_id"] = rule_id(cur, (best["legal_form"], best["regime"]))
        out["plan"] = switch_plan(cur, (best["legal_form"], best["regime"]), today)
    return out


def _fmt(x: float) -> str:
    return f"{x:,.0f}".replace(",", " ")


def _upsert_action(db: Session, biz: Business, rid: str, title: str, effect: float, due: date | None) -> None:
    a = db.scalar(select(Action).where(Action.business_id == biz.id, Action.rule_id == rid, Action.status == "open"))
    if a is None:
        # пользователь уже ответил на это действие (сделано / не актуально / отложено): новое не создаём, а возврат из «отложено» делает движок рекомендаций
        if db.scalar(select(Action.id).where(Action.business_id == biz.id, Action.rule_id == rid,
                                             Action.status.in_(("done", "dismissed", "snoozed"))).limit(1)) is not None:
            return
        a = Action(business_id=biz.id, rule_id=rid, status="open", title=title)
        db.add(a)
    a.title, a.effect_rub, a.due = title, Decimal(str(round(effect, 2))), due


def _upsert_alert(db: Session, biz: Business, kind: str, rid: str, severity: str, title: str, body: str, amount: float | None,
                  action: str, sources: list[dict]) -> None:
    found = None
    for al in db.scalars(select(Alert).where(Alert.business_id == biz.id, Alert.kind == kind, Alert.done_at.is_(None))):
        if any(s.get("rule_id") == rid for s in (al.sources or [])):
            found = al
            break
    if found is None:
        found = Alert(business_id=biz.id, kind=kind)
        db.add(found)
    found.severity, found.title, found.body, found.action, found.sources = severity, title, body, action, [{"rule_id": rid}, *sources]
    found.amount_rub = None if amount is None else Decimal(str(round(amount, 2)))


def _close_others(db: Session, biz: Business, keep_actions: set[str], keep_alerts: dict[str, set[str]]) -> None:
    now = datetime.now(UTC)
    for a in db.scalars(select(Action).where(Action.business_id == biz.id, Action.status == "open", Action.rule_id.like("tax_switch_%"))):
        if a.rule_id not in keep_actions:
            a.status = "obsolete"
    for al in db.scalars(select(Alert).where(Alert.business_id == biz.id, Alert.kind.in_(("tax_switch", "tax_threshold")),
                                              Alert.done_at.is_(None))):
        ids = {s.get("rule_id") for s in (al.sources or [])}
        if not ids & keep_alerts.get(al.kind, set()):
            al.done_at = now


def refresh(db: Session, biz: Business, today: date | None = None) -> dict:
    """Пересчитать сигналы бизнеса. -> {"switch": rule_id|None, "thresholds": [rule_id…]}."""
    from engine.tax import service, timeline
    today = today or date.today()
    inp, meta = service.build_input(db, biz, R.supported_year(today.year + 1))
    keep_actions: set[str] = set()
    keep_alerts: dict[str, set[str]] = {"tax_switch": set(), "tax_threshold": set()}
    result: dict = {"switch": None, "thresholds": []}
    if inp is None:
        _close_others(db, biz, keep_actions, keep_alerts)
        db.commit()
        return result
    dec = decision(db, biz, inp, today)
    if dec and dec.get("signal"):
        alt = dec["alternative"]
        plan = dec["plan"]
        rid = dec["rule_id"]
        cur_id = dec["current"]["id"].replace("|", " · ")
        alt_id = alt["id"].replace("|", " · ")
        due = date.fromisoformat(plan["deadline"]) if plan["deadline"] else None
        title = f"Переплата по налогам: {alt_id} выгоднее на {_fmt(dec['saving'])} ₽ в год"
        body = (f"При ваших цифрах ({_fmt(inp.revenue)} ₽ выручки в год) нагрузка сейчас – {cur_id}: около {_fmt(dec['current']['total'])} ₽ "
                f"в год; {alt_id}: около {_fmt(alt['total'])} ₽. Экономия порядка {_fmt(dec['saving'])} ₽ ({dec['saving_share'] * 100:.0f}%) "
                f"по правилам {dec['year']} года. " + DISCLAIMER)
        action = " ".join(plan["steps"]) + (f" Срок: до {due:%d.%m.%Y}." if due else "")
        _upsert_action(db, biz, rid, f"Рассмотреть переход: {alt_id}", dec["saving"], due)
        _upsert_alert(db, biz, "tax_switch", rid, "warn", title, body, dec["saving"], action,
                      [{"norm": plan["norm"], "url": plan["source_url"]}])
        keep_actions.add(rid)
        keep_alerts["tax_switch"].add(rid)
        result["switch"] = rid
    th = timeline.build([(date.fromisoformat(s["period"]), s["value"]) for s in meta["series"]], biz.tax_regime, today)
    for t in th:
        if not t["crossing_month"] or t["already"] or (t["months_from_now"] or 0) > HORIZON_MONTHS:
            continue
        rid = f"tax_threshold_{t['id']}_{t['crossing_month'][:7]}"
        n = t["months_from_now"] or 0
        when = "в этом месяце" if n == 0 else f"через {n} мес."
        title = f"Порог: {t['title']} будет превышен {when} ({t['crossing_month'][:7]})"
        _upsert_alert(db, biz, "tax_threshold", rid, "warn" if n <= 3 else "info", title, t["consequence"] + " " + DISCLAIMER, None,
                      "Заранее обсудите с бухгалтером переход на подходящий режим и подготовку к НДС.",
                      [{"norm": t["norm"], "url": t["source_url"]}])
        keep_alerts["tax_threshold"].add(rid)
        result["thresholds"].append(rid)
    _close_others(db, biz, keep_actions, keep_alerts)
    db.commit()
    log.info("tax_signals  business=%s switch=%s thresholds=%s", biz.id, result["switch"], result["thresholds"])
    return result
