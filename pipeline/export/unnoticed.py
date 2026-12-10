"""Unnoticed releases: per month, every released game with fewer than 10 reviews.

Two steps, because the two sources update at different times:

1. `export_base` (part of `stp export`, monthly): from the main dataset, one file per
   release month, `unnoticed/<YYYY-MM>.json`, with full details (developer, tags,
   store-page signals) for each game under the threshold, the app IDs of the month's
   other games, and the month's release count. Review counts are as of the fetch.
2. `overlay` (`stp track unnoticed`, at every deploy): the release tracker's latest
   daily snapshot replaces those counts for games released in the last year. Games
   that reached the threshold move out; new releases the monthly data hasn't seen yet
   are added with what the tracker knows (name, date, tags, early access).

`unnoticed/index.json` lists the months with their release and unnoticed counts.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

THRESHOLD = 10
COLS = [
    "appid", "name", "release", "reviews", "pct", "price", "free", "ea", "tags",
    "developer", "publisher", "group", "screenshots", "trailers", "languages",
    "desc_words", "links", "achievements", "adult", "deck", "checked",
]  # fmt: skip
ADULT_TAGS = ("Sexual Content", "Nudity", "Hentai", "NSFW")
ACHIEVEMENTS = 22  # Steam feature category


def _write(out: Path, month: dict) -> None:
    rows = sorted(month["rows"].values(), key=lambda r: (r["release"], r["name"].lower()))
    doc = {
        "month": month["month"],
        "released": month["released"],
        "noticed": sorted(month["noticed"]),
        "cols": COLS,
        "rows": [[r.get(c) for c in COLS] for r in rows],
    }
    (out / f"{month['month']}.json").write_text(
        json.dumps(doc, ensure_ascii=False, separators=(",", ":")), "utf-8"
    )


def _read(path: Path) -> dict:
    doc = json.loads(path.read_text("utf-8"))
    rows = {r[0]: dict(zip(doc["cols"], r, strict=True)) for r in doc["rows"]}
    return {
        "month": doc["month"],
        "released": doc["released"],
        "noticed": set(doc["noticed"]),
        "rows": rows,
    }


def _write_index(out: Path) -> dict:
    months = []
    checked = ""
    for path in sorted(out.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9].json")):
        m = _read(path)
        months.append([m["month"], m["released"], len(m["rows"])])
        checked = max([checked, *(r["checked"] or "" for r in m["rows"].values())])
    index = {"threshold": THRESHOLD, "last_checked": checked or None, "months": months}
    (out / "index.json").write_text(json.dumps(index, separators=(",", ":")), "utf-8")
    return index


def export_base(con, out: Path, as_of: str | None) -> dict:
    """Write one file per release month from the analysis database."""
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9].json"):
        old.unlink()
    from pipeline.config import ANALYSIS

    rows = con.execute(
        """
        WITH groups AS (
            SELECT dev_key, COUNT(DISTINCT COALESCE(dev_key_raw, dev_key)) AS n
            FROM games WHERE NOT is_coming_soon GROUP BY dev_key
        ),
        top_tags AS (
            SELECT gt.appid, list(t.name ORDER BY gt.rank) AS names
            FROM game_tags gt JOIN tags t USING (tagid)
            WHERE NOT list_contains(?, t.name) GROUP BY gt.appid
        )
        SELECT g.appid, g.name, g.first_release::DATE AS release, g.review_count,
               g.pct_positive, g.price_usd, g.is_free, g.is_early_access,
               COALESCE(tt.names, []) AS tags, g.developer, g.publisher, gr.n AS grp,
               s.screenshots, s.trailers, s.languages, s.desc_words, s.links,
               list_contains(s.feature_categories, ?) AS achievements,
               s.mature_screenshots, s.deck
        FROM games g
        LEFT JOIN groups gr USING (dev_key)
        LEFT JOIN top_tags tt USING (appid)
        LEFT JOIN game_signals s USING (appid)
        WHERE NOT g.is_coming_soon AND g.first_release IS NOT NULL
          AND g.first_release::DATE <= COALESCE(TRY_CAST(? AS DATE), current_date)
        """,
        [list(ANALYSIS.excluded_tags), ACHIEVEMENTS, as_of or None],
    ).fetchall()

    months: dict[str, dict] = defaultdict(lambda: {"released": 0, "noticed": set(), "rows": {}})
    for r in rows:
        (appid, name, release, reviews, pct, price, free, ea, tags, dev, pub, grp,
         shots, trailers, langs, words, links, ach, mature, deck) = r  # fmt: skip
        key = release.isoformat()[:7]
        m = months[key]
        m["month"] = key
        m["released"] += 1
        if reviews >= THRESHOLD:
            m["noticed"].add(appid)
            continue
        m["rows"][appid] = {
            "appid": appid,
            "name": name,
            "release": release.isoformat(),
            "reviews": reviews,
            "pct": pct if reviews else None,
            "price": None if price is None else round(price, 2),
            "free": bool(free),
            "ea": bool(ea),
            "tags": list(tags[:3]),
            "developer": dev,
            "publisher": pub,
            "group": grp or 1,
            "screenshots": shots,
            "trailers": trailers,
            "languages": langs,
            "desc_words": words,
            "links": links,
            "achievements": bool(ach),
            "adult": bool(mature) or any(t in ADULT_TAGS for t in tags),
            "deck": deck,
            "checked": as_of,
        }
    for m in months.values():
        _write(out, m)
    return _write_index(out)


def latest_snapshots(store) -> dict[int, tuple[str, int, int | None]]:
    """appid → (date, review count, % positive) from the tracker's latest snapshot."""
    from pipeline.tracking.store import _read_csv

    out: dict[int, tuple[str, int, int | None]] = {}
    for path in sorted((store.root / "snapshots").glob("*.csv")):
        for r in _read_csv(path):  # files and rows are in date order: last one wins
            pct = int(r["pct_positive"]) if r["pct_positive"] else None
            out[int(r["appid"])] = (r["date"], int(r["review_count"]), pct)
    return out


