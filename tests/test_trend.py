from datetime import date

import pytest

from pipeline.export import trend
from pipeline.tracking import history


def row(month, year=100, early=50, observed=24, **extra):
    q = history.quarter(date.fromisoformat(f"{month}-01"))
    base = {
        "month": month,
        "quarter": q,
        "early": early,
        "year": year,
        "rated": year >= 10,
        "poor": False,
        "observed": observed,
        "group": "other",
    }
    return {**base, **extra}


def test_shares_are_weighted_by_how_many_games_each_month_released():
    # January: 900 games released, 100 sampled, 20% unnoticed. February: all 100 sampled, 80%.
    rows = [row("2020-01", year=0 if i < 20 else 50) for i in range(100)]
    rows += [row("2020-02", year=0 if i < 80 else 50) for i in range(100)]
    est = trend.Estimator({"2020-01": 900, "2020-02": 100})
    share, low, high = est.interval(rows, lambda r: r["year"] < 10)
    assert share == pytest.approx(26.0)  # 0.9 * 20% + 0.1 * 80%
    # Only January is uncertain: 0.9 * 1.645 * sqrt(0.16 / 99 * (1 - 100 / 900)), in percent
    assert high - share == pytest.approx(5.6, abs=0.1) and share - low == pytest.approx(
        5.6, abs=0.1
    )
    # sampling every game of a month leaves nothing uncertain
    feb = [r for r in rows if r["month"] == "2020-02"]
    assert est.interval(feb, lambda r: r["year"] < 10) == [80.0, 80.0, 80.0]


def test_shares_can_be_of_a_subset():
    rows = [row("2020-01", year=50, poor=i < 10) for i in range(40)]
    rows += [row("2020-01", year=0) for _ in range(60)]
    est = trend.Estimator({"2020-01": 100})
    assert est.interval(rows, lambda r: r["poor"], lambda r: r["rated"])[0] == 25.0  # 10 of 40
    assert est.interval(rows, lambda r: True, lambda r: False) is None


def test_compute_uses_only_finished_windows_and_compares_like_for_like():
    rows = [row(f"2020-{m:02d}", year=0 if i < 5 else 50) for m in range(1, 13) for i in range(10)]
    # October 2025 (finished year) and October 2026 (only the first two months have passed)
    rows += [row("2025-10", early=0 if i < 20 else 50) for i in range(100)]
    rows += [row("2026-10", early=0 if i < 60 else 50, observed=2) for i in range(100)]
    rows += [row("2026-11", early=0, observed=1) for _ in range(50)]  # nothing has passed yet
    pop = {f"2020-{m:02d}": 1000 for m in range(1, 13)} | {"2025-10": 2000, "2026-10": 4000}
    doc = trend.compute(rows, pop, "2026-12-01", len(rows))

    assert [y["year"] for y in doc["years"]] == [2020]  # 2025 has one month, 2026 isn't over
    assert doc["years"][0]["under"][0] == 50.0
    last = doc["quarters"][-1]
    assert last["quarter"] == "2026Q4" and last["months"] == ["2026-10"]
    assert last["year_under"] is None and last["sampled"] == 100
    r = doc["recent"]
    assert (r["zero"]["now"], r["zero"]["before"]) == (60.0, 20.0)
    assert r["zero"]["diff"][1] > 0  # a 40-point gap is well outside chance
