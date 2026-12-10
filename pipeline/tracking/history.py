"""Reviews at a fixed age, for a random sample of games from each release quarter (P3.3).

Comparing years by today's review totals favours old games, which have had years to
collect reviews. This measures every sampled game over the same stretch after launch:

- `early`: reviews in the launch month and the month after (about the first 1-2 months)
- `year`: reviews in the first 12 calendar months, starting with the launch month

Review histograms come in monthly buckets for older games (weekly ones are summed into
months), so the windows are calendar months rather than exact days; every year is
measured the same way. A window only counts once it has fully passed.

Files in the tracking directory (`tracking-data` branch):
    history/sample.csv    appid, quarter, release (drawn once from the main dataset)
    history/reviews.csv   per sampled game: window counts, totals, fetch date

The sample is stratified by quarter and seeded, so it's reproducible. Each month since the
first draw is added once it's over (`extend_sample`), and a game is measured when its first
window has passed and again when its first year has. It can only
include games still listed on Steam: removed games (often the worst) are missing.
"""

from __future__ import annotations

import csv
import json
import random
from collections.abc import Callable
from datetime import date
from pathlib import Path

from pipeline.build.timelines import parse_histogram
from pipeline.fetch.client import FetchError, SteamClient, Stopped
from pipeline.fetch.perapp import STAGES as PERAPP_STAGES
from pipeline.tracking import launch

SAMPLE_FILE = Path("history") / "sample.csv"
RESULTS_FILE = Path("history") / "reviews.csv"
SAMPLE_COLS = ("appid", "quarter", "release")
RESULT_COLS = (
    "appid", "early_up", "early_down", "year_up", "year_down", "total_up", "total_down",
    "months_observed", "first_review", "fetched_on",
)  # fmt: skip
EARLY_MONTHS = 2
YEAR_MONTHS = 12
PER_MONTH = 200  # games added for each new release month


def quarter(d: date) -> str:
    return f"{d.year}Q{(d.month - 1) // 3 + 1}"


def months_between(a: date, b: date) -> int:
    """Whole calendar months from a's month to b's month."""
    return (b.year - a.year) * 12 + (b.month - a.month)


# --- sample ------------------------------------------------------------------------------


def draw_sample(
    releases: list[tuple[int, date]], per_quarter: int, first: str, seed: int = 0
) -> list[dict]:
    """Up to `per_quarter` random games per release quarter from `first` on."""
    by_q: dict[str, list[tuple[int, date]]] = {}
    for appid, released in releases:
        q = quarter(released)
        if q >= first:
            by_q.setdefault(q, []).append((appid, released))
    rng = random.Random(seed)
    rows = []
    for q in sorted(by_q):
        games = sorted(by_q[q])
        picked = games if len(games) <= per_quarter else rng.sample(games, per_quarter)
        rows += [{"appid": a, "quarter": q, "release": d.isoformat()} for a, d in sorted(picked)]
    return rows


def extend_sample(dir: Path, months_dir: Path, per_month: int = PER_MONTH, seed: int = 0) -> int:
    """Add a random sample of each finished release month the sample doesn't cover yet.

    Reads the site's monthly files (unnoticed/<YYYY-MM>.json), which list every released
    game: full rows for games under 10 reviews and app IDs for the rest, whose exact day
    isn't listed (the windows only need the month). Returns how many games were added.
    """
    sample = load_sample(dir)
    index = months_dir / "index.json"
    if not sample or not index.exists():
        return 0
    as_of = json.loads(index.read_text("utf-8"))["last_checked"]
    covered = {r["release"][:7] for r in sample}
    added: list[dict] = []
    for path in sorted(months_dir.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9].json")):
        month = path.stem
        if month in covered or month < min(covered) or month >= as_of[:7]:
            continue
        doc = json.loads(path.read_text("utf-8"))
        a, rel = doc["cols"].index("appid"), doc["cols"].index("release")
        games = [(r[a], r[rel]) for r in doc["rows"]]
        games = sorted(games + [(g, f"{month}-01") for g in doc["noticed"]])
        picked = random.Random(f"{seed}-{month}").sample(games, min(per_month, len(games)))
        q = quarter(date.fromisoformat(f"{month}-01"))
        added += [{"appid": g, "quarter": q, "release": d} for g, d in sorted(picked)]
    if added:
        save_sample(dir, sample + added)
    return len(added)


def due(released: date, result: dict | None, today: date) -> bool:
    """Whether a sampled game has a window that has passed but isn't measured yet."""
    passed = months_between(released, today)
    if result is None:
        return passed >= EARLY_MONTHS
    measured = int(result["months_observed"])
    return any(measured < w <= passed for w in (EARLY_MONTHS, YEAR_MONTHS))


