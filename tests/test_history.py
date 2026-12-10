import json
from datetime import UTC, date, datetime

import httpx
from conftest import make_client

from pipeline.fetch.control import RunControl
from pipeline.tracking import history

TODAY = date(2026, 12, 1)


def ts(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp())


def histogram(months: list[tuple[date, int, int]]) -> dict:
    rollups = [
        {"date": ts(m), "recommendations_up": u, "recommendations_down": d} for m, u, d in months
    ]
    start = ts(months[0][0]) if months else 0
    return {"results": {"start_date": start, "rollup_type": "month", "rollups": rollups}}


def test_draw_sample_is_stratified_seeded_and_capped():
    releases = [(i, date(2014, 1 + i % 3, 1)) for i in range(50)] + [
        (100 + i, date(2014, 5, 1)) for i in range(5)
    ]
    releases.append((999, date(2013, 12, 1)))  # before the first quarter
    a = history.draw_sample(releases, 10, "2014Q1", seed=1)
    assert a == history.draw_sample(releases, 10, "2014Q1", seed=1)
    by_q = {q: [r for r in a if r["quarter"] == q] for q in ("2014Q1", "2014Q2")}
    assert len(by_q["2014Q1"]) == 10 and len(by_q["2014Q2"]) == 5  # capped / all
    assert all(r["appid"] != 999 for r in a)


def test_windows_count_launch_month_plus_one_and_first_twelve_months():
    released = date(2024, 3, 20)
    body = histogram(
        [
            (date(2024, 3, 1), 4, 1),  # launch month
            (date(2024, 4, 1), 2, 0),  # still early
            (date(2024, 9, 1), 3, 3),  # within the first year
            (date(2025, 3, 1), 7, 0),  # month 12: outside the first year
        ]
    )
    w = history.windows(body, 1, released, TODAY)
    assert (w["early_up"], w["early_down"]) == (6, 1)
    assert (w["year_up"], w["year_down"]) == (9, 4)
    assert (w["total_up"], w["total_down"]) == (16, 4)
    assert w["months_observed"] == 33 and w["first_review"] == "2024-03-01"
    empty = history.windows({"results": {"rollups": []}}, 2, released, TODAY)
    assert empty["year_up"] == 0 and empty["first_review"] == ""


def test_backfill_resumes_and_summary_skips_unfinished_windows(tmp_path):
    history.save_sample(
        tmp_path,
        [
            {"appid": 1, "quarter": "2024Q1", "release": "2024-03-20"},
            {"appid": 2, "quarter": "2024Q1", "release": "2024-02-01"},
            {"appid": 3, "quarter": "2026Q4", "release": "2026-11-10"},  # too young for both
        ],
    )
    bodies = {
        1: histogram([(date(2024, 3, 1), 30, 2)]),
        2: {"results": {"rollups": []}},
        3: histogram([(date(2026, 11, 1), 1, 0)]),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=bodies[int(request.url.path.rsplit("/", 1)[1])])

    with make_client(handler, RunControl(max_requests=1)) as client:
        stats = history.backfill(tmp_path, client, TODAY, log=lambda m: None, checkpoint=1)
    assert stats["fetched"] == 1 and stats["pending"] == 1  # game 3 is too young to measure
    with make_client(handler) as client:
        stats = history.backfill(tmp_path, client, TODAY, log=lambda m: None)
    assert stats["fetched"] == 1 and len(history.load_results(tmp_path)) == 2

    rows = {q["quarter"]: q for q in history.summarize(tmp_path)}
    assert rows["2024Q1"]["year_n"] == 2 and rows["2024Q1"]["year_zero"] == 50.0
    assert rows["2024Q1"]["year_under"] == 50.0 and rows["2024Q1"]["year_median"] == 32
    assert "2026Q4" not in rows


def test_backfill_interleaves_quarters(tmp_path):
    history.save_sample(
        tmp_path,
        [
            {"appid": a, "quarter": q, "release": "2020-01-01"}
            for q, ids in (("2020Q1", (1, 2, 3)), ("2021Q1", (4, 5)))
            for a in ids
        ],
    )
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(int(request.url.path.rsplit("/", 1)[1]))
        return httpx.Response(200, json={"results": {"rollups": []}})

    with make_client(handler) as client:
        history.backfill(tmp_path, client, TODAY, log=lambda m: None)
    assert seen == [1, 4, 2, 5, 3]


def test_extend_sample_adds_finished_months_once(tmp_path):
    months = tmp_path / "unnoticed"
    months.mkdir()

    def write(key, quiet, noticed):
        rows = [[a, f"{key}-15"] for a in quiet]
        doc = {"month": key, "cols": ["appid", "release"], "rows": rows, "noticed": noticed}
        (months / f"{key}.json").write_text(json.dumps(doc), "utf-8")

    write("2013-12", [1], [])  # before the sample starts
    write("2026-10", [2], [])  # already covered
    write("2026-11", list(range(100, 400)), list(range(400, 500)))
    write("2026-12", [900], [])  # still going on
    (months / "index.json").write_text(json.dumps({"last_checked": "2026-12-03"}), "utf-8")
    history.save_sample(
        tmp_path,
        [
            {"appid": 7, "quarter": "2014Q1", "release": "2014-01-05"},
            {"appid": 8, "quarter": "2026Q4", "release": "2026-10-30"},
        ],
    )
    assert history.extend_sample(tmp_path, months, per_month=50) == 50
    added = [r for r in history.load_sample(tmp_path) if int(r["appid"]) >= 100]
    assert len(added) == 50 and {r["quarter"] for r in added} == {"2026Q4"}
    assert {r["release"] for r in added} == {"2026-11-15", "2026-11-01"}  # noticed: month only
    assert history.extend_sample(tmp_path, months, per_month=50) == 0


def test_games_are_measured_when_each_window_passes():
    released = date(2026, 10, 20)
    result = lambda n: {"months_observed": n}  # noqa: E731
    assert not history.due(released, None, date(2026, 11, 30))  # second month isn't over
    assert history.due(released, None, date(2026, 12, 1))
    assert not history.due(released, result(2), date(2027, 9, 30))
    assert history.due(released, result(2), date(2027, 10, 1))  # the first year just ended
    assert not history.due(released, result(12), date(2030, 1, 1))  # both measured
