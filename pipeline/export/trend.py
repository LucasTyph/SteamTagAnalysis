"""How many games go unnoticed, measured at the same age (P3.5): `unnoticed/trend.json`.

Today's review totals make recent years look worse simply because their games have had
less time. This uses the random sample in `tracking-data/history` instead (see
pipeline/tracking/history.py): every game is measured over its first two calendar months
and its first twelve.

Estimates are stratified by release month and weighted by how many games came out that
month, with 90% intervals. `poor` is a share of the sampled games that got 10+ reviews
in their first year. Games removed from Steam can't be sampled.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date
from pathlib import Path

from pipeline.tracking import history

UNNOTICED_BELOW = 10
POOR_BELOW = 60
PLATEAU_FROM = 2018
Z90 = 1.645

GROUPS_SQL = """
SELECT appid,
       COUNT(*) OVER (PARTITION BY dev_key, year(first_release)) AS dev_year,
       COUNT(DISTINCT COALESCE(dev_key_raw, dev_key)) OVER (PARTITION BY dev_key) AS grp
FROM games WHERE NOT is_coming_soon AND first_release IS NOT NULL
"""
MONTHS_SQL = """
SELECT strftime(first_release, '%Y-%m') AS month, COUNT(*) FROM games
WHERE NOT is_coming_soon AND first_release IS NOT NULL
  AND first_release::DATE <= COALESCE(TRY_CAST(? AS DATE), current_date)
