"""Калькулятор годовой налоговой нагрузки: ИП и ООО × НПД / УСН 6% / УСН 15% / АУСН / ПСН / ОСНО.

Нагрузка = налог режима + НДС + взносы владельца (ИП «за себя») + взносы с зарплаты работников. НДФЛ работников –
их налог, в нагрузку не входит; дивиденды владельца ООО не считаются. Все суммы – рубли за год, округление до рубля
(половина вверх) по каждому компоненту. Правила – configs/tax_rules/<год>.yaml (engine/tax/rules.py).

Договорённости модели (они же в notes ответа):
- revenue – годовая выручка по цене для клиента (с НДС, если его надо платить); expenses – прочие расходы без зарплаты
  и взносов, с входным НДС; payroll – годовой фонд оплаты труда; employees – средняя численность работников.
- Годовой расчёт «установившегося» года: порог НДС и лимиты проверяются по годовой выручке; помесячный выход за порог –
  в engine/tax/timeline.py.
- На УСН при превышении порога НДС выбирается дешевле: пониженная ставка 5%/7% (без вычетов) или общая с вычетами.
- ПСН: стоимость патента вводит пользователь (региональный потенциальный доход не загружен – см. psn_regions.yaml)."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import date

from engine.tax import rules as R

FORMS = ("ИП", "ООО")
REGIMES = ("НПД", "УСН 6%", "УСН 15%", "АУСН", "ПСН", "ОСНО")
ACTIVITIES = ("retail", "services", "wholesale", "production", "catering", "other")
ACTIVITY_NAMES = {"retail": "розничная торговля", "services": "услуги", "wholesale": "оптовая торговля",
                  "production": "производство", "catering": "общепит", "other": "другое"}


def rub(x: float) -> int:
    """Округление до рубля, половина вверх."""
    return int(math.floor(x + 0.5 + 1e-9)) if x >= 0 else -int(math.floor(-x + 0.5 + 1e-9))


@dataclass
class TaxInput:
    year: int = 2026
    legal_form: str = "ИП"                   # форма, для которой считаем (для сравнения считаются обе)
    revenue: float = 0.0
    expenses: float = 0.0
    payroll: float = 0.0
    employees: int = 0
    city_id: str | None = None
    activity: str = "retail"
    retail_area_m2: float | None = None
    patent_cost: float | None = None         # стоимость патента за год из калькулятора ФНС
    npd_b2c_share: float = 1.0               # доля выручки от физлиц (ставка НПД 4%, остальное 6%)
    input_vat_share: float = 0.0             # доля расходов с входным НДС по общей ставке
    sme: bool = True                         # субъект МСП (для пониженных взносов)
    sme_priority_activity: bool = False      # основной ОКВЭД в перечне Правительства РФ (льгота с 2026 г.)
    injury_rate: float | None = None         # тариф взносов на травматизм; по умолчанию минимальный 0,2%

    def clean(self) -> TaxInput:
        self.revenue = max(0.0, float(self.revenue))
        self.expenses = max(0.0, float(self.expenses))
        self.payroll = max(0.0, float(self.payroll))
        self.employees = max(0, int(self.employees))
        self.npd_b2c_share = min(1.0, max(0.0, float(self.npd_b2c_share)))
        self.input_vat_share = min(1.0, max(0.0, float(self.input_vat_share)))
        if self.activity not in ACTIVITIES:
            self.activity = "other"
        return self


@dataclass
class Line:
    id: str
    label: str
    amount: int
    norm: str = ""
    note: str = ""


@dataclass
class RegimeResult:
    id: str
    legal_form: str
    regime: str
    eligible: bool
    needs_input: bool = False
    total: int | None = None
    reasons: list[str] = field(default_factory=list)       # почему режим недоступен / что требуется
    components: dict[str, int] = field(default_factory=dict)
    lines: list[Line] = field(default_factory=list)
    variant: str | None = None
    notes: list[str] = field(default_factory=list)
    params_used: list[str] = field(default_factory=list)
    unverified: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["lines"] = [asdict(x) for x in self.lines]
        return d


class _Ctx:
    """Правила года + учёт использованных параметров (для отметки непроверенных)."""

    def __init__(self, inp: TaxInput):
        self.inp = inp
        self.r = R.rules_for(inp.year)
        self.used: set[str] = set()

    def v(self, g: str, k: str):
        self.used.add(f"{g}.{k}")
        return self.r.v(g, k)

    def norm(self, g: str, k: str) -> str:
        return self.r.p(g, k)["norm"]


# ---------------------------------------------------------------- взносы

def _has_payments_to_people(inp: TaxInput) -> bool:
    return inp.employees > 0 or inp.payroll > 0


def payroll_contributions(c: _Ctx, regime: str) -> tuple[int, list[Line]]:
    inp = c.inp
    if not _has_payments_to_people(inp):
        return 0, []
    lines: list[Line] = []
    if regime == "АУСН":
        amount = rub(float(c.v("ausn", "injury_fixed")))
        return amount, [Line("payroll_injury", "Взносы на травматизм (фиксированные, АУСН)", amount, c.norm("ausn", "injury_fixed"),
                             "прочие взносы с зарплаты на АУСН не платятся")]
    n = max(inp.employees, 1)
    avg_year = inp.payroll / n
    rate_in, rate_out = float(c.v("contrib", "rate_within_limit")), float(c.v("contrib", "rate_above_limit"))
    limit = float(c.v("contrib", "base_limit"))
    sme = c.v("contrib", "sme_reduced")
    reduced = inp.sme and (sme["universal"] or inp.sme_priority_activity)
    if reduced:
        mrot = float(c.v("contrib", "mrot"))
        k = mrot * float(sme["mrot_multiple"])
        m = avg_year / 12
        per_month = min(m, k) * float(sme["rate_below"]) + max(0.0, m - k) * float(sme["rate_above"])
        main = rub(per_month * 12 * n)
        lines.append(Line("payroll_main", "Страховые взносы с зарплаты (пониженный тариф МСП)", main, c.norm("contrib", "sme_reduced"),
                          f"{sme['rate_below'] * 100:g}% до {sme['mrot_multiple']:g} МРОТ в месяц на человека и "
                          f"{sme['rate_above'] * 100:g}% с остальной части"))
    else:
        per = min(avg_year, limit) * rate_in + max(0.0, avg_year - limit) * rate_out
        main = rub(per * n)
        lines.append(Line("payroll_main", "Страховые взносы с зарплаты (30% / 15,1%)", main, c.norm("contrib", "rate_within_limit"),
                          f"30% в пределах предельной базы {limit:,.0f} ₽ на человека в год, 15,1% свыше".replace(",", " ")))
    inj_rate = inp.injury_rate if inp.injury_rate is not None else float(c.v("contrib", "injury_rate_min"))
    inj = rub(inp.payroll * inj_rate)
    lines.append(Line("payroll_injury", "Взносы на травматизм", inj, c.norm("contrib", "injury_rate_min"),
                      f"тариф {inj_rate * 100:g}% (минимальный; зависит от класса риска)"))
    return main + inj, lines


def owner_contributions(c: _Ctx, base_income: float) -> tuple[int, list[Line]]:
    """Взносы ИП «за себя»: фиксированные + 1% с дохода свыше 300 000 ₽ (не более предела)."""
    fixed = rub(float(c.v("contrib", "ip_fixed_total")))
    thr = float(c.v("contrib", "ip_one_percent_threshold"))
    rate = float(c.v("contrib", "ip_one_percent_rate"))
    cap = float(c.v("contrib", "ip_one_percent_cap"))
    one = rub(min(cap, max(0.0, base_income - thr) * rate))
    return fixed + one, [Line("owner_fixed", "Фиксированные взносы ИП за себя", fixed, c.norm("contrib", "ip_fixed_total")),
                         Line("owner_one_percent", "1% с дохода свыше 300 000 ₽", one, c.norm("contrib", "ip_one_percent_rate"),
                              f"база {max(0.0, base_income):,.0f} ₽".replace(",", " "))]


# ---------------------------------------------------------------- НДС

@dataclass
class _Vat:
    amount: int
    net_revenue: float
    net_expenses: float
    variant: str
    lines: list[Line]
    deductible: bool = False


def _vat_general(c: _Ctx, exempt_note: str | None = None) -> _Vat:
    inp = c.inp
    g = float(c.v("vat", "general_rate"))
    out = inp.revenue * g / (1 + g)
    inp_vat = inp.expenses * inp.input_vat_share * g / (1 + g)
    amount = rub(max(0.0, out - inp_vat))
    lines = [Line("vat", f"НДС {g * 100:g}% с вычетом входного", amount, c.norm("vat", "general_rate"),
                  f"начислено {rub(out):,} ₽, к вычету {rub(inp_vat):,} ₽".replace(",", " "))]
    return _Vat(amount, inp.revenue - out, inp.expenses - inp_vat, "общая ставка с вычетами", lines, True)


def _vat_none(inp: TaxInput, note: str) -> _Vat:
    return _Vat(0, inp.revenue, inp.expenses, note, [])


def _vat_usn_special(c: _Ctx, rate_key: str) -> _Vat:
    inp = c.inp
    r = float(c.v("vat", rate_key))
    amount = rub(inp.revenue * r / (1 + r))
    return _Vat(amount, inp.revenue - inp.revenue * r / (1 + r), inp.expenses, f"ставка {r * 100:g}% без вычетов",
                [Line("vat", f"НДС {r * 100:g}% (специальная ставка УСН, без вычетов)", amount, c.norm("vat", rate_key))])


# ---------------------------------------------------------------- режимы

def _eligibility_usn(c: _Ctx, res: RegimeResult) -> bool:
    inp, r = c.inp, c.r
    ok = True
    lim = r.usn_limit
    c.used.update({"usn.income_limit_base", "usn.deflator", "usn.max_employees"})
    if inp.revenue > lim:
        res.reasons.append(f"Выручка {inp.revenue:,.0f} ₽ больше лимита УСН {lim:,.0f} ₽ ({inp.year}).".replace(",", " "))
        ok = False
    mx = int(c.v("usn", "max_employees"))
    if inp.employees > mx:
        res.reasons.append(f"Численность {inp.employees} больше {mx} человек (УСН).")
        ok = False
    return ok


def _usn_with_vat(c: _Ctx, is_income: bool, form: str) -> tuple[int, dict, list[Line], str, list[str]]:
    """Считает УСН целиком для заданного НДС-варианта и выбирает дешевле. -> (total, components, lines, variant, notes)."""
    inp = c.inp
    thr = float(c.v("vat", "usn_exempt_threshold"))
    notes: list[str] = []
    if inp.revenue <= thr:
        variants = [_vat_none(inp, "освобождение от НДС")]
        notes.append(f"Выручка не выше порога {thr:,.0f} ₽: НДС не платится (ст. 145 НК РФ).".replace(",", " "))
    else:
        variants = [_vat_general(c)]
        low_lim, high_lim = c.r.vat_low_limit, c.r.vat_high_limit
        if inp.revenue <= low_lim:
            variants.append(_vat_usn_special(c, "usn_special_rate_low"))
        elif inp.revenue <= high_lim:
            variants.append(_vat_usn_special(c, "usn_special_rate_high"))
        c.used.update({"vat.usn_special_rate_low_limit_base", "vat.usn_special_rate_high_limit_base"})
        notes.append(f"Выручка выше порога НДС для УСН {thr:,.0f} ₽: НДС платится; выбран вариант с меньшей нагрузкой.".replace(",", " "))

    best = None
    for vt in variants:
        t = _usn_core(c, is_income, form, vt)
        if best is None or t[0] < best[0]:
            best = (*t, vt.variant)
    total, comps, lines, variant = best
    return total, comps, lines, variant, notes


def _usn_core(c: _Ctx, is_income: bool, form: str, vt: _Vat) -> tuple[int, dict, list[Line]]:
    inp = c.inp
    net_rev, net_exp = vt.net_revenue, vt.net_expenses
    pay_c, pay_lines = payroll_contributions(c, "УСН")
    lines: list[Line] = []
    owner = 0
    owner_lines: list[Line] = []
    people = _has_payments_to_people(inp)
    if is_income:
        rate = float(c.v("usn", "rate_income"))
        raw = rub(net_rev * rate)
        if form == "ИП":
            owner, owner_lines = owner_contributions(c, net_rev)
        cap_share = float(c.v("usn", "reduction_cap_with_employees" if people or form == "ООО" else "reduction_cap_no_employees"))
        paid = owner + pay_c
        reduction = min(paid, rub(raw * cap_share))
        tax = raw - reduction
        lines.append(Line("tax", f"Налог УСН «доходы» {rate * 100:g}%", tax, c.norm("usn", "rate_income"),
                          f"начислено {raw:,} ₽ минус взносы {reduction:,} ₽ (предел {cap_share * 100:g}% налога)".replace(",", " ")))
    else:
        rate = float(c.v("usn", "rate_income_expenses"))
        profit_pre = net_rev - net_exp - inp.payroll - pay_c
        if form == "ИП":
            base_for_one = profit_pre if inp.year >= 2026 else net_rev
            owner, owner_lines = owner_contributions(c, base_for_one)
        base = profit_pre - owner
        normal = rub(max(0.0, base) * rate)
        minimum = rub(net_rev * float(c.v("usn", "min_tax_rate")))
        tax = max(normal, minimum)
        note = f"база {max(0.0, base):,.0f} ₽".replace(",", " ")
        if minimum > normal:
            note += f"; применён минимальный налог 1% доходов ({minimum:,} ₽)".replace(",", " ")
        lines.append(Line("tax", f"Налог УСН «доходы минус расходы» {rate * 100:g}%", tax, c.norm("usn", "rate_income_expenses"), note))
    lines += owner_lines + pay_lines + vt.lines
    comps = {"tax": tax, "vat": vt.amount, "owner_contrib": owner, "payroll_contrib": pay_c}
    return sum(comps.values()), comps, lines


def calc_usn(inp: TaxInput, form: str, is_income: bool) -> RegimeResult:
    c = _Ctx(inp)
    regime = "УСН 6%" if is_income else "УСН 15%"
    res = RegimeResult(id=f"{form}|{regime}", legal_form=form, regime=regime, eligible=True)
    if not _eligibility_usn(c, res):
        res.eligible = False
        return _finish(c, res)
    total, comps, lines, variant, notes = _usn_with_vat(c, is_income, form)
    res.total, res.components, res.lines, res.variant, res.notes = total, comps, lines, variant, notes
    if not is_income and inp.year < 2026 and form == "ИП":
        res.notes.append("Для 2025 года 1% с дохода ИП на УСН «доходы минус расходы» считается от выручки без расходов; "
                         "с 2026 года – от доходов за вычетом расходов (пп. 3.1 п. 9 ст. 430 НК РФ); для 2025 года прежняя редакция не сверена.")
    return _finish(c, res)


def calc_npd(inp: TaxInput, form: str) -> RegimeResult:
    c = _Ctx(inp)
    res = RegimeResult(id=f"{form}|НПД", legal_form=form, regime="НПД", eligible=True)
    if form not in c.v("npd", "allowed_legal_forms"):
        res.eligible = False
        res.reasons.append("НПД доступен только физическим лицам и ИП, организации (ООО) его применять не могут.")
        return _finish(c, res)
    lim = float(c.v("npd", "income_limit"))
    if inp.revenue > lim:
        res.eligible = False
        res.reasons.append(f"Доход {inp.revenue:,.0f} ₽ больше лимита НПД {lim:,.0f} ₽ в год.".replace(",", " "))
    if _has_payments_to_people(inp):
        res.eligible = False
        res.reasons.append("На НПД нельзя иметь работников по трудовым договорам.")
    if not res.eligible:
        return _finish(c, res)
    r1, r2 = float(c.v("npd", "rate_clients_individuals")), float(c.v("npd", "rate_clients_business"))
    tax = rub(inp.revenue * (inp.npd_b2c_share * r1 + (1 - inp.npd_b2c_share) * r2))
    res.lines = [Line("tax", "Налог на профессиональный доход", tax, c.norm("npd", "rate_clients_individuals"),
                      f"{inp.npd_b2c_share * 100:.0f}% дохода от физлиц по 4%, остальное по 6%")]
    res.components = {"tax": tax, "vat": 0, "owner_contrib": 0, "payroll_contrib": 0}
    res.total = tax
    res.notes.append("Страховые взносы на НПД не обязательны (пенсионные права формируются только при добровольных взносах).")
    return _finish(c, res)


def calc_ausn(inp: TaxInput, form: str) -> RegimeResult:
    c = _Ctx(inp)
    res = RegimeResult(id=f"{form}|АУСН", legal_form=form, regime="АУСН", eligible=True)
    lim = float(c.v("ausn", "income_limit"))
    mx = int(c.v("ausn", "max_employees"))
    c.used.add("ausn.experiment_until")
    if inp.revenue > lim:
        res.eligible = False
        res.reasons.append(f"Доход {inp.revenue:,.0f} ₽ больше лимита АУСН {lim:,.0f} ₽.".replace(",", " "))
    if inp.employees > mx:
        res.eligible = False
        res.reasons.append(f"Численность {inp.employees} больше {mx} человек (АУСН).")
    if inp.year > 2027:
        res.eligible = False
        res.reasons.append("Эксперимент по АУСН идёт до 31.12.2027.")
    av = R.ausn_available(inp.city_id, date(inp.year, 12, 31))
    av_start = R.ausn_available(inp.city_id, date(inp.year, 1, 1))
    if av is None:
        res.notes.append("Регион не указан или не из таблицы: проверьте, введён ли АУСН в вашем регионе.")
    elif not av:
        res.eligible = False
        res.reasons.append("В регионе бизнеса АУСН не введён региональным законом.")
    elif not av_start:
        res.notes.append("В регионе АУСН вводится в течение года: проверьте дату в configs/tax_rules/ausn_regions.yaml.")
    if not res.eligible:
        return _finish(c, res)
    pay_c, pay_lines = payroll_contributions(c, "АУСН")
    r1, r2 = float(c.v("ausn", "rate_income")), float(c.v("ausn", "rate_income_expenses"))
    tax1 = rub(inp.revenue * r1)
    base2 = inp.revenue - inp.expenses - inp.payroll
    tax2 = max(rub(max(0.0, base2) * r2), rub(inp.revenue * float(c.v("ausn", "min_tax_rate"))))
    if tax1 <= tax2:
        tax, variant, nm = tax1, "объект «доходы» 8%", "Налог АУСН «доходы» 8%"
    else:
        tax, variant, nm = tax2, "объект «доходы минус расходы» 20%", "Налог АУСН «доходы минус расходы» 20%"
    res.variant = variant
    res.lines = [Line("tax", nm, tax, c.norm("ausn", "rate_income"), f"«доходы» 8%: {tax1:,} ₽; «доходы минус расходы» 20%: {tax2:,} ₽".replace(",", " "))] + pay_lines
    res.components = {"tax": tax, "vat": 0, "owner_contrib": 0, "payroll_contrib": pay_c}
    res.total = tax + pay_c
    res.notes.append("На АУСН нет НДС и взносов ИП за себя; объект налогообложения выбирают на год вперёд – показан более выгодный.")
    return _finish(c, res)


def calc_psn(inp: TaxInput, form: str) -> RegimeResult:
    c = _Ctx(inp)
    res = RegimeResult(id=f"{form}|ПСН", legal_form=form, regime="ПСН", eligible=True)
    if form not in c.v("psn", "allowed_legal_forms"):
        res.eligible = False
        res.reasons.append("ПСН применяют только индивидуальные предприниматели.")
        return _finish(c, res)
    lim = float(c.v("psn", "income_limit"))
    mx = int(c.v("psn", "max_employees"))
    if inp.revenue > lim:
        res.eligible = False
        res.reasons.append(f"Доход {inp.revenue:,.0f} ₽ больше лимита ПСН {lim:,.0f} ₽ ({inp.year}).".replace(",", " "))
    if inp.employees > mx:
        res.eligible = False
        res.reasons.append(f"Численность {inp.employees} больше {mx} человек (ПСН).")
    if inp.activity == "wholesale":
        res.eligible = False
        res.reasons.append("Оптовая торговля и торговля по договорам поставки на ПСН не переводится.")
    area = float(c.v("psn", "retail_area_limit_m2"))
    if inp.activity in ("retail", "catering") and inp.retail_area_m2 is not None and inp.retail_area_m2 > area:
        res.eligible = False
        res.reasons.append(f"Площадь зала {inp.retail_area_m2:g} м² больше {area:g} м² (ПСН).")
    if not res.eligible:
        return _finish(c, res)
    if inp.patent_cost is None:
        res.needs_input = True
        res.reasons.append("Введите стоимость патента из калькулятора ФНС для вашего региона и вида деятельности: региональный "
                           "потенциальный доход в справочнике не заполнен (не сверен с официальными источниками).")
        return _finish(c, res)
    cost = rub(inp.patent_cost)
    potential = inp.patent_cost / float(c.v("psn", "rate"))
    owner, owner_lines = owner_contributions(c, potential) if form == "ИП" else (0, [])
    pay_c, pay_lines = payroll_contributions(c, "ПСН")
    people = _has_payments_to_people(inp)
    cap = float(c.v("psn", "reduction_cap_with_employees" if people else "reduction_cap_no_employees"))
    reduction = min(owner + pay_c, rub(cost * cap))
    tax = cost - reduction
    res.lines = [Line("tax", "Стоимость патента", tax, c.norm("psn", "rate"),
                      f"патент {cost:,} ₽ минус взносы {reduction:,} ₽ (предел {cap * 100:g}%)".replace(",", " "))] + owner_lines + pay_lines
    res.components = {"tax": tax, "vat": 0, "owner_contrib": owner, "payroll_contrib": pay_c}
    res.total = tax + owner + pay_c
    res.notes.append("1% взносов считается от потенциально возможного дохода (патент ÷ 6%).")
    res.notes.append("Выручка по ПСН в расчёте не облагается; НДС на ПСН нет.")
    return _finish(c, res)


def calc_osno(inp: TaxInput, form: str) -> RegimeResult:
    c = _Ctx(inp)
    res = RegimeResult(id=f"{form}|ОСНО", legal_form=form, regime="ОСНО", eligible=True)
    exempt_q = float(c.v("vat", "exempt_quarter_revenue"))
    if inp.revenue / 4 <= exempt_q:
        vt = _vat_none(inp, "освобождение по ст. 145 НК РФ")
        res.notes.append(f"Выручка за три месяца не выше {exempt_q:,.0f} ₽: можно получить освобождение от НДС (уведомление в ИФНС).".replace(",", " "))
    else:
        vt = _vat_general(c)
    net_rev, net_exp = vt.net_revenue, vt.net_expenses
    pay_c, pay_lines = payroll_contributions(c, "ОСНО")
    if form == "ИП":
        profit_pre = net_rev - net_exp - inp.payroll - pay_c
        owner, owner_lines = owner_contributions(c, profit_pre)
        base = max(0.0, profit_pre - owner)
        tax, detail = _ndfl(c, base)
        lines = [Line("tax", "НДФЛ ИП (прогрессивная шкала)", tax, c.norm("osno", "ndfl_brackets"), detail)] + owner_lines
    else:
        owner = 0
        base = max(0.0, net_rev - net_exp - inp.payroll - pay_c)
        rate = float(c.v("osno", "profit_tax_rate"))
        tax = rub(base * rate)
        lines = [Line("tax", f"Налог на прибыль {rate * 100:g}%", tax, c.norm("osno", "profit_tax_rate"),
                      f"база {base:,.0f} ₽".replace(",", " "))]
        res.notes.append("Налог на имущество и дивиденды владельцев не учтены.")
    res.lines = lines + pay_lines + vt.lines
    res.components = {"tax": tax, "vat": vt.amount, "owner_contrib": owner, "payroll_contrib": pay_c}
    res.total = tax + vt.amount + owner + pay_c
    res.variant = vt.variant
    return _finish(c, res)


def _ndfl(c: _Ctx, base: float) -> tuple[int, str]:
    brackets = c.v("osno", "ndfl_brackets")
    tax, prev = 0.0, 0.0
    for upper, rate in brackets:
        top = base if upper is None else min(base, upper)
        if top > prev:
            tax += (top - prev) * rate
        prev = upper if upper is not None else prev
        if upper is None or base <= upper:
            break
    return rub(tax), f"база {base:,.0f} ₽ (доходы минус расходы и взносы)".replace(",", " ")


def _finish(c: _Ctx, res: RegimeResult) -> RegimeResult:
    res.params_used = sorted(c.used)
    res.unverified = sorted(k for k in c.used if not c.r.p(*k.split(".", 1)).get("verified"))
    return res


CALCS = {"НПД": calc_npd, "УСН 6%": lambda i, f: calc_usn(i, f, True), "УСН 15%": lambda i, f: calc_usn(i, f, False),
         "АУСН": calc_ausn, "ПСН": calc_psn, "ОСНО": calc_osno}


def calc_regime(inp: TaxInput, form: str, regime: str) -> RegimeResult:
    return CALCS[regime](inp, form)


def compare(inp: TaxInput, current: tuple[str, str] | None = None) -> dict:
    """Сравнение всех режимов для обеих форм. current = (форма, режим) – текущий режим бизнеса, если известен."""
    inp = inp.clean()
    year = R.supported_year(inp.year)
    inp.year = year
    rows: list[RegimeResult] = []
    for form in FORMS:
        for regime in REGIMES:
            rows.append(CALCS[regime](inp, form))
    ok = [r for r in rows if r.eligible and r.total is not None]
    best = min(ok, key=lambda r: r.total) if ok else None
    cur = next((r for r in rows if current and (r.legal_form, r.regime) == current), None)
    saving = None
    if best and cur and cur.total is not None:
        saving = cur.total - best.total
    rec = None
    if best:
        rec = {"id": best.id, "legal_form": best.legal_form, "regime": best.regime, "total": best.total, "variant": best.variant,
               "saving_vs_current": saving, "current_id": cur.id if cur else None,
               "current_total": cur.total if cur else None}
    return {"year": year, "inputs": asdict(inp), "rows": [r.to_dict() for r in rows], "best": rec,
            "notes": ["Ориентир, а не налоговая консультация: проверьте расчёт с бухгалтером.",
                      "Для ООО нагрузка не включает дивиденды владельцев; смена формы (ООО → ИП) требует перерегистрации и учитывает не все последствия."],
            "unverified_total": sorted({u for r in rows for u in r.unverified})}
