"""`stp track …` commands."""

from __future__ import annotations

import gzip
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from pipeline.config import ROOT, steam_api_key
from pipeline.fetch.client import SteamClient
from pipeline.fetch.control import RunControl, parse_duration
from pipeline.tracking.daily import TRACKING, run_daily, seed_from_raw
from pipeline.tracking.store import COMING_SOON, TrackingStore

track_app = typer.Typer(help="Daily tracking of new releases (first year).", no_args_is_help=True)
console = Console()

DEFAULT_DIR = ROOT / "tracking-data"
Dir = Annotated[Path, typer.Option("--dir", help="Tracking data directory.")]


def _today(value: str | None) -> date:
    return date.fromisoformat(value) if value else datetime.now(UTC).date()


@track_app.command("seed")
def seed(
    dir: Dir = DEFAULT_DIR,
    today: Annotated[str | None, typer.Option(help="Override today (YYYY-MM-DD).")] = None,
):
    """Start the catalog from the local GetItems cache (no requests)."""
    from pipeline import db

    store = TrackingStore(dir)
    if (dir / "catalog.csv").exists():
        console.print(f"[red]{dir / 'catalog.csv'} already exists; refusing to overwrite.[/red]")
        raise typer.Exit(1)
    conn = db.connect()
    rows = conn.execute("SELECT key, body_gz, fetched_at FROM raw_responses WHERE kind = 'items'")
    raw = ((k, json.loads(gzip.decompress(b)), f) for k, b, f in rows)
    stats = seed_from_raw(store, raw, _today(today))
    console.print(
        f"[green]Seeded {dir}[/green]: {stats['coming_soon']:,} coming-soon games watched, "
        f"{stats['tracked']:,} recent releases tracked."
    )


@track_app.command("daily")
def daily(
    dir: Dir = DEFAULT_DIR,
    budget: Annotated[
        str | None, typer.Option("--budget", "-b", help="Stop after this long, e.g. 5h.")
    ] = None,
    max_requests: Annotated[int | None, typer.Option("--max-requests")] = None,
    today: Annotated[str | None, typer.Option(help="Override today (YYYY-MM-DD).")] = None,
    skip_if_done: Annotated[
        bool,
        typer.Option(
            "--skip-if-done",
            help="Exit without doing anything if today's run already completed "
            "(for a backup schedule).",
        ),
    ] = False,
):
    """Run one day of tracking. Safe to re-run; a cut-short run resumes next time."""
    store = TrackingStore(dir)
    if not (dir / "catalog.csv").exists():
        console.print("[red]No catalog yet.[/red] Run `stp track seed` first.")
        raise typer.Exit(1)
    day = _today(today)
    if skip_if_done and store.load_state().get("last_run") == day.isoformat():
        console.print(f"Today's run ({day}) already completed; nothing to do.")
        return
    control = RunControl(
        budget_s=parse_duration(budget) if budget else None, max_requests=max_requests
    )
    with control.handle_sigint(), SteamClient(control) as client:
        stats = run_daily(
            store,
            client,
            day,
            steam_api_key(),
            TRACKING,
            log=lambda m: console.print(f"  {m}"),
        )
    console.print(
        f"[green]Done[/green] in {stats['duration_s']}s, {stats['requests']:,} requests"
        + (f" (stopped: {stats['stop_reason']})" if stats["stop_reason"] else "")
    )


def _read_runs(dir: Path) -> list[dict]:
    import csv

    path = dir / "runs.csv"
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


@track_app.command("status")
def status(dir: Dir = DEFAULT_DIR):
    """Summarize the tracking data."""
    store = TrackingStore(dir)
    catalog = store.load_catalog()
    state = store.load_state()
    today = datetime.now(UTC).date()
    table = Table("", "value")
    runs = _read_runs(dir)
    if runs:
        last = runs[-1]
        how = f"stopped early: {last['stop_reason']}" if last["stop_reason"] else "complete"
        table.add_row("last run", f"{last['date']} ({how}, {last['requests']} requests)")
        table.add_row("daily counts still due", last["histograms_pending"] or "0")
    else:
        table.add_row("last run", "never")
    table.add_row("last complete run", state.get("last_run", "never"))
    table.add_row(
        "coming soon (watched)", f"{sum(e.status == COMING_SOON for e in catalog.values()):,}"
    )
    table.add_row("tracked now", f"{sum(e.is_tracked(today) for e in catalog.values()):,}")
    table.add_row(
        "snapshot files", str(len(list((dir / "snapshots").glob("*.csv")))) if dir.exists() else "0"
    )
    table.add_row(
        "daily-count files",
        str(len(list((dir / "daily_reviews").glob("*.csv")))) if dir.exists() else "0",
    )
    console.print(table)


