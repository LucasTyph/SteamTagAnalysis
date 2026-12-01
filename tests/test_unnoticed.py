import json
from datetime import date

import pytest

from pipeline.export import unnoticed
from pipeline.tracking.store import RELEASED, CatalogEntry, TrackingStore

duckdb = pytest.importorskip("duckdb")

GAMES = [
    # appid, name, release, reviews, pct, dev_key, dev_key_raw
    (1, "Quiet Game", "2026-10-03", 0, None, "name:a", "name:a"),
    (2, "Small Game", "2026-10-09", 4, 75, "name:b", "name:b"),
    (3, "Noticed Game", "2026-10-12", 250, 90, "name:c", "name:c"),
    (4, "Clone One", "2026-10-20", 1, 0, "name:d", "name:d"),
    (5, "Clone Two", "2026-11-02", 2, 50, "name:d", "name:e"),  # grouped with name:d
    (6, "Future Glitch", "2027-06-01", 0, None, "name:f", "name:f"),
]


def analysis_db():
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE games (appid BIGINT, name VARCHAR, first_release TIMESTAMP, "
        "review_count BIGINT, pct_positive BIGINT, price_usd DOUBLE, is_free BOOLEAN, "
        "is_early_access BOOLEAN, developer VARCHAR, publisher VARCHAR, dev_key VARCHAR, "
        "dev_key_raw VARCHAR, is_coming_soon BOOLEAN)"
    )
    con.executemany(
        "INSERT INTO games VALUES "
        "(?, ?, ?::TIMESTAMP, ?, ?, 4.99, false, false, 'Dev', 'Pub', ?, ?, false)",
        GAMES,
    )
    con.execute("CREATE TABLE tags (tagid BIGINT, name VARCHAR)")
    con.executemany("INSERT INTO tags VALUES (?, ?)", [(1, "Puzzle"), (2, "Nudity"), (3, "Casual")])
    con.execute("CREATE TABLE game_tags (appid BIGINT, tagid BIGINT, rank BIGINT)")
    con.executemany("INSERT INTO game_tags VALUES (?, ?, ?)", [(1, 1, 1), (1, 3, 2), (2, 2, 1)])
    con.execute(
        "CREATE TABLE game_signals (appid BIGINT, screenshots INT, trailers INT, languages INT, "
        "desc_words INT, links INT, feature_categories BIGINT[], mature_screenshots INT, "
        "deck TINYINT)"
    )
    con.execute("INSERT INTO game_signals VALUES (1, 5, 0, 1, 80, 0, [22], 0, 0)")
    return con


def month(out, key):
    doc = json.loads((out / f"{key}.json").read_text("utf-8"))
    return doc, {r[0]: dict(zip(doc["cols"], r, strict=True)) for r in doc["rows"]}


def test_export_base_writes_months_with_games_under_the_threshold(tmp_path):
    index = unnoticed.export_base(analysis_db(), tmp_path, "2026-11-30")
    assert [m[0] for m in index["months"]] == ["2026-10", "2026-11"]  # no future month
    doc, rows = month(tmp_path, "2026-10")
    assert doc["released"] == 4 and doc["noticed"] == [3] and set(rows) == {1, 2, 4}
    quiet = rows[1]
    assert quiet["tags"] == ["Puzzle", "Casual"] and quiet["trailers"] == 0
    assert (
        quiet["achievements"] is True and quiet["pct"] is None and quiet["checked"] == "2026-11-30"
    )
    assert rows[2]["adult"] is True  # Nudity tag
    assert rows[4]["group"] == 2  # name:d also holds name:e's account