def save_sample(dir: Path, rows: list[dict]) -> None:
    _write(dir / SAMPLE_FILE, SAMPLE_COLS, rows, append=False)


def load_sample(dir: Path) -> list[dict]:
    return _read(dir / SAMPLE_FILE)


def load_results(dir: Path) -> dict[int, dict]:
    return {int(r["appid"]): r for r in _read(dir / RESULTS_FILE)}


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _write(path: Path, cols, rows: list[dict], append: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists() or not append
    with path.open("a" if append else "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
        if new:
            w.writeheader()
        w.writerows(rows)


# --- measuring one game --------------------------------------------------------------------


def windows(body: dict, appid: int, released: date, today: date) -> dict:
    """Review counts in the early and first-year windows from one histogram response."""
    out = dict.fromkeys(RESULT_COLS[1:7], 0)
    for _, month, up, down in parse_histogram(appid, body):
        k = months_between(released, month)
        out["total_up"] += up
        out["total_down"] += down
        if k < EARLY_MONTHS:  # reviews dated before the launch month count as launch reviews
            out["early_up"] += up
            out["early_down"] += down
        if k < YEAR_MONTHS:
            out["year_up"] += up
            out["year_down"] += down
    first = launch.first_review(body)
    return {
        "appid": appid,
        **out,
        "months_observed": months_between(released, today),
        "first_review": first.isoformat() if first else "",
        "fetched_on": today.isoformat(),
    }


def backfill(
    dir: Path,
    client: SteamClient,
    today: date,
    log: Callable[[str], None] = print,
    checkpoint: int = 100,
) -> dict[str, int]:
    """Fetch histograms for sampled games that are due (see `due`). Resumable."""
    sample = load_sample(dir)
    done = load_results(dir)
    # Round-robin across quarters, so a partial run covers every quarter evenly.
    queues: dict[str, list[dict]] = {}
    for r in sample:
        if due(date.fromisoformat(r["release"]), done.get(int(r["appid"])), today):
            queues.setdefault(r["quarter"], []).append(r)
    todo = [
        q[i]
        for i in range(max(map(len, queues.values()), default=0))
        for q in queues.values()
        if i < len(q)
    ]
    stats = {"sample": len(sample), "done_before": len(done), "fetched": 0, "errors": 0}
    log(f"{len(done):,} of {len(sample):,} sampled games measured; {len(todo):,} to go")
    stage = PERAPP_STAGES["histogram"]
    rows: list[dict] = []
    try:
        for r in todo:
            appid = int(r["appid"])
            try:
                _, body = client.get_json(stage.url(appid), stage.params)
            except FetchError as e:
                stats["errors"] += 1  # not recorded, so the next run retries it
                log(f"  {appid} failed: {e}")
                continue
            rows.append(windows(body, appid, date.fromisoformat(r["release"]), today))
            stats["fetched"] += 1
            if len(rows) >= checkpoint:
                _write(dir / RESULTS_FILE, RESULT_COLS, rows, append=True)
                rows = []
                if stats["fetched"] % 1000 == 0:
                    log(f"  {stats['fetched']:,} fetched")
    except Stopped as e:
        log(f"stopped: {e}")
    finally:
        _write(dir / RESULTS_FILE, RESULT_COLS, rows, append=True)
    stats["pending"] = len(todo) - stats["fetched"]
    return stats


# --- summary ---------------------------------------------------------------------------------


def summarize(dir: Path, unnoticed_below: int = 10) -> list[dict]:
    """Per quarter: how many sampled games got reviews in each window (windows fully passed)."""
    results = load_results(dir)
    by_q: dict[str, list[tuple[dict, dict]]] = {}
    for s in load_sample(dir):
        r = results.get(int(s["appid"]))
        if r:
            by_q.setdefault(s["quarter"], []).append((s, r))
    out = []
    for q in sorted(by_q):
        pairs = by_q[q]
        early = [int(r["early_up"]) + int(r["early_down"]) for _, r in pairs
                 if int(r["months_observed"]) >= EARLY_MONTHS]  # fmt: skip
        year = [int(r["year_up"]) + int(r["year_down"]) for _, r in pairs
                if int(r["months_observed"]) >= YEAR_MONTHS]  # fmt: skip
        out.append(
            {
                "quarter": q,
                "measured": len(pairs),
                "early_n": len(early),
                "early_zero": _share(early, lambda n: n == 0),
                "early_under": _share(early, lambda n: n < unnoticed_below),
                "year_n": len(year),
                "year_zero": _share(year, lambda n: n == 0),
                "year_under": _share(year, lambda n: n < unnoticed_below),
                "year_median": sorted(year)[len(year) // 2] if year else None,
            }
        )
    return out


def _share(values: list[int], pred) -> float | None:
    return round(100 * sum(1 for v in values if pred(v)) / len(values), 1) if values else None
