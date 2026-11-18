"""Аргументы для повышения цены: короткий честный текст для клиентов и вариант для B2B с конкретными цифрами.

Цифры берутся из фактов бизнеса (engine/advice/facts.py): рост затрат ниши и цен в категории (индексы ниши, прогноз ИПЦ по группам
товаров), рост курса валют закупок (базовый сценарий CiVion), доля импорта в закупках и доля закупок в затратах. Текст не обещает
ничего сверх цифр: нет данных – соответствующий довод пропускается, а если доводов нет совсем, текст не строится."""

from __future__ import annotations

from datetime import date

from engine.advice import facts as F


def _p(x: float) -> str:
    return f"{x:.0f}%" if abs(x - round(x)) < 0.05 else f"{x:.1f}%".replace(".", ",")


def reasons(facts: F.Facts) -> tuple[list[dict], dict]:
    """Доводы с числами и источником: [{id, text, source}], плюс словарь чисел."""
    g = facts.get
    out: list[dict] = []
    nums: dict = {}
    if g("price.cost_growth_pct") is not None and g("price.cost_growth_pct") >= 1:
        nums["cost_growth_pct"] = round(g("price.cost_growth_pct"), 1)
        out.append({"id": "costs", "text": f"затраты в нашей отрасли за год вырастут примерно на {_p(g('price.cost_growth_pct'))} "
                                           "(закупки, логистика, аренда, коммунальные услуги)",
                    "source": facts.meta["price.cost_growth_pct"]["source"]})
    if g("price.out_growth_pct") is not None and g("price.out_growth_pct") >= 1:
        nums["category_inflation_pct"] = round(g("price.out_growth_pct"), 1)
        out.append({"id": "category", "text": f"цены в нашей товарной категории за год растут примерно на {_p(g('price.out_growth_pct'))}",
                    "source": facts.meta["price.out_growth_pct"]["source"]})
    if g("price.total_infl_pct") is not None:
        nums["total_inflation_pct"] = round(g("price.total_infl_pct"), 1)
    fx = g("macro.fx_growth_base")
    imp = g("prof.import_share")
    if fx is not None and fx >= 3 and imp is not None and imp >= 0.2:
        nums["fx_growth_pct"] = round(fx, 1)
        nums["import_share_pct"] = round(imp * 100)
        out.append({"id": "fx", "text": f"около {imp * 100:.0f}% нашего товара закупается в иностранной валюте, а курс, по прогнозу, вырастет "
                                        f"примерно на {_p(fx)}", "source": facts.meta["macro.fx_growth_base"]["source"]})
    if g("margin.drop_pp") is not None and g("margin.drop_pp") >= 2:
        nums["margin_drop_pp"] = round(g("margin.drop_pp"), 1)
        out.append({"id": "margin", "text": f"наша валовая маржа за последние месяцы снизилась на {g('margin.drop_pp'):.0f} п. п.", "source": "Загруженные данные"})
    return out, nums


def pricing_arguments(facts: F.Facts, percent: float | None = None, effective: date | None = None, business_name: str | None = None) -> dict:
    """Тексты для клиентов и для B2B. percent – на сколько процентов поднимаем (по умолчанию – ориентир CiVion)."""
    rs, nums = reasons(facts)
    pct = percent if percent is not None else facts.get("price.suggest_pct")
    out: dict = {"available": False, "numbers": nums, "reasons": rs, "percent": pct, "sources": sorted({r["source"] for r in rs})}
    if not rs:
        out["reason"] = ("Недостаточно данных, чтобы честно обосновать повышение: нет прогноза затрат ниши и курса валют закупок. "
                         "Заполните город, ОКВЭД и структуру закупок в анкете.")
        return out
    if pct is None:
        out["reason"] = "Не удалось подобрать ориентир повышения: укажите процент вручную."
        return out
    eff = effective or facts.today.replace(day=1)
    if eff <= facts.today:
        m = facts.today.month % 12 + 1
        eff = date(facts.today.year + (1 if facts.today.month == 12 else 0), m, 1)
    joined = "; ".join(r["text"] for r in rs)
    cost_note = ""
    if nums.get("cost_growth_pct") is not None:
        cost_note = (f" Мы повышаем цены меньше, чем растут затраты: {_p(pct)} при росте затрат около {_p(nums['cost_growth_pct'])}."
                     if pct < nums["cost_growth_pct"] else " Мы стараемся удерживать цены и не повышаем их чаще, чем это необходимо.")
    customer = (f"Дорогие покупатели! С {eff:%d.%m.%Y} мы вынуждены повысить цены в среднем на {_p(pct)}. Причина проста: {joined}."
                f"{cost_note} Мы по-прежнему следим за качеством и ценами и сохраняем программу лояльности и акции для постоянных клиентов. "
                "Спасибо, что остаётесь с нами!")
    b2b = (f"Коллеги, добрый день! Сообщаем об изменении цен с {eff:%d.%m.%Y}: рост в среднем на {_p(pct)}. Основания: {joined}.{cost_note} "
           "Чтобы вам было проще планировать бюджет, готовы зафиксировать текущие цены на согласованный объём при предоплате или "
           "годовом договоре, а также предложить скидку за объём. Если вам нужен расчёт по вашему ассортименту, пришлём его по запросу.")
    out.update({"available": True, "customer_text": customer, "b2b_text": b2b, "effective": eff.isoformat(),
                "disclaimer": "Цифры – оценки CiVion по вашим данным и прогнозам макропоказателей, а не обещания; проверьте текст перед публикацией."})
    return out