def overlay(store, out: Path) -> dict:
    """Apply the tracker's latest counts to the monthly files (see module docstring)."""
    catalog = store.load_catalog()
    names = store.load_tag_names()
    snaps = latest_snapshots(store)
    pages = store.load_pages()
    from pipeline.config import ANALYSIS

    excluded = set(ANALYSIS.excluded_tags)
    cache: dict[str, dict] = {}
    changed: set[str] = set()
    stats = {"updated": 0, "now_noticed": 0, "added": 0}

    def month(key: str) -> dict:
        if key not in cache:
            path = out / f"{key}.json"
            cache[key] = (
                _read(path)
                if path.exists()
                else {"month": key, "released": 0, "noticed": set(), "rows": {}}
            )
        return cache[key]

    # Where the monthly data already has a game, keep its month: it uses the corrected
    # launch date, which can differ from the tracker's Steam date.
    home: dict[int, str] = {}
    for path in out.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9].json"):
        m = month(path.stem)
        home.update(dict.fromkeys(m["rows"], m["month"]))
        home.update(dict.fromkeys(m["noticed"], m["month"]))

    for appid, entry in catalog.items():
        if appid not in snaps or not entry.tracked_from or not entry.release_date:
            continue
        day, reviews, pct = snaps[appid]
        m = month(home.get(appid, entry.release_date[:7]))
        if appid in m["noticed"]:
            continue
        row = m["rows"].get(appid)
        if row is None:  # released after the monthly data was fetched
            m["released"] += 1
            stats["added"] += 1
            tag_names = [names.get(int(t)) for t in (entry.tags or "").split(";") if t]
            tags = [t for t in tag_names if t and t not in excluded]
            row = {c: None for c in COLS} | {
                "appid": appid,
                "name": entry.name,
                "release": entry.release_date,
                "ea": entry.early_access == "1",
                "tags": tags[:3],
                "adult": any(t in ADULT_TAGS for t in tags),
                "group": 1,
                "checked": "",
            }
        elif row["checked"] and row["checked"] >= day:
            continue
        else:
            stats["updated"] += 1
        changed.add(m["month"])
        if reviews >= THRESHOLD:
            m["rows"].pop(appid, None)
            m["noticed"].add(appid)
            stats["now_noticed"] += 1
            continue
        row.update(reviews=reviews, pct=pct if reviews else None, checked=day)
        if row.get("developer") is None and appid in pages:
            row.update(_from_page(pages[appid]))
            row["adult"] = row["adult"] or pages[appid].get("mature_screenshots") not in ("", "0")
        m["rows"][appid] = row

    out.mkdir(parents=True, exist_ok=True)
    for key in changed:
        _write(out, cache[key])
    index = _write_index(out)
    return {**stats, "months": len(index["months"]), "last_checked": index["last_checked"]}


