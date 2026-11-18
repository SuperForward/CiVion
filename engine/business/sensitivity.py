"""Чувствительность маржи бизнеса к факторам: курсы USD / CNY / EUR, ключевая ставка, Brent -> логистика, ИПЦ -> аренда и
прочие затраты, рост ФОТ -> зарплата. Эффект в рублях на ближайшие 3 и 12 месяцев по сценариям «низкий / базовый / высокий».

Формула (коэффициенты передачи – configs/sensitivity.yaml):
  эффект_фактора (₽) = − Σ_t  доля_статьи × база_затрат_в_месяц × изменение_фактора(t) × коэффициент_передачи
  по месяцам t = 1…H; изменение фактора – относительное отклонение сценария от текущего значения (курс, Brent), накопленный
  рост цен (ИПЦ), рост ФОТ г/г × t/12.
  валюта:   доля_статьи = доля закупки в затратах × доля данной валюты в закупках; передача = fx_direct;
  ставка:   − сумма кредита × (ставка_сценария(t) − текущая, п.п.)/100/12, только если ставка плавающая;
  Brent:    доля логистики; ИПЦ: аренда, энергия, прочее (у каждой своя передача); ФОТ: доля зарплат.
  Положительный эффект = маржа растёт, отрицательный = маржа падает.

Окно для повышения цены (конкурентный эффект):
  k        = закупки в выручке (доля закупки в затратах × база затрат / выручка)
  разрыв_c = k × доля_валюты_c × (доля импорта конкурентов − ваша доля импорта) × изменение_курса_c(t)
  выигрыш  = Σ_t выручка(t) × Σ_c разрыв_c(t) × capture, capture = 0,5 (какую часть разрыва реально забрать в цене).
  Если валюта дорожает, а вы импортируете меньше конкурентов, их закупка дорожает сильнее вашей – разрыв и выигрыш
  положительны («окно для повышения цены»). Если вы импортируете больше конкурентов – отрицательны (риск потерять
  ценовую позицию). Знак определяется профилем: свой товар + импортные конкуренты → плюс.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from engine.business.forecast import config
from engine.business.macro_ctx import SCN, MacroCtx

HORIZONS = (3, 12)
CUSTOM = "своё"
COST_KEYS = ("purchases", "logistics", "rent", "payroll", "energy", "other")


@dataclass
class SensInputs:
    revenue_month: np.ndarray                          # ожидаемая выручка по месяцам 1..12 (₽)
    cost_base: float                                   # затраты в месяц без налогов и процентов (₽)
    cost_shares: dict[str, float]                      # purchases, logistics, rent, payroll, energy, other; сумма 1
    cost_source: str = ""
    purchase_ccy: dict[str, float] = field(default_factory=dict)   # RUB / USD / CNY / EUR, сумма 1
    import_share: float | None = None
    comp_import_share: float | None = None
    credit: dict = field(default_factory=dict)         # amount, rate, floating
    notes: list[str] = field(default_factory=list)


def _norm_shares(d: dict[str, float]) -> dict[str, float]:
    s = sum(max(0.0, v) for v in d.values())
    return {k: max(0.0, v) / s for k, v in d.items()} if s > 0 else {}


def _ccy_shares(inp: SensInputs, mix_default: dict[str, float]) -> tuple[dict[str, float], str]:
    """Доли валют USD / CNY / EUR в закупках (от всей закупки) и откуда они взяты."""
    pc = {k.upper(): float(v) for k, v in (inp.purchase_ccy or {}).items()}
    if any(pc.get(c, 0) > 0 for c in ("USD", "CNY", "EUR")) or pc.get("RUB", 0) > 0:
        return {c: pc.get(c, 0.0) for c in ("USD", "CNY", "EUR")}, "профиль: доли валют закупок"
    if inp.import_share:
        return {c: inp.import_share * mix_default[c] for c in ("USD", "CNY", "EUR")}, \
            "доля импорта × типичный состав валют (доли валют закупок не заполнены)"
    return {c: 0.0 for c in ("USD", "CNY", "EUR")}, "доли валют закупок не заполнены – валютный эффект принят нулевым"


def _delta(ctx: MacroCtx, scn: str, whatif: dict) -> dict:
    """Изменения факторов по месяцам для сценария scn (массивы длины 12)."""
    base = "базовый" if scn == CUSTOM else scn
    out: dict = {"fx": {}, "key_pp": None, "brent": None, "cpi": None, "wage": None}
    for c, f in ctx.fx.items():
        lvl = f.paths[base]
        if scn == CUSTOM and whatif.get(c.lower()) is not None:
            lvl = np.full(12, float(whatif[c.lower()]))
        out["fx"][c] = lvl / f.current - 1.0
    if ctx.key_rate:
        lvl = ctx.key_rate.paths[base]
        if scn == CUSTOM and whatif.get("key_rate") is not None:
            lvl = np.full(12, float(whatif["key_rate"]))
        out["key_pp"] = lvl - ctx.key_rate.current
    if ctx.brent:
        lvl = ctx.brent.paths[base]
        if scn == CUSTOM and whatif.get("brent") is not None:
            lvl = np.full(12, float(whatif["brent"]))
        out["brent"] = lvl / ctx.brent.current - 1.0
    if ctx.cpi_cum is not None:
        out["cpi"] = ctx.cpi_cum[base]
    if ctx.wage_yoy is not None:
        out["wage"] = ctx.wage_yoy[base] * np.arange(1, 13) / 12.0
    return out


def compute_sensitivity(inp: SensInputs, ctx: MacroCtx, whatif: dict | None = None) -> dict:
    cfg = config()
    pt = cfg["pass_through"]
    comp_cfg = cfg["competitive"]
    mix_default = cfg["default_foreign_mix"]
    whatif = {k: v for k, v in (whatif or {}).items() if v is not None}
    scns = list(SCN) + ([CUSTOM] if whatif else [])
    shares = inp.cost_shares
    base = float(inp.cost_base)
    ccy, ccy_src = _ccy_shares(inp, mix_default)
    notes = list(inp.notes) + list(ctx.notes)
    if ccy_src.startswith("доли валют закупок не") or ccy_src.startswith("доля импорта"):
        notes.append(ccy_src[0].upper() + ccy_src[1:] + ".")
    deltas = {s: _delta(ctx, s, whatif) for s in scns}
    rev = np.asarray(inp.revenue_month, float)

    def total(arr: np.ndarray | None, h: int) -> float:
        return 0.0 if arr is None else float(np.sum(arr[:h]))

    def eff_table(fn) -> dict[str, dict[str, float]]:
        return {str(h): {s: round(fn(s, h), 0) for s in scns} for h in HORIZONS}

    factors: list[dict] = []
    # --- валюты
    for c, label in (("USD", "Курс доллара"), ("CNY", "Курс юаня"), ("EUR", "Курс евро")):
        f = ctx.fx.get(c)
        share = shares.get("purchases", 0.0) * ccy[c]
        factors.append({
            "id": c.lower(), "name": label, "unit": f.unit if f else "", "current": f.current if f else None,
            "exposure": f"{shares.get('purchases', 0) * ccy[c] * 100:.1f}% затрат",
            "driver": {s: (float(_end(f, s, whatif, c)) if f else None) for s in scns},
            "effects": eff_table(lambda s, h, c=c, share=share: -base * share * pt["fx_direct"] * total(deltas[s]["fx"].get(c), h)),
            "available": f is not None,
        })
    # --- ставка
    cr = inp.credit or {}
    amount = float(cr.get("amount") or 0)
    floating = bool(cr.get("floating"))
    kr = ctx.key_rate
    factors.append({
        "id": "key_rate", "name": "Ключевая ставка", "unit": kr.unit if kr else "% годовых", "current": kr.current if kr else None,
        "exposure": (f"плавающий кредит {amount:,.0f} ₽".replace(",", " ") if floating and amount else
                     ("кредит с фиксированной ставкой – ставка не влияет" if amount else "кредита нет")),
        "driver": {s: (float(_end_key(kr, s, whatif)) if kr else None) for s in scns},
        "effects": eff_table(lambda s, h: -(amount / 100.0 / 12.0) * total(deltas[s]["key_pp"], h) if floating else 0.0),
        "available": kr is not None,
    })
    # --- Brent -> логистика
    br = ctx.brent
    factors.append({
        "id": "brent", "name": "Нефть Brent → логистика", "unit": br.unit if br else "", "current": br.current if br else None,
        "exposure": f"{shares.get('logistics', 0) * 100:.1f}% затрат на логистику",
        "driver": {s: (float(_end_generic(br, s, whatif, "brent")) if br else None) for s in scns},
        "effects": eff_table(lambda s, h: -base * shares.get("logistics", 0) * pt["brent_logistics"] * total(deltas[s]["brent"], h)),
        "available": br is not None,
    })
    # --- ИПЦ -> аренда, энергия, прочее
    cpi_w = (shares.get("rent", 0) * pt["cpi_rent"] + shares.get("energy", 0) * pt["cpi_energy"]
             + shares.get("other", 0) * pt["cpi_other"])
    factors.append({
        "id": "cpi", "name": "Инфляция → аренда и прочие затраты", "unit": "накопленный рост цен, %", "current": 0.0,
        "exposure": f"{(shares.get('rent', 0) + shares.get('energy', 0) + shares.get('other', 0)) * 100:.1f}% затрат (аренда, энергия, прочее)",
        "driver": {s: (float(deltas[s]["cpi"][-1] * 100) if deltas[s]["cpi"] is not None else None) for s in scns},
        "effects": eff_table(lambda s, h: -base * cpi_w * total(deltas[s]["cpi"], h)),
        "available": ctx.cpi_cum is not None,
    })
    # --- ФОТ
    factors.append({
        "id": "wage", "name": "Рост зарплат → фонд оплаты труда", "unit": "рост за 12 мес., %", "current": 0.0,
        "exposure": f"{shares.get('payroll', 0) * 100:.1f}% затрат на ФОТ",
        "driver": {s: (float(deltas[s]["wage"][-1] * 100) if deltas[s]["wage"] is not None else None) for s in scns},
        "effects": eff_table(lambda s, h: -base * shares.get("payroll", 0) * pt["wage_payroll"] * total(deltas[s]["wage"], h)),
        "available": ctx.wage_yoy is not None,
        "note": ctx.wage_source or None,
    })

    # --- окно для повышения цены
    comp = _competitive(inp, ctx, deltas, scns, ccy, mix_default, comp_cfg, rev, base, shares)
    if comp["note"]:
        notes.append(comp["note"])

    tot = {str(h): {s: round(sum(f["effects"][str(h)][s] for f in factors), 0) for s in scns} for h in HORIZONS}
    net = {str(h): {s: round(tot[str(h)][s] + comp["effects"][str(h)][s], 0) for s in scns} for h in HORIZONS}
    for f in factors:
        f["headline"] = _headline(f)
    return {"available": ctx.available, "scenarios": scns, "horizons": list(HORIZONS), "factors": factors,
            "competitive": comp, "total_cost_effect": tot, "net_effect": net,
            "base": {"revenue_month": round(float(np.mean(rev[:12])), 0) if len(rev) else 0.0, "cost_base_month": round(base, 0),
                     "cost_shares": {k: round(v, 4) for k, v in shares.items()}, "cost_source": inp.cost_source,
                     "currency_source": ccy_src},
            "assumptions": {"pass_through": pt, "capture": comp_cfg["capture"],
                            "formula": "эффект = −доля статьи × база затрат × изменение фактора × коэффициент передачи, сумма по месяцам"},
            "whatif": whatif or None, "notes": notes}


def _end(f, s, whatif, c):
    if f is None:
        return None
    if s == CUSTOM and whatif.get(c.lower()) is not None:
        return whatif[c.lower()]
    return f.paths["базовый" if s == CUSTOM else s][-1]


def _end_key(f, s, whatif):
    if s == CUSTOM and whatif.get("key_rate") is not None:
        return whatif["key_rate"]
    return f.paths["базовый" if s == CUSTOM else s][-1]


def _end_generic(f, s, whatif, key):
    if s == CUSTOM and whatif.get(key) is not None:
        return whatif[key]
    return f.paths["базовый" if s == CUSTOM else s][-1]


def _competitive(inp, ctx, deltas, scns, ccy, mix_default, cfg, rev, base, shares) -> dict:
    zero = {str(h): {s: 0.0 for s in scns} for h in HORIZONS}
    own = inp.import_share
    if own is None and inp.purchase_ccy:
        own = sum(float(inp.purchase_ccy.get(c, 0)) for c in ("USD", "CNY", "EUR"))
    comp = inp.comp_import_share
    out = {"effects": zero, "own_import_share": own, "comp_import_share": comp, "label": None, "note": None,
           "available": False, "by_currency": {}}
    if own is None or comp is None or not ctx.fx:
        out["note"] = ("Окно для повышения цены не рассчитано: укажите долю импорта у вас и у конкурентов."
                       if (own is None or comp is None) else None)
        return out
    revenue_ref = float(np.mean(rev)) if len(rev) else 0.0
    k = shares.get("purchases", 0.0) * base / revenue_ref if revenue_ref > 0 else 0.0
    k = float(np.clip(k, 0.0, 1.5))
    foreign = {c: ccy.get(c, 0.0) for c in ("USD", "CNY", "EUR")}
    tot = sum(foreign.values())
    mix = {c: foreign[c] / tot for c in foreign} if tot > 0 else dict(mix_default)
    gap_share = comp - own

    def per_ccy(s, h, c):
        d = deltas[s]["fx"].get(c)
        if d is None:
            return 0.0
        n = min(h, len(rev), len(d))
        return float(np.sum(rev[:n] * k * mix[c] * gap_share * d[:n] * cfg["capture"]))

    effects = {str(h): {s: round(sum(per_ccy(s, h, c) for c in mix), 0) for s in scns} for h in HORIZONS}
    out.update({"effects": effects, "available": True, "gap_import_share": round(gap_share, 4),
                "purchases_to_revenue": round(k, 3),
                "by_currency": {c: {str(h): {s: round(per_ccy(s, h, c), 0) for s in scns} for h in HORIZONS} for c in mix}})
    e12 = effects["12"]
    best = max(e12.values()) if e12 else 0.0
    worst = min(e12.values()) if e12 else 0.0
    min_abs = cfg["min_gap_share"] * revenue_ref * 12
    if gap_share > 0 and best > max(min_abs, 0):
        out["label"] = "Окно для повышения цены: у конкурентов закупки в валюте дороже, чем у вас"
    elif gap_share < 0 and worst < -max(min_abs, 0):
        out["label"] = "Риск потери ценовой позиции: ваши закупки в валюте зависят от импорта сильнее, чем у конкурентов"
    elif gap_share == 0:
        out["note"] = "Доли импорта у вас и у конкурентов совпадают – ценового окна нет."
    return out


_ACTIONS = {
    "usd": "зафиксируйте курс или цену у поставщика, переведите часть закупок на рублёвых поставщиков",
    "cny": "зафиксируйте курс или цену у поставщика, переведите часть закупок на рублёвых поставщиков",
    "eur": "зафиксируйте курс или цену у поставщика, переведите часть закупок на рублёвых поставщиков",
    "key_rate": "рассмотрите фиксацию ставки или досрочное погашение части кредита",
    "brent": "пересмотрите тарифы перевозчиков и объединяйте доставки в более крупные партии",
    "cpi": "договоритесь об индексации аренды не выше ИПЦ и пересмотрите прочие договоры",
    "wage": "заложите индексацию зарплат в плановые цены и проверьте загрузку персонала",
}


def _headline(f: dict) -> str | None:
    """Фраза «что случится → сколько ₽ → что сделать» по самому неблагоприятному сценарию за 12 месяцев."""
    if not f.get("available"):
        return None
    e12 = f["effects"]["12"]
    cand = {s: v for s, v in e12.items() if s != CUSTOM}
    if not cand or all(abs(v) < 1 for v in cand.values()):
        return None
    s = min(cand, key=lambda k: cand[k])
    v = cand[s]
    if v >= 0:
        return None
    what = {
        "usd": "Если курс доллара пойдёт по сценарию «{s}», закупки подорожают",
        "cny": "Если курс юаня пойдёт по сценарию «{s}», закупки подорожают",
        "eur": "Если курс евро пойдёт по сценарию «{s}», закупки подорожают",
        "key_rate": "Если ставка пойдёт по сценарию «{s}», обслуживание кредита подорожает",
        "brent": "Если нефть пойдёт по сценарию «{s}», логистика подорожает",
        "cpi": "Если инфляция пойдёт по сценарию «{s}», аренда и прочие затраты вырастут",
        "wage": "Если зарплаты в регионе пойдут по сценарию «{s}», вырастет ФОТ",
    }[f["id"]].format(s=s)
    rub = f"{abs(v):,.0f}".replace(",", " ")
    return f"{what}: вы потеряете около {rub} ₽ маржи за 12 месяцев. Что сделать: {_ACTIONS[f['id']]}."