GROUP BY 1
"""


class Estimator:
    """Shares of all released games, estimated from sampled games by release month."""

    def __init__(self, population: dict[str, int]):
        self.population = population

    def share(self, rows: list[dict], num, den=lambda r: True) -> tuple[float, float] | None:
        """(share, standard error) of rows matching `num` among those matching `den`."""
        strata: dict[str, list[dict]] = defaultdict(list)
        for r in rows:
            strata[r["month"]].append(r)
        size = {m: max(self.population.get(m, 0), len(rs)) for m, rs in strata.items()}
        top = bottom = 0.0
        for m, rs in strata.items():
            w = size[m] / len(rs)
            top += w * sum(1 for r in rs if den(r) and num(r))
            bottom += w * sum(1 for r in rs if den(r))
        if not bottom:
            return None
        p = top / bottom
        var = 0.0
        for m, rs in strata.items():
            n, big = len(rs), size[m]
            if n < 2:
                continue
            e = [(bool(num(r)) - p) if den(r) else 0.0 for r in rs]
            mean = sum(e) / n
            s2 = sum((x - mean) ** 2 for x in e) / (n - 1)
            var += big**2 * (1 - n / big) * s2 / n
        return p, var**0.5 / bottom

    def interval(self, rows: list[dict], num, den=lambda r: True) -> list[float] | None:
        """[share, low, high] in percent, with a 90% interval."""
        est = self.share(rows, num, den)
        if est is None:
            return None
        p, se = est
        low, high = max(0.0, p - Z90 * se), min(1.0, p + Z90 * se)
        return [round(100 * v, 1) for v in (p, low, high)]


def _is_unnoticed(window: str):
    return lambda r: r[window] < UNNOTICED_BELOW


def load_rows(tracking_dir: Path, groups: dict[int, tuple[int, int]]) -> list[dict]:
    results = history.load_results(tracking_dir)
    rows = []
    for s in history.load_sample(tracking_dir):
        appid = int(s["appid"])
        r = results.get(appid)
        if r is None:
            continue
        dev_year, grp = groups.get(appid, (1, 1))
        year_up, year_down = int(r["year_up"]), int(r["year_down"])
        year = year_up + year_down
        rows.append(
            {
                "month": s["release"][:7],
                "quarter": s["quarter"],
                "early": int(r["early_up"]) + int(r["early_down"]),
                "year": year,
                "rated": year >= UNNOTICED_BELOW,
                "poor": year > 0 and 100 * year_up / year < POOR_BELOW,
                "observed": int(r["months_observed"]),
                "group": "clone" if grp > 1 else "prolific" if dev_year >= 10 else "other",
            }
        )
    return rows


def compute(
    rows: list[dict], population: dict[str, int], as_of: str | None, sample_size: int
) -> dict:
    est = Estimator(population)
    early = [r for r in rows if r["observed"] >= history.EARLY_MONTHS]
    full = [r for r in rows if r["observed"] >= history.YEAR_MONTHS]
    released: dict[str, int] = defaultdict(int)
    for m, n in population.items():
        released[history.quarter(date.fromisoformat(f"{m}-01"))] += n

    quarters = []
    for q in sorted({r["quarter"] for r in early}):
        e = [r for r in early if r["quarter"] == q]
        y = [r for r in full if r["quarter"] == q]
        quarters.append(
            {
                "quarter": q,
                "months": sorted({r["month"] for r in e}),
                "released": released[q],
                "sampled": len(e),
                "early_zero": est.interval(e, lambda r: r["early"] == 0),
                "early_under": est.interval(e, _is_unnoticed("early")),
                "year_under": est.interval(y, _is_unnoticed("year")) if len(y) == len(e) else None,
            }
        )

    years = []
    for year in sorted({r["month"][:4] for r in full}):
        y = [r for r in full if r["month"].startswith(year)]
        if len({r["month"] for r in y}) < 12:
            continue  # only whole years
        gone = _is_unnoticed("year")
        counts = sorted(r["year"] for r in y)
        years.append(
            {
                "year": int(year),
                "released": sum(n for m, n in population.items() if m.startswith(year)),
                "sampled": len(y),
                "zero": est.interval(y, lambda r: r["year"] == 0),
                "under": est.interval(y, gone),
                "median": counts[len(counts) // 2],
                "poor": est.interval(y, lambda r: r["poor"], lambda r: r["rated"]),
                "under_other": est.interval(y, gone, lambda r: r["group"] == "other"),
                "from": {
                    g: est.interval(y, lambda r, g=g: r["group"] == g, gone)
                    for g in ("clone", "prolific", "other")
                },
            }
        )
    return {
        "as_of": as_of,
        "unnoticed_below": UNNOTICED_BELOW,
        "poor_below": POOR_BELOW,
        "sample": sample_size,
        "quarters": quarters,
        "years": years,
        "plateau": _plateau(quarters),
        "recent": _recent(est, early, quarters),
    }


def _plateau(quarters: list[dict]) -> dict | None:
    """Straight-line change per year in the first-year unnoticed share since PLATEAU_FROM."""
    from scipy import stats

    pts = [
        (int(q["quarter"][:4]) + (int(q["quarter"][-1]) - 1) / 4, q["year_under"][0])
        for q in quarters
        if q["year_under"] and int(q["quarter"][:4]) >= PLATEAU_FROM
    ]
    if len(pts) < 8:
        return None
    fit = stats.linregress([x for x, _ in pts], [y for _, y in pts])
    half = stats.t.ppf(0.95, len(pts) - 2) * fit.stderr
    return {
        "from": PLATEAU_FROM,
        "to": int(pts[-1][0]),
        "mean": round(sum(y for _, y in pts) / len(pts), 1),
        "slope": round(float(fit.slope), 2),
        "low": round(float(fit.slope - half), 2),
        "high": round(float(fit.slope + half), 2),
    }


def _recent(est: Estimator, early: list[dict], quarters: list[dict]) -> dict | None:
    """The newest measured quarter against the same calendar months a year earlier."""
    if not quarters:
        return None
    months = quarters[-1]["months"]
    before = [f"{int(m[:4]) - 1}{m[4:]}" for m in months]
    now = [r for r in early if r["month"] in months]
    then = [r for r in early if r["month"] in before]
    if not now or not then:
        return None
    out: dict = {"months": months, "n": len(now), "n_before": len(then)}
    for key, num in (("zero", lambda r: r["early"] == 0), ("under", _is_unnoticed("early"))):
        (p, se), (p0, se0) = est.share(now, num), est.share(then, num)
        half = Z90 * (se**2 + se0**2) ** 0.5
        out[key] = {
            "now": round(100 * p, 1),
            "before": round(100 * p0, 1),
            "diff": [round(100 * v, 1) for v in (p - p0, p - p0 - half, p - p0 + half)],
        }
    return out


def export(con, tracking_dir: Path, out: Path, as_of: str | None) -> dict | None:
    """Write trend.json; does nothing when the history sample isn't available."""
    groups = {a: (d, g) for a, d, g in con.execute(GROUPS_SQL).fetchall()}
    rows = load_rows(tracking_dir, groups)
    if not rows:
        return None
    population = dict(con.execute(MONTHS_SQL, [as_of or None]).fetchall())
    doc = compute(rows, population, as_of, len(history.load_sample(tracking_dir)))
    out.mkdir(parents=True, exist_ok=True)
    (out / "trend.json").write_text(json.dumps(doc, separators=(",", ":")), "utf-8")
    return doc
