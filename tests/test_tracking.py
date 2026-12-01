import json
from datetime import UTC, date, datetime, timedelta
from urllib.parse import parse_qs

import httpx
from conftest import make_client

from pipeline.fetch.control import RunControl
from pipeline.tracking.daily import (
    apply_item,
    classify,
    histogram_due,
    recheck_due,
    run_daily,
)
from pipeline.tracking.store import COMING_SOON, RELEASED, CatalogEntry, TrackingStore

TODAY = date(2026, 11, 20)


def ts(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, 12, tzinfo=UTC).timestamp())


def item(appid, coming_soon=False, released=None, planned=None, **extra):
    release = {}
    if coming_soon:
        release["is_coming_soon"] = True
        if planned:
            release["steam_release_date"] = ts(planned)
    elif released:
        release["steam_release_date"] = ts(released)
    return {
        "appid": appid,
        "id": appid,
        "success": 1,
        "visible": True,
        "type": 0,
        "name": f"Game {appid}",
        "release": release,
        "reviews": {"summary_filtered": {"review_count": 40, "percent_positive": 85}},
        **extra,
    }


# --- pure rules ------------------------------------------------------------------


def test_classify():
    assert classify(item(1, coming_soon=True, planned=TODAY))[:2] == (COMING_SOON, "Game 1")
    assert classify(item(1, released=TODAY)) == (RELEASED, "Game 1", TODAY)
    assert classify({**item(1), "type": 4}) is None
    assert classify({**item(1), "visible": False}) is None


def test_recheck_daily_near_planned_date_weekly_otherwise():
    near = CatalogEntry(
        1, "a", COMING_SOON, planned_release="2026-11-23", last_checked="2026-11-19"
    )
    far = CatalogEntry(2, "b", COMING_SOON, planned_release="2027-06-01", last_checked="2026-11-19")
    tba = CatalogEntry(3, "c", COMING_SOON, last_checked="2026-11-13")
    assert recheck_due(near, TODAY)
    assert not recheck_due(far, TODAY)
    assert recheck_due(tba, TODAY)  # 7 days since last check
    late = CatalogEntry(
        4, "d", COMING_SOON, planned_release="2026-11-10", last_checked="2026-11-19"
    )
    assert recheck_due(late, TODAY)  # planned date passed recently: still daily


def test_histogram_every_21_days_plus_final_fetch():
    e = CatalogEntry(1, "a", RELEASED, release_date="2026-01-01", tracked_from="2026-01-01")
    assert histogram_due(e, TODAY)  # never fetched
    e.last_histogram = (TODAY - timedelta(days=20)).isoformat()
    assert not histogram_due(e, TODAY)
    e.last_histogram = (TODAY - timedelta(days=21)).isoformat()
    assert histogram_due(e, TODAY)
    e.last_histogram = "2026-12-25"  # year ends 2027-01-01
    assert histogram_due(e, date(2027, 1, 3))  # one final fetch after the year
    e.last_histogram = "2027-01-03"
    assert not histogram_due(e, date(2027, 1, 4))


def test_apply_item_tracks_new_releases_only():
    cat = {}
    assert apply_item(cat, 1, item(1, coming_soon=True, planned=TODAY), TODAY) is None
    assert cat[1].status == COMING_SOON and cat[1].planned_release == TODAY.isoformat()
    assert apply_item(cat, 1, item(1, released=TODAY), TODAY) == "tracked"
    assert cat[1].status == RELEASED and cat[1].tracked_from == TODAY.isoformat()
    # an old game showing up in the modified list is not a new release
    assert apply_item(cat, 2, item(2, released=TODAY - timedelta(days=400)), TODAY) is None
    assert 2 not in cat
    # hidden page keeps its entry
    assert apply_item(cat, 1, {"missing": True}, TODAY) is None and 1 in cat


# --- full run --------------------------------------------------------------------


