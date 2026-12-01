"""Low-effort signals vs outcomes, and who releases the unnoticed games (P3.5, part 1).

Writes `unnoticed/quality.json` with three parts:

- `signals`: for each store-page signal, games released 2023 onward that are at least
  a year old: the share *unnoticed* (fewer than 10 reviews) and *poorly received*
  (under 60% positive, among games with 10+ reviews) with and without the signal,
  compared within each release year, plus an adjusted gap from a logistic regression
  that holds the other signals, year, price band and early access equal.
- `effort`: the same outcomes by how many of the effort signals a page lacks.
- `years`: per release year, the share of releases with each signal and the
  composition of releases and unnoticed games: clone groups, prolific developers
  (10+ releases that year), everyone else.

The signals describe store pages *today*, not at launch: games that took off may have
added languages, achievements or links later, which inflates the gaps. The tracker's
launch-day pages (P3.4) will allow a cleaner test for new releases.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

UNNOTICED_BELOW = 10
POOR_BELOW = 60
VALIDATION_FROM = 2023
MIN_AGE_DAYS = 365

# key, label, SQL condition over the per-game table below
SIGNALS = [
    ("few_screenshots", "Only the minimum 5 screenshots", "screenshots <= 5"),
    ("one_language", "One language", "languages <= 1"),
    ("short_description", "Description under 100 words", "desc_words < 100"),
    ("no_links", "No website or social links", "links = 0"),
    ("no_achievements", "No achievements", "NOT achievements"),
    ("no_trailer", "No trailer", "trailers = 0"),
    ("under_2_dollars", "Priced under $2", "NOT free AND price < 2"),
    ("free", "Free to play", "free"),
    ("early_access", "Early access", "ea"),
    ("clone_group", "Developer in a clone group", "grp > 1"),
    ("prolific", "Developer released 10+ games that year", "dev_year >= 10"),
]
# The effort score counts the page-effort signals a game shows.
EFFORT = ["few_screenshots", "one_language", "short_description", "no_links", "no_achievements"]

GAMES_SQL = """
SELECT g.appid, year(g.first_release) AS year, g.first_release::DATE AS release,
       g.review_count AS n, g.pct_positive AS pct, COALESCE(g.price_usd, 0) AS price,
       g.is_free AS free, g.is_early_access AS ea,
       s.screenshots, s.trailers, s.languages, s.desc_words, s.links,
       list_contains(s.feature_categories, 22) AS achievements,
       COUNT(*) OVER (PARTITION BY g.dev_key, year(g.first_release)) AS dev_year,
       COUNT(DISTINCT COALESCE(g.dev_key_raw, g.dev_key)) OVER (PARTITION BY g.dev_key) AS grp
FROM games g JOIN game_signals s USING (appid)
WHERE NOT g.is_coming_soon AND g.first_release IS NOT NULL
  AND g.first_release::DATE <= COALESCE(TRY_CAST(? AS DATE), current_date)
  AND year(g.first_release) >= 2014