@track_app.command("check")
def check(
    dir: Dir = DEFAULT_DIR,
    today: Annotated[str | None, typer.Option(help="Override today (YYYY-MM-DD).")] = None,
):
    """Exit with an error unless today's run has completed (used for alerts)."""
    day = _today(today)
    last = TrackingStore(dir).load_state().get("last_run")
    if last == day.isoformat():
        console.print(f"OK: the run for {day} completed.")
        return
    runs = _read_runs(dir)
    detail = ""
    if runs and runs[-1]["date"] == day.isoformat() and runs[-1]["stop_reason"]:
        detail = f" Today's run stopped early: {runs[-1]['stop_reason']}."
    console.print(f"[red]Not complete:[/red] last completed run is {last or 'never'}.{detail}")
    raise typer.Exit(1)


@track_app.command("export")
def export(
    dir: Dir = DEFAULT_DIR,
    out: Annotated[Path, typer.Option(help="Output folder for the website.")] = ROOT
    / "web"
    / "public"
    / "data"
    / "releases",
    min_reviews: Annotated[
        int, typer.Option(help="List games with at least this many reviews.")
    ] = 5,
):
    """Write the New Releases page data (meta, games, aggregates, per-game histories)."""
    from pipeline.tracking import export as exporter

    meta = exporter.run(TrackingStore(dir), out, min_reviews)
    console.print(
        f"[green]Exported to {out}[/green]: {meta['tracked']:,} tracked games, "
        f"{meta['listed_games']:,} listed, data through {meta['data_through']}"
    )


GAMES_PARQUET = ROOT / "web" / "public" / "data" / "games.parquet"


@track_app.command("launch-dates")
def launch_dates(
    dir: Dir = DEFAULT_DIR,
    games: Annotated[
        Path, typer.Option(help="Parquet file listing the games (appid, review_count).")
    ] = GAMES_PARQUET,
    budget: Annotated[
        str | None, typer.Option("--budget", "-b", help="Stop after this long, e.g. 4h.")
    ] = None,
    max_requests: Annotated[int | None, typer.Option("--max-requests")] = None,
):
    """Backfill first-review dates (most-reviewed games first). Resumable."""
    import pyarrow.parquet as pq

    from pipeline.tracking import launch

    t = pq.read_table(games, columns=["appid", "review_count"]).to_pylist()
    appids = [int(r["appid"]) for r in sorted(t, key=lambda r: (-r["review_count"], r["appid"]))]
    control = RunControl(
        budget_s=parse_duration(budget) if budget else None, max_requests=max_requests
    )
    with control.handle_sigint(), SteamClient(control) as client:
        stats = launch.backfill(
            dir, appids, client, datetime.now(UTC).date(), log=lambda m: console.print(f"  {m}")
        )
    console.print(
        f"[green]Done[/green]: {stats['fetched']:,} fetched, {stats['errors']:,} errors, "
        f"{stats['pending']:,} still to go"
    )


@track_app.command("launch-seed")
def launch_seed(dir: Dir = DEFAULT_DIR):
    """Add first-review dates from review histograms already in the local cache."""
    from pipeline import db
    from pipeline.tracking import launch

    conn = db.connect()
    rows = conn.execute(
        "SELECT key, body_gz, fetched_at FROM raw_responses "
        "WHERE kind = 'histogram' AND status_code = 200"
    )
    bodies = (
        (int(k), json.loads(gzip.decompress(b)), datetime.fromtimestamp(f, tz=UTC).date())
        for k, b, f in rows
    )
    n = launch.seed_from_histograms(dir, bodies)
    console.print(f"[green]Added {n:,} dates[/green] to {dir / launch.FILE}")