FIRST_GENRE_YEAR = 2014


def export_genres(con, out: Path, as_of: str | None, min_games: int = 10) -> dict:
    """`unnoticed/genres.json`: per release year, games and games under the threshold for
    each tag, counted two ways: any of a game's top-10 tags ("any") and only its most-voted
    tag ("main"). Comparing tags within a year is fair (same-age games); comparing years
    is not (older games have had longer), which history.py measures separately.
    """
    from pipeline.config import ANALYSIS

    params = [list(ANALYSIS.excluded_tags), as_of or None, FIRST_GENRE_YEAR, THRESHOLD]
    base = """
        WITH g AS (
            SELECT appid, year(first_release) AS year, review_count FROM games
            WHERE NOT is_coming_soon AND first_release IS NOT NULL
              AND first_release::DATE <= COALESCE(TRY_CAST($2 AS DATE), current_date)
              AND year(first_release) >= $3
        ),
        t AS (
            SELECT gt.appid, tg.name, gt.rank,
                   ROW_NUMBER() OVER (PARTITION BY gt.appid ORDER BY gt.rank) AS pos
            FROM game_tags gt JOIN tags tg USING (tagid)
            WHERE gt.relevant AND NOT list_contains($1, tg.name)
        )
    """
    years = [
        y
        for (y,) in con.execute(
            base + "SELECT DISTINCT year FROM g ORDER BY 1", params[:3]
        ).fetchall()
    ]
    overall = {
        y: [n, u]
        for y, n, u in con.execute(
            base
            + "SELECT year, COUNT(*), COUNT(*) FILTER (WHERE review_count < $4) FROM g GROUP BY 1",
            params,
        ).fetchall()
    }

    def per_tag(where: str) -> dict[str, list]:
        table: dict[str, dict[int, list[int]]] = defaultdict(dict)
        for name, y, n, u in con.execute(
            base
            + f"""SELECT t.name, g.year, COUNT(*), COUNT(*) FILTER (WHERE g.review_count < $4)
                  FROM g JOIN t USING (appid) WHERE {where} GROUP BY 1, 2""",
            params,
        ).fetchall():
            table[name][y] = [n, u]
        return {
            name: [by_year.get(y) for y in years]
            for name, by_year in sorted(table.items())
            if max(v[0] for v in by_year.values()) >= min_games  # too rare to ever show
        }

    doc = {
        "threshold": THRESHOLD,
        "as_of": as_of,
        "years": years,
        "overall": [overall.get(y) for y in years],
        "any": per_tag("TRUE"),
        "main": per_tag("t.pos = 1"),
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "genres.json").write_text(json.dumps(doc, separators=(",", ":")), "utf-8")
    return doc


def _from_page(page: dict) -> dict:
    """Unnoticed-row fields from the tracker's launch-day page (store.PAGE_FIELDS)."""

    def num(k: str) -> int | None:
        return int(page[k]) if page.get(k) not in (None, "") else None

    price = page.get("price")
    features = [int(x) for x in (page.get("feature_categories") or "").split(";") if x]
    return {
        "developer": page.get("developer") or None,
        "publisher": page.get("publisher") or None,
        "price": float(price) if price not in (None, "") else None,
        "free": page.get("free") == "1",
        "screenshots": num("screenshots"),
        "trailers": num("trailers"),
        "languages": num("languages"),
        "desc_words": num("desc_words"),
        "links": num("links"),
        "achievements": ACHIEVEMENTS in features,
        "deck": num("deck"),
    }