def fake_steam(released_ids: set[int], calls: dict):
    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        calls.setdefault("urls", []).append(url)
        if "GetTagList" in url:
            calls.setdefault("taglist", 0)
            calls["taglist"] += 1
            tags = [{"tagid": 1, "name": "Indie"}, {"tagid": 2, "name": "Horror"}]
            return httpx.Response(200, json={"response": {"tags": tags}})
        if "GetAppList" in url:
            calls.setdefault("since", []).append(req.url.params["if_modified_since"])
            return httpx.Response(200, json={"response": {"apps": [{"appid": 30}]}})
        if "GetItems" in url:
            payload = json.loads(parse_qs(req.url.query.decode())["input_json"][0])
            ids = [i["appid"] for i in payload["ids"]]
            calls.setdefault("items", []).append(ids)
            items = [
                item(a, released=TODAY - timedelta(days=1))
                if a in released_ids
                else item(a, coming_soon=True, planned=TODAY + timedelta(days=200))
                for a in ids
            ]
            return httpx.Response(200, json={"response": {"store_items": items}})
        if "appreviewhistogram" in url:
            recent = [
                {
                    "date": ts(TODAY - timedelta(days=k)),
                    "recommendations_up": 3,
                    "recommendations_down": 1,
                }
                for k in range(3)
            ]
            return httpx.Response(200, json={"success": 1, "results": {"recent": recent}})
        raise AssertionError(url)

    return handler


def seed_store(tmp_path):
    store = TrackingStore(tmp_path / "tracking")
    store.save_catalog(
        {
            10: CatalogEntry(
                10,
                "Game 10",
                COMING_SOON,
                planned_release=TODAY.isoformat(),
                last_checked="2026-11-19",
            ),
            20: CatalogEntry(
                20, "Game 20", COMING_SOON, planned_release="2027-05-01", last_checked="2026-11-19"
            ),
        }
    )
    store.save_state({"applist_since": 1700000000})
    return store


def test_daily_run_discovers_tracks_snapshots_and_counts(tmp_path):
    store = seed_store(tmp_path)
    calls: dict = {}
    with make_client(fake_steam({10, 30}, calls)) as client:
        stats = run_daily(store, client, TODAY, "key", log=lambda m: None)

    cat = store.load_catalog()
    assert cat[10].tracked_from == TODAY.isoformat()  # released from coming soon
    assert cat[30].tracked_from == TODAY.isoformat()  # brand-new page, already released
    assert cat[20].status == COMING_SOON  # not due: far-off date, checked yesterday
    assert calls["since"] == ["1700000000"]
    assert calls["items"] == [[10, 30]]  # 20 not re-checked; tracked games reused
    assert stats["newly_tracked"] == 2 and stats["snapshots"] == 2 and stats["histograms"] == 2
    assert store.load_state()["applist_since"] > 1700000000

    snap = (tmp_path / "tracking/snapshots/2026-W47.csv").read_text().splitlines()
    assert snap[0] == "date,appid,review_count,pct_positive" and len(snap) == 3
    daily = (tmp_path / "tracking/daily_reviews/2026-W47.csv").read_text().splitlines()
    assert len(daily) == 1 + 2 * 3  # header + 2 games x 3 days

    # Same day again: idempotent, no duplicate rows, histograms not due.
    with make_client(fake_steam({10, 30}, {})) as client:
        again = run_daily(store, client, TODAY, "key", log=lambda m: None)
    assert again["histograms"] == 0
    assert len((tmp_path / "tracking/snapshots/2026-W47.csv").read_text().splitlines()) == 3
    assert len((tmp_path / "tracking/runs.csv").read_text().splitlines()) == 2  # one per day


def test_daily_run_cut_short_resumes_next_day(tmp_path):
    store = seed_store(tmp_path)
    # tag list + applist + 1 GetItems + 1 histogram, then out of requests
    with make_client(fake_steam({10, 30}, {}), RunControl(max_requests=4)) as client:
        stats = run_daily(store, client, TODAY, "key", log=lambda m: None)
    assert stats["stop_reason"] and stats["histograms"] == 1
    assert stats["histograms_pending"] == 1
    tomorrow = TODAY + timedelta(days=1)
    with make_client(fake_steam({10, 30}, {})) as client:
        stats = run_daily(store, client, tomorrow, "key", log=lambda m: None)
    assert stats["histograms"] == 1  # only the one left over
    assert all(e.last_histogram for e in store.load_catalog().values() if e.tracked_from)