def make_store(tmp_path):
    store = TrackingStore(tmp_path / "tracking")
    entry = dict(status=RELEASED, tracked_from="2026-11-01")
    store.save_catalog(
        {
            2: CatalogEntry(2, "Small Game", release_date="2026-10-09", **entry),
            4: CatalogEntry(4, "Clone One", release_date="2026-10-20", **entry),
            # Steam's date puts it in November; the monthly data says October (launch date)
            1: CatalogEntry(1, "Quiet Game", release_date="2026-11-15", **entry),
            9: CatalogEntry(
                9, "Brand New", release_date="2026-12-03", tags="1;2", early_access="1", **entry
            ),
            10: CatalogEntry(10, "New Hit", release_date="2026-12-04", **entry),
        }
    )
    store.save_tag_names({1: "Puzzle", 2: "Nudity"})
    store.append_snapshots(date(2026, 11, 20), [(2, 6, 80)])  # older than the monthly data
    store.append_snapshots(
        date(2026, 12, 5), [(4, 12, 90), (1, 3, 100), (9, 0, None), (10, 40, 95)]
    )
    store.append_pages(
        date(2026, 12, 3),
        [
            {"appid": 9, "developer": "Launch Dev", "publisher": "Launch Pub", "price": "2.99",
             "free": "0", "screenshots": "6", "trailers": "0", "languages": "3", "desc_words": "40",
             "links": "1", "feature_categories": "22;62", "deck": "0", "mature_screenshots": "0"}
        ],
    )  # fmt: skip
    return store


def test_overlay_applies_newer_tracker_counts(tmp_path):
    out = tmp_path / "unnoticed"
    unnoticed.export_base(analysis_db(), out, "2026-11-30")
    stats = unnoticed.overlay(make_store(tmp_path), out)

    oct_doc, oct_rows = month(out, "2026-10")
    assert oct_rows[2]["reviews"] == 4  # the tracker's Nov 20 count is older: kept
    assert 4 not in oct_rows and 4 in oct_doc["noticed"]  # reached 12 reviews
    assert (
        oct_rows[1]["reviews"] == 3 and oct_rows[1]["checked"] == "2026-12-05"
    )  # stays in October
    nov_doc, _ = month(out, "2026-11")
    assert nov_doc["released"] == 1  # Quiet Game was not added again

    dec_doc, dec_rows = month(out, "2026-12")
    assert dec_doc["released"] == 2 and dec_doc["noticed"] == [10]
    assert dec_rows[9]["tags"] == ["Puzzle", "Nudity"]
    assert dec_rows[9]["adult"] is True and dec_rows[9]["ea"] is True
    # its launch-day page fills in what the monthly data would have had
    assert dec_rows[9]["developer"] == "Launch Dev" and dec_rows[9]["price"] == 2.99
    assert dec_rows[9]["screenshots"] == 6 and dec_rows[9]["achievements"] is True
    assert stats["added"] == 2 and stats["now_noticed"] == 2
    index = json.loads((out / "index.json").read_text("utf-8"))
    assert index["last_checked"] == "2026-12-05" and index["months"][-1] == ["2026-12", 2, 1]


def test_export_genres_counts_tags_per_year_two_ways(tmp_path):
    con = analysis_db()
    con.execute("ALTER TABLE game_tags ADD COLUMN relevant BOOLEAN DEFAULT true")
    con.execute(
        "INSERT INTO game_tags VALUES "
        "(3, 1, 1, true), (4, 3, 1, true), (5, 3, 1, true), (5, 1, 2, true)"
    )
    doc = unnoticed.export_genres(con, tmp_path, "2026-11-30", min_games=1)
    assert doc["years"] == [2026]  # nothing from 2027
    assert doc["overall"] == [[5, 4]]  # games 1-5; only Noticed Game has 10+ reviews
    # Puzzle: games 1 (top tag), 3 (top tag, noticed) and 5 (second tag, after Casual)
    assert doc["any"]["Puzzle"] == [[3, 2]] and doc["main"]["Puzzle"] == [[2, 1]]
    # Casual: game 1 (second tag), 4 and 5 (top tag)
    assert doc["any"]["Casual"] == [[3, 3]] and doc["main"]["Casual"] == [[2, 2]]
    assert json.loads((tmp_path / "genres.json").read_text("utf-8")) == doc
