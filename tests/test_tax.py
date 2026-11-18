"""Этап 7, налоги: эталонные расчёты (35 случаев, точно до рубля), правила как данные, пороги, календарь, сигналы."""

import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.tax import calc  # noqa: E402
from engine.tax import rules as R  # noqa: E402

GOLDEN = yaml.safe_load(open(ROOT / "tests" / "fixtures" / "tax" / "golden_cases.yaml", encoding="utf-8"))


def test_golden_count():
    assert len(GOLDEN) >= 30
    assert len({c["id"] for c in GOLDEN}) == len(GOLDEN)


@pytest.mark.parametrize("case", GOLDEN, ids=[c["id"] for c in GOLDEN])
def test_golden(case):
    inp = calc.TaxInput(year=case["year"], **case["input"]).clean()
    res = calc.calc_regime(inp, case["form"], case["regime"])
    exp = case["expect"]
    assert res.eligible == exp["eligible"], res.reasons
    if "needs_input" in exp:
        assert res.needs_input == exp["needs_input"]
        assert res.total is None
    if "total" in exp:
        assert res.total == exp["total"], (res.total, res.components)
        for k in ("tax", "vat", "owner_contrib", "payroll_contrib"):
            if k in exp:
                assert res.components[k] == exp[k], (k, res.components)
        assert sum(res.components.values()) == res.total
    if "variant" in exp:
        assert res.variant == exp["variant"]
    if not exp["eligible"]:
        assert res.reasons and res.total is None


def test_rules_structure():
    for y in R.YEARS:
        r = R.rules_for(y)
        for p in r.flat():
            for key in ("value", "unit", "valid_from", "valid_to", "norm", "source_url", "verified"):
                assert key in p, (y, p["id"], key)
            assert p["source_url"].startswith("https://"), p["id"]
            if not p["verified"]:
                assert p.get("note"), (y, p["id"])
    assert R.rules_for(2026).usn_limit == 490_500_000
    assert R.rules_for(2026).vat_low_limit == 272_500_000
    assert R.rules_for(2025).usn_limit == 450_000_000


def test_compare_best_and_unverified():
    inp = calc.TaxInput(year=2026, revenue=12_000_000, expenses=6_000_000, payroll=2_400_000, employees=4, city_id="kazan")
    out = calc.compare(inp, ("ООО", "УСН 6%"))
    assert len(out["rows"]) == 12
    assert out["best"]["total"] == min(r["total"] for r in out["rows"] if r["eligible"] and r["total"] is not None)
    assert out["best"]["saving_vs_current"] == out["best"]["current_total"] - out["best"]["total"]
    assert any(r["id"] == "ИП|ПСН" and r["needs_input"] for r in out["rows"])
    assert "ausn.rate_income" in out["unverified_total"]


def test_year_out_of_range_is_clamped():
    out = calc.compare(calc.TaxInput(year=2031, revenue=1_000_000))
    assert out["year"] == 2027