"""


def _games(con, as_of: str | None) -> dict[str, np.ndarray]:
    cols = ", ".join(f"({cond}) AS {key}" for key, _, cond in SIGNALS)
    return con.sql(
        f"SELECT year, release, n, pct, price, free, ea, {cols} FROM ({GAMES_SQL})",
        params=[as_of or None],
    ).fetchnumpy()


def _pct(x: np.ndarray) -> float | None:
    return round(100 * float(x.mean()), 1) if len(x) else None


def _within_year_gap(flag, outcome, year, mask) -> tuple[float | None, float | None, float | None]:
    """Shares with / without the flag, and their gap averaged over years (weighted by games)."""
    m = mask & ~np.isnan(outcome)
    gaps, weights = [], []
    for y in np.unique(year[m]):
        sel = m & (year == y)
        a, b = outcome[sel & flag], outcome[sel & ~flag]
        if len(a) >= 20 and len(b) >= 20:
            gaps.append(a.mean() - b.mean())
            weights.append(sel.sum())
    gap = round(100 * float(np.average(gaps, weights=weights)), 1) if gaps else None
    return _pct(outcome[m & flag]), _pct(outcome[m & ~flag]), gap


def _adjusted(X: np.ndarray, y: np.ndarray, years: np.ndarray, price: np.ndarray) -> list[float]:
    """Average marginal effect (pp) of each signal column in a logistic regression with
    year dummies and price bands: mean change in predicted probability, signal on vs off."""
    from sklearn.linear_model import LogisticRegression

    yrs = np.unique(years)
    bands = np.digitize(price, [0.01, 2, 5, 10, 20])
    controls = np.column_stack(
        [(years == v).astype(float) for v in yrs[1:]]
        + [(bands == b).astype(float) for b in range(1, 6)]
    )
    Z = np.column_stack([X.astype(float), controls])
    model = LogisticRegression(max_iter=2000, C=10.0).fit(Z, y)
    out = []
    for j in range(X.shape[1]):
        on, off = Z.copy(), Z.copy()
        on[:, j], off[:, j] = 1.0, 0.0
        out.append(
            round(
                100
                * float((model.predict_proba(on)[:, 1] - model.predict_proba(off)[:, 1]).mean()),
                1,
            )
        )
    return out


def compute(con, as_of: str | None) -> dict:
    g = _games(con, as_of)
    year = g["year"].astype(int)
    n = g["n"].astype(float)
    pct = np.ma.filled(np.ma.asarray(g["pct"], dtype=float), np.nan)  # NULL → NaN
    flags = {key: np.ma.filled(np.ma.asarray(g[key]), False).astype(bool) for key, _, _ in SIGNALS}
    unnoticed = (n < UNNOTICED_BELOW).astype(float)
    poor = np.where(n >= UNNOTICED_BELOW, (pct < POOR_BELOW).astype(float), np.nan)

    as_of_day = np.datetime64(as_of) if as_of else np.datetime64("today")
    old_enough = (year >= VALIDATION_FROM) & (
        g["release"].astype("datetime64[D]") <= as_of_day - np.timedelta64(MIN_AGE_DAYS, "D")
    )

    keys = [k for k, _, _ in SIGNALS]
    X = np.column_stack([flags[k] for k in keys])[old_enough]
    adj_unnoticed = _adjusted(X, unnoticed[old_enough], year[old_enough], g["price"][old_enough])
    rated = old_enough & ~np.isnan(poor)
    adj_poor = _adjusted(
        np.column_stack([flags[k] for k in keys])[rated],
        poor[rated],
        year[rated],
        g["price"][rated],
    )

    signals = []
    for i, (key, label, _cond) in enumerate(SIGNALS):
        f = flags[key]
        u_with, u_without, u_gap = _within_year_gap(f, unnoticed, year, old_enough)
        p_with, p_without, p_gap = _within_year_gap(f, poor, year, old_enough)
        signals.append(
            {
                "key": key,
                "label": label,
                "share": _pct(f[old_enough].astype(float)),
                "games": int((f & old_enough).sum()),
                "unnoticed_with": u_with,
                "unnoticed_without": u_without,
                "unnoticed_gap": u_gap,
                "unnoticed_adjusted": adj_unnoticed[i],
                "poor_with": p_with,
                "poor_without": p_without,
                "poor_gap": p_gap,
                "poor_adjusted": adj_poor[i],
                "effort": key in EFFORT,
            }
        )

    score = sum(flags[k].astype(int) for k in EFFORT)
    effort = []
    for s in range(len(EFFORT) + 1):
        sel = old_enough & (score == s)
        effort.append(
            {
                "lacking": s,
                "games": int(sel.sum()),
                "share": _pct((score[old_enough] == s).astype(float)),
                "unnoticed": _pct(unnoticed[sel]),
                "poor": _pct(poor[sel & ~np.isnan(poor)]),
            }
        )

    years = []
    clone, prolific = flags["clone_group"], flags["prolific"]
    other = ~clone & ~prolific
    for y in np.unique(year):
        sel = year == y
        groups = {}
        for name, m in (("clone_group", clone), ("prolific", prolific & ~clone), ("other", other)):
            groups[name] = {
                "share_of_releases": _pct(m[sel].astype(float)),
                "share_of_unnoticed": _pct(m[sel & (unnoticed == 1)].astype(float)),
                "unnoticed": _pct(unnoticed[sel & m]),
            }
        years.append(
            {
                "year": int(y),
                "releases": int(sel.sum()),
                "unnoticed": _pct(unnoticed[sel]),
                "signals": {k: _pct(flags[k][sel].astype(float)) for k in keys},
                "effort_3plus": _pct((score[sel] >= 3).astype(float)),
                "groups": groups,
            }
        )
    return {
        "as_of": as_of,
        "unnoticed_below": UNNOTICED_BELOW,
        "poor_below": POOR_BELOW,
        "validation": {
            "from_year": VALIDATION_FROM,
            "min_age_days": MIN_AGE_DAYS,
            "games": int(old_enough.sum()),
            "rated_games": int(rated.sum()),
        },
        "effort_signals": EFFORT,
        "signals": signals,
        "effort": effort,
        "years": years,
    }


def export(con, out: Path, as_of: str | None) -> dict:
    doc = compute(con, as_of)
    out.mkdir(parents=True, exist_ok=True)
    (out / "quality.json").write_text(json.dumps(doc, separators=(",", ":")), "utf-8")
    return doc