@track_app.command("unnoticed")
def unnoticed_overlay(
    dir: Dir = DEFAULT_DIR,
    data: Annotated[
        Path, typer.Option(help="The exported unnoticed/ folder to update in place.")
    ] = ROOT / "web" / "public" / "data" / "unnoticed",
):
    """Apply the tracker's latest review counts to the unnoticed-releases files."""
    from pipeline.export import unnoticed

    stats = unnoticed.overlay(TrackingStore(dir), data)
    console.print(
        f"[green]Updated[/green] {data}: {stats['updated']:,} games re-counted, "
        f"{stats['now_noticed']:,} passed {unnoticed.THRESHOLD} reviews, {stats['added']:,} new "
        f"releases added; checked through {stats['last_checked']}"
    )


@track_app.command("history-sample")
def history_sample(
    dir: Dir = DEFAULT_DIR,
    per_quarter: Annotated[int, typer.Option(help="Games per release quarter.")] = 300,
    first: Annotated[str, typer.Option(help="First release quarter, e.g. 2014Q1.")] = "2014Q1",
    seed: Annotated[int, typer.Option()] = 0,
    force: Annotated[bool, typer.Option(help="Replace an existing sample.")] = False,
):
    """Draw the random per-quarter sample from the main dataset (once; see history.py)."""
    import duckdb

    from pipeline.config import ANALYSIS_DB_PATH
    from pipeline.tracking import history

    if (dir / history.SAMPLE_FILE).exists() and not force:
        console.print(f"[red]{dir / history.SAMPLE_FILE} exists;[/red] use --force to replace it.")
        raise typer.Exit(1)
    con = duckdb.connect(str(ANALYSIS_DB_PATH), read_only=True)
    releases = con.execute(
        "SELECT appid, first_release::DATE FROM games "
        "WHERE NOT is_coming_soon AND first_release::DATE <= current_date - INTERVAL 31 DAY"
    ).fetchall()
    rows = history.draw_sample(releases, per_quarter, first, seed)
    history.save_sample(dir, rows)
    quarters = len({r["quarter"] for r in rows})
    console.print(f"[green]Sampled {len(rows):,} games[/green] across {quarters} quarters.")


@track_app.command("history")
def history_fetch(
    dir: Dir = DEFAULT_DIR,
    budget: Annotated[
        str | None, typer.Option("--budget", "-b", help="Stop after this long, e.g. 3h.")
    ] = None,
    max_requests: Annotated[int | None, typer.Option("--max-requests")] = None,
):
    """Fetch review histories for the sampled games. Resumable.

    First adds a sample of any release month that has finished since the last run.
    """
    from pipeline.tracking import history

    added = history.extend_sample(dir, ROOT / "web" / "public" / "data" / "unnoticed")
    if added:
        console.print(f"  added {added:,} newly released games to the sample")

    control = RunControl(
        budget_s=parse_duration(budget) if budget else None, max_requests=max_requests
    )
    with control.handle_sigint(), SteamClient(control) as client:
        stats = history.backfill(
            dir, client, datetime.now(UTC).date(), log=lambda m: console.print(f"  {m}")
        )
    console.print(
        f"[green]Done[/green]: {stats['fetched']:,} fetched, {stats['errors']:,} errors, "
        f"{stats['pending']:,} still to go"
    )


@track_app.command("history-summary")
def history_summary(dir: Dir = DEFAULT_DIR):
    """Per release quarter: share of sampled games with no / under 10 reviews at a fixed age."""
    from pipeline.tracking import history

    table = Table(
        "quarter", "measured", "0 reviews (2 mo.)", "<10 (2 mo.)", "0 reviews (1 yr)",
        "<10 (1 yr)", "median (1 yr)",
    )  # fmt: skip
    fmt = lambda v: "–" if v is None else f"{v}%"  # noqa: E731
    for q in history.summarize(dir):
        table.add_row(
            q["quarter"], f"{q['measured']:,}", fmt(q["early_zero"]), fmt(q["early_under"]),
            fmt(q["year_zero"]), fmt(q["year_under"]), str(q["year_median"] or "–"),
        )  # fmt: skip
    console.print(table)
