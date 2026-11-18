"""Влияние события на конкретный бизнес: оценка в рублях через матрицу чувствительности или объяснение словами.

Сопоставление видов событий и факторов (engine/business/sensitivity.py, configs/sensitivity.yaml):
  ключевая ставка -> эффект ставки на плавающий кредит; курс -> закупки в валюте (USD / CNY / EUR);
  топливо и логистика -> Brent -> логистика; инфляция -> аренда, энергия, прочее; зарплаты -> ФОТ; тарифы -> энергия.
Рубли считаются, только если фактор количественный и есть, к чему применить (кредит, закупки в валюте, доли затрат):
направление берётся из заголовка, величина – из заголовка («на 1 п.п.», «до 82,23 ₽») или типовая из event_kinds.yaml
(это оговаривается в тексте). Результат – порядок величины за 12 месяцев при сохранении сдвига, не прогноз.
Остальное (налоги, регулирование, спрос, поддержка, ЧС) – одна строка объяснения.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

import numpy as np

from engine.business.macro_ctx import MacroCtx
from engine.business.sensitivity import CUSTOM, SensInputs, compute_sensitivity
from engine.events import kinds

log = logging.getLogger("events.impact")
H = 12
RAMP = float(np.sum(np.arange(1, H + 1) / H))        # 6.5: линейный рост сдвига до полного за 12 месяцев


def fmt_rub(v: float) -> str:
    """Порядок величины: 2 значащие цифры, «тыс.» / «млн»."""
    a = abs(v)
    if a < 1000:
        return f"{round(a, -1) or 10:.0f}"
    if a < 1_000_000:
        k = a / 1000
        return f"{k:.0f} тыс." if k >= 10 else f"{k:.1f} тыс.".replace(".", ",")
    m = a / 1_000_000
    return f"{m:.1f} млн".replace(".", ",") if m < 100 else f"{m:.0f} млн"


@dataclass
class BizCtx:
    """Всё, что нужно для оценки влияния на бизнес; None-поля – данных нет, рубли считать нельзя."""
    business_id: int
    okved_main: str | None
    okved_extra: list[str]
    region_code: str | None
    region_name: str = ""
    inp: SensInputs | None = None
    macro: MacroCtx | None = None
    annual_revenue: float = 0.0
    adjacent: list[dict] = field(default_factory=list)
    import_share: float | None = None
    floating_credit: float = 0.0
    tax_regime: str | None = None
    input_cat: tuple | None = None                       # категория цен закупок бизнеса (cpi_input из okved_links)
    notes: list[str] = field(default_factory=list)
    _sens_cache: dict = field(default_factory=dict)

    @property
    def can_quantify(self) -> bool:
        return self.inp is not None and self.macro is not None and self.macro.available


def _sens(ctx: BizCtx, whatif: dict | None) -> dict:
    key = repr(sorted((whatif or {}).items()))
    if key not in ctx._sens_cache:
        ctx._sens_cache[key] = compute_sensitivity(ctx.inp, ctx.macro, whatif)
    return ctx._sens_cache[key]


def _factor_effect(res: dict, fid: str) -> float:
    for f in res["factors"]:
        if f["id"] == fid:
            return float(f["effects"][str(H)].get(CUSTOM, 0.0))
    return 0.0


def _pt() -> dict:
    from engine.business.forecast import config
    return config()["pass_through"]


PRICE_WORDS = kinds.PRICE_WORDS


WAGE_WORDS = re.compile(r"зарплат|заработн|\bМРОТ\b|оплат\w* труда|\bФОТ\b", re.I)


def estimate(ctx: BizCtx, event: dict) -> dict | None:
    """Оценка в рублях или None (нечего считать); текст допущения – с десятичной запятой."""
    est = _estimate(ctx, event)
    if est is not None:
        est["assumption"] = _ru(est.get("assumption"))
    return est


def _estimate(ctx: BizCtx, event: dict) -> dict | None:
    """Оценка в рублях или None (нечего считать). -> {amount_rub, factor, assumption, exposure_ref, applies}.
    amount_rub: «−» – маржа падает, «+» – растёт, за 12 месяцев при сохранении сдвига."""
    if not ctx.can_quantify or not event.get("factor"):
        return None
    f = event["factor"]
    title = event["title"]
    mag = event.get("magnitude") or {}
    d = mag.get("direction")
    shock = kinds.config()["kinds"][event["kind"]].get("shock") or {}
    cfg = ctx.inp
    shares = cfg.cost_shares
    base = float(cfg.cost_base)
    pt = _pt()
    macro = ctx.macro
    out: dict = {"factor": f}

    if f == "key_rate":
        if not macro.key_rate:
            return None
        cur = macro.key_rate.current
        if "pp" in mag and d:
            dpp = mag["pp"] * (1 if d == "up" else -1)
            out["assumption"] = f"сдвиг ставки {dpp:+.1f} п.п. из заголовка"
        elif mag.get("pct") and not mag.get("pct_is_change") and 1 <= mag["pct"] <= 40:
            dpp = mag["pct"] - cur
            out["assumption"] = f"ставка {mag['pct']:g}% вместо {cur:g}% сейчас"
        elif d:
            dpp = shock.get("pp", 1.0) * (1 if d == "up" else -1)
            out["assumption"] = f"типовой сдвиг {dpp:+.1f} п.п. (в заголовке нет числа)"
        else:
            return None
        res = _sens(ctx, {"key_rate": cur + dpp})
        out["amount_rub"] = _factor_effect(res, "key_rate")
        out["applies"] = ctx.floating_credit > 0
        out["no_exposure_text"] = ("Вас это почти не затронет: нет кредита с плавающей ставкой." if ctx.floating_credit <= 0 else "")
        if ctx.floating_credit > 0:
            out["assumption"] += f"; ваш плавающий кредит {fmt_rub(ctx.floating_credit)} ₽"
        ref = _sens(ctx, {"key_rate": cur + 1.0})
        out["ref_effect"] = abs(_factor_effect(ref, "key_rate"))
        return out

    if f.startswith("fx"):
        ccy = (f.split(":")[1] if ":" in f else "usd").upper()
        fx = macro.fx.get(ccy)
        if not fx:
            return None
        cd = kinds.fx_direction(title)
        if "level" in mag:
            new = mag["level"]
            if abs(new / fx.current - 1) > 0.5:
                return None
            pct = (new / fx.current - 1) * 100
            out["assumption"] = f"курс {ccy} {new:g} ₽ вместо {fx.current:.2f} ₽ сейчас"
        elif mag.get("pct") and mag.get("pct_is_change") and cd:
            pct = mag["pct"] * (1 if cd == "up" else -1)
            out["assumption"] = f"курс {ccy} {pct:+.1f}% из заголовка"
        elif cd:
            pct = shock.get("pct", 3.0) * (1 if cd == "up" else -1)
            out["assumption"] = f"типовой сдвиг курса {ccy} {pct:+.0f}% (в заголовке нет числа)"
        else:
            return None
        res = _sens(ctx, {ccy.lower(): fx.current * (1 + pct / 100)})
        out["amount_rub"] = _factor_effect(res, ccy.lower())
        share = shares.get("purchases", 0.0)
        ccys = {k.upper(): float(v) for k, v in (cfg.purchase_ccy or {}).items()}
        out["applies"] = share * ccys.get(ccy, 0.0) > 0
        out["no_exposure_text"] = f"Вас это почти не затронет: в закупках нет валюты {ccy}."
        if out["applies"]:
            out["assumption"] += f"; {ccy} в закупках: {share * ccys[ccy] * 100:.0f}% ваших затрат"
        ref = _sens(ctx, {ccy.lower(): fx.current * 1.03})
        out["ref_effect"] = abs(_factor_effect(ref, ccy.lower()))
        return out

    if f == "brent":
        br = macro.brent
        if not br or not PRICE_WORDS.search(title):
            return None
        sg = event.get("sign", 0)
        if mag.get("pct") and mag.get("pct_is_change") and d:
            pct = mag["pct"] * (1 if d == "up" else -1)
            out["assumption"] = f"стоимость топлива/перевозки {pct:+.0f}% из заголовка"
        elif sg != 0:
            pct = shock.get("pct", 5.0) * (-sg)         # знак «−» – издержки растут
            out["assumption"] = f"типовой сдвиг стоимости топлива и перевозки {pct:+.0f}% (в заголовке нет числа)"
        else:
            return None
        res = _sens(ctx, {"brent": br.current * (1 + pct / 100)})
        out["amount_rub"] = _factor_effect(res, "brent")
        out["applies"] = shares.get("logistics", 0) > 0
        out["no_exposure_text"] = "Вас это почти не затронет: в ваших затратах нет логистики."
        if out["applies"]:
            out["assumption"] += f"; логистика – {shares['logistics'] * 100:.0f}% ваших затрат"
        out["ref_effect"] = abs(_factor_effect(_sens(ctx, {"brent": br.current * 1.05}), "brent"))
        return out

    if f in ("cpi", "wage", "tariffs"):
        if f == "cpi":
            if not d:
                return None
            x = (mag["pp"] if "pp" in mag else shock.get("pp", 1.0)) * (1 if d == "up" else -1)
            w = shares.get("rent", 0) * pt["cpi_rent"] + shares.get("energy", 0) * pt["cpi_energy"] + shares.get("other", 0) * pt["cpi_other"]
            amount = -base * w * (x / 100.0) * RAMP
            out["assumption"] = f"инфляция {x:+.1f} п.п. к годовой за 12 месяцев (в заголовке нет данных для точной оценки)"
            out["applies"] = w > 0
            out["no_exposure_text"] = ""
            out["ref_effect"] = abs(base * w * 0.01 * RAMP)
        elif f == "wage":
            if not d or not WAGE_WORDS.search(title):
                return None
            x = (mag["pct"] if mag.get("pct") and mag.get("pct_is_change") else shock.get("pct", 5.0)) * (1 if d == "up" else -1)
            w = shares.get("payroll", 0) * pt["wage_payroll"]
            amount = -base * w * (x / 100.0) * RAMP
            out["assumption"] = f"рост зарплат на рынке {x:+.0f}% за 12 месяцев (типовой сдвиг)"
            out["applies"] = w > 0
            out["no_exposure_text"] = ""
            out["ref_effect"] = abs(base * w * 0.05 * RAMP)
        else:
            sg = event.get("sign", 0)
            if sg == 0 and not d:
                return None
            dd = (1 if d == "up" else -1) if d else -sg
            x = (mag["pct"] if mag.get("pct") and mag.get("pct_is_change") else shock.get("pct", 5.0)) * dd
            w = shares.get("energy", 0) * pt["cpi_energy"] + shares.get("rent", 0) * 0.2
            amount = -base * w * (x / 100.0) * H
            out["assumption"] = f"тарифы {x:+.0f}% (энергия и часть аренды в ваших затратах)"
            out["applies"] = w > 0
            out["no_exposure_text"] = ""
            out["ref_effect"] = abs(base * w * 0.05 * H)
        out["amount_rub"] = float(amount)
        return out
    return None


def _ru(s: str | None) -> str | None:
    """Десятичная запятая в числах текста: «0.5» -> «0,5»."""
    return None if s is None else re.sub(r"(?<=\d)\.(?=\d)", ",", s)


def build_text(ctx: BizCtx, event: dict, est: dict | None, relevance_parts: dict) -> dict:
    """-> {text, quantified, amount_rub, assumption, direction}: «Что это значит для вас»."""
    kind = event["kind"]
    explain = kinds.config()["kinds"][kind].get("explain", "")
    tie = []
    if relevance_parts.get("region_match"):
        tie.append(f"ваш регион ({ctx.region_name or 'регион бизнеса'})")
    if relevance_parts.get("okved_match"):
        tie.append("ваш вид деятельности" if relevance_parts["okved_match"] != "adjacent" else "смежная с вашей ниша")
    tie_txt = ("Затрагивает: " + ", ".join(tie) + ". ") if tie else ""
    if est is None:
        sign = event.get("sign", 0)
        lead = {1: "Скорее выгодно для малого бизнеса. ", -1: "Скорее неблагоприятно для малого бизнеса. ", 0: ""}[sign]
        return {"text": (tie_txt + lead + explain).strip(), "quantified": False, "amount_rub": None, "assumption": None}
    if not est.get("applies", True) and est.get("no_exposure_text"):
        return {"text": est["no_exposure_text"], "quantified": True, "amount_rub": 0.0, "assumption": est.get("assumption")}
    amt = est["amount_rub"]
    if abs(amt) < 500:
        return {"text": tie_txt + "Прямое влияние на вашу маржу незначительно (менее 500 ₽ за 12 месяцев). " + explain,
                "quantified": True, "amount_rub": round(amt, 0), "assumption": est.get("assumption")}
    word = "потеряете" if amt < 0 else "сэкономите"
    text = (f"{tie_txt}Оценка: вы {word} около {fmt_rub(amt)} ₽ маржи за 12 месяцев, если сдвиг сохранится "
            f"(порядок величины, не прогноз). Допущение: {est['assumption']}.")
    return {"text": text, "quantified": True, "amount_rub": round(amt, 0), "assumption": est.get("assumption")}