def test_runs_without_api_key(tmp_path):
    store = seed_store(tmp_path)
    calls: dict = {}
    with make_client(fake_steam({10}, calls)) as client:
        stats = run_daily(store, client, TODAY, None, log=lambda m: None)
    assert not any("GetAppList" in u for u in calls["urls"])
    assert stats["newly_tracked"] == 1
    assert store.load_state()["applist_since"] == 1700000000  # cursor untouched


def test_released_without_date_only_tracked_if_seen_coming_soon():
    cat = {}
    no_date = item(5)  # released, but Steam gave no release date
    assert apply_item(cat, 5, no_date, TODAY) is None and 5 not in cat
    apply_item(cat, 6, item(6, coming_soon=True), TODAY - timedelta(days=1))
    assert apply_item(cat, 6, item(6), TODAY) == "tracked"
    assert cat[6].release_date == TODAY.isoformat()


def test_released_with_future_date_is_treated_as_coming_soon():
    cat = {}
    assert apply_item(cat, 7, item(7, released=TODAY + timedelta(days=200)), TODAY) is None
    assert cat[7].status == COMING_SOON


def test_skip_if_done_only_skips_completed_days(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from pipeline.cli import app

    store = seed_store(tmp_path)
    store.save_state({"applist_since": 1700000000, "last_run": TODAY.isoformat()})
    ran = []
    monkeypatch.setattr(
        "pipeline.tracking.cli.run_daily",
        lambda *a, **k: ran.append(a[2]) or {"duration_s": 0, "requests": 0, "stop_reason": ""},
    )
    args = ["track", "daily", "--dir", str(tmp_path / "tracking"), "--skip-if-done"]
    runner = CliRunner()
    result = runner.invoke(app, [*args, "--today", TODAY.isoformat()])
    assert result.exit_code == 0 and "already completed" in result.output and ran == []
    # A day whose run hasn't completed (e.g. cut short or not started) still runs.
    result = runner.invoke(app, [*args, "--today", "2026-11-21"])
    assert result.exit_code == 0 and ran == [date(2026, 11, 21)]


def test_week_files_and_migration_from_monthly(tmp_path):
    from pipeline.tracking.store import _write_csv, week_key

    assert week_key(date(2026, 11, 20)) == "2026-W47"
    assert week_key(date(2027, 1, 1)) == "2026-W53"  # ISO year can differ from calendar year
    root = tmp_path / "t"
    _write_csv(
        root / "snapshots/2026-11.csv",
        ["date", "appid", "review_count", "pct_positive"],
        [
            {"date": "2026-11-15", "appid": 1, "review_count": 5, "pct_positive": 80},  # W46
            {"date": "2026-11-16", "appid": 1, "review_count": 6, "pct_positive": 83},  # W47
        ],
    )
    _write_csv(
        root / "daily_reviews/2026-10.csv",
        ["appid", "day", "up", "down"],
        [
            {"appid": 1, "day": "2026-10-31", "up": 2, "down": 0},  # W44
        ],
    )
    store = TrackingStore(root)  # migrates on open
    assert sorted(f.name for f in (root / "snapshots").iterdir()) == [
        "2026-W46.csv",
        "2026-W47.csv",
    ]
    assert [f.name for f in (root / "daily_reviews").iterdir()] == ["2026-W44.csv"]
    store.upsert_daily([(1, date(2026, 10, 31), 3, 1)])  # later fetch overwrites
    rows = (root / "daily_reviews/2026-W44.csv").read_text().splitlines()
    assert rows == ["appid,day,up,down", "1,2026-10-31,3,1"]
    TrackingStore(root)  # idempotent: nothing left to migrate
    assert len(list((root / "snapshots").iterdir())) == 2


def test_check_command_reports_incomplete_days(tmp_path):
    from typer.testing import CliRunner

    from pipeline.cli import app

    store = seed_store(tmp_path)
    store.save_state({"applist_since": 1, "last_run": "2026-11-19"})
    args = ["track", "check", "--dir", str(tmp_path / "tracking")]
    runner = CliRunner()
    assert runner.invoke(app, [*args, "--today", "2026-11-19"]).exit_code == 0
    result = runner.invoke(app, [*args, "--today", "2026-11-20"])
    assert result.exit_code == 1 and "2026-11-19" in result.output


def test_tags_early_access_and_tag_names_are_stored(tmp_path):
    store = seed_store(tmp_path)
    calls: dict = {}
    with make_client(fake_steam({10, 30}, calls)) as client:
        run_daily(store, client, TODAY, "key", log=lambda m: None)
    assert calls["taglist"] == 1
    assert store.load_tag_names() == {1: "Indie", 2: "Horror"}
    assert store.load_state()["tags_refreshed"] == TODAY.isoformat()
    # tag list is weekly: not fetched again the next day
    with make_client(fake_steam({10, 30}, calls)) as client:
        run_daily(store, client, TODAY + timedelta(days=1), "key", log=lambda m: None)
    assert calls["taglist"] == 1


def test_update_meta_orders_tags_by_votes():
    from pipeline.tracking.daily import update_meta

    e = CatalogEntry(1, "a", RELEASED)
    it = item(1, released=TODAY, tags=[{"tagid": 5, "weight": 10}, {"tagid": 9, "weight": 50}])
    it["release"]["is_early_access"] = True
    update_meta(e, it)
    assert e.tags == "9;5" and e.early_access == "1"


def test_export_builds_curves_and_flags_prior_reviews(tmp_path):
    import json

    from pipeline.tracking import export

    store = TrackingStore(tmp_path / "t")
    release = date(2026, 11, 1)
    catalog = {}
    for a in range(1, 31):  # 30 clean games, 10 reviews/day, positive share depends on appid
        catalog[a] = CatalogEntry(
            a,
            f"G{a}",
            RELEASED,
            release_date=release.isoformat(),
            tracked_from="2026-11-01",
            last_histogram="2026-11-20",
            tags="2;1",
            early_access="1" if a % 2 else "0",
        )
    catalog[99] = CatalogEntry(
        99,
        "Old EA",
        RELEASED,
        release_date=release.isoformat(),
        tracked_from="2026-11-01",
        last_histogram="2026-11-20",
    )
    store.save_catalog(catalog)
    store.save_tag_names({1: "Indie", 2: "Horror"})
    rows = [
        (a, release + timedelta(days=d), 7 + a % 3, 3 - a % 3)
        for a in range(1, 31)
        for d in range(20)
    ]
    rows.append((99, release - timedelta(days=10), 50, 5))  # reviews before "release"
    store.upsert_daily(rows)
    store.append_snapshots(date(2026, 11, 20), [(a, 200, 80) for a in [*range(1, 31), 99]])

    meta = export.run(store, tmp_path / "out")
    agg = json.loads((tmp_path / "out/aggregates.json").read_text())
    assert meta["tracked"] == 31 and meta["clean"] == 30  # 99 has prior reviews
    # day 0 has 10 reviews per game (< 20), so the curve starts on day 1 (20 reviews)
    assert agg["curve_all"][0][0] == 1
    day, n, p25, med, p75 = agg["curve_all"][1]
    assert day == 2 and n == 30 and p25 <= med <= p75
    settle_3_14 = agg["settle"][0]
    assert settle_3_14["n"] == 30 and settle_3_14["median"] == 0.0  # constant daily mix
    # 15 early-access and 15 full launches: both above the 10-game curve minimum
    assert len(agg["curve_early_access"]) > 0 and len(agg["curve_full_launch"]) > 0
    games = json.loads((tmp_path / "out/games.json").read_text())
    assert {g["tag"] for g in games} == {"Horror", None}
    hist = json.loads((tmp_path / "out/g/1.json").read_text())
    assert hist["days"][0] == [0, 8, 2] and len(hist["days"]) == 20


def test_settle_needs_25_games(tmp_path):
    from pipeline.tracking import export

    store = TrackingStore(tmp_path / "t")
    release = date(2026, 11, 1)
    store.save_catalog(
        {
            a: CatalogEntry(
                a,
                f"G{a}",
                RELEASED,
                release_date=release.isoformat(),
                tracked_from="2026-11-01",
                last_histogram="2026-11-20",
            )
            for a in range(1, 11)
        }
    )
    store.upsert_daily(
        [(a, release + timedelta(days=d), 8, 2) for a in range(1, 11) for d in range(20)]
    )
    export.run(store, tmp_path / "out")
    import json

    s = json.loads((tmp_path / "out/aggregates.json").read_text())["settle"][0]
    assert s["n"] == 10 and "median" not in s


def test_daily_run_captures_each_launch_page_once(tmp_path):
    store = seed_store(tmp_path)
    page = {
        "basic_info": {"developers": [{"name": "Dev"}], "publishers": [{"name": "Pub"}]},
        "screenshots": {"all_ages_screenshots": [{"filename": f"ss_{'a' * 40}.jpg"}] * 3},
        "trailers": {"highlights": [{}]},
        "supported_languages": [{"elanguage": 0, "supported": True}],
        "categories": {"feature_categoryids": [22]},
        "best_purchase_option": {"original_price_in_cents": 499},
    }

    def handler(req: httpx.Request) -> httpx.Response:
        resp = fake_steam({10, 30}, {})(req)
        if "GetItems" in str(req.url):
            body = json.loads(resp.content)
            for it in body["response"]["store_items"]:
                it.update(page)
            return httpx.Response(200, json=body)
        return resp

    with make_client(handler) as client:
        stats = run_daily(store, client, TODAY, "key", log=lambda m: None)
    pages = store.load_pages()
    assert stats["pages"] == 2 and set(pages) == {10, 30}
    p = pages[10]
    assert (p["developer"], p["publisher"], p["price"]) == ("Dev", "Pub", "4.99")
    assert (p["screenshots"], p["trailers"], p["languages"]) == ("3", "1", "1")
    assert p["feature_categories"] == "22" and p["shot_ids"] == ";".join(["a" * 12] * 3)
    assert p["captured_on"] == TODAY.isoformat() and p["days_after_release"] == "1"

    with make_client(handler) as client:
        later = run_daily(store, client, TODAY + timedelta(days=1), "key", log=lambda m: None)
    assert later["pages"] == 0 and len(store.load_pages()) == 2  # kept from launch


def test_cohorts_count_reviews_at_day_7_and_30_by_release_week(tmp_path):
    from pipeline.tracking.export import cohorts

    store = TrackingStore(tmp_path / "tracking")
    monday = date(2026, 10, 26)
    tracked = dict(status=RELEASED, tracked_from="2026-11-18")
    catalog = {
        1: CatalogEntry(1, "A", release_date=monday.isoformat(), **tracked),
        2: CatalogEntry(2, "B", release_date=(monday + timedelta(days=3)).isoformat(), **tracked),
        3: CatalogEntry(3, "C", release_date=(monday + timedelta(days=7)).isoformat(), **tracked),
    }
    store.save_catalog(catalog)
    snaps = {  # day → [(appid, reviews, pct)]
        monday + timedelta(days=30): [(1, 0, None)],
        monday + timedelta(days=33): [(2, 25, 90)],
        monday + timedelta(days=14): [(3, 4, 100)],  # day 7 for game 3
    }
    for day, rows in snaps.items():
        store.append_snapshots(day, rows)
    weeks = {r[0]: r[1:] for r in cohorts(store, catalog)}
    # [games, d7 measured, d7 zero, d7 under 10, d30 measured, d30 zero, d30 under 10]
    assert weeks["2026-10-26"] == [2, 0, 0, 0, 2, 1, 1]
    assert weeks["2026-11-02"] == [1, 1, 0, 1, 0, 0, 0]
