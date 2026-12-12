# Steam Tag Analysis

**Which genre mixes beat expectations on Steam, how does a game's reception change after launch, and how many new
games go unnoticed?**

An end-to-end data project: a resumable Python scraper for ~200k Steam apps, a statistical model of 60k reviewed
games and 120M reviews, a daily tracker that follows every new release through its first year, and a static website
that queries the results in the browser.

> **Live site: https://steam.amww.com.br/**
> · [Tag Explorer](https://steam.amww.com.br/#/explore?tags=Tower%20Defense,VR)
> · [Game Lookup](https://steam.amww.com.br/#/games/1145360)
> · [Review Timelines](https://steam.amww.com.br/#/timelines?games=275850)
> · [New Releases](https://steam.amww.com.br/#/releases)
> · [Unnoticed Releases](https://steam.amww.com.br/#/unnoticed)
> · [Findings](https://steam.amww.com.br/#/findings)
> · [Write-up](https://steam.amww.com.br/#/writeup)
> · [Methodology](https://steam.amww.com.br/#/methodology)

| Tag Explorer | Review Timelines |
|---|---|
| ![Tag Explorer: how Tower Defense + VR games score against what their tags predict](docs/screenshots/tag-explorer.jpg) | ![No Man's Sky review timeline with turning points](docs/screenshots/timelines.jpg) |
| **Unnoticed Releases** | **Genres by year** |
| ![Share of each year's games with under 10 reviews in their first year, flat at about half since 2018, while low-effort store pages became rarer](docs/screenshots/unnoticed-trend.jpg) | ![Heatmap of genres by release year, coloured by how much more or less often they go unnoticed than that year's average](docs/screenshots/genre-heatmap.jpg) |

**Read the write-up:** [What 60,000 Steam games say about genre mixes](https://steam.amww.com.br/#/writeup),
covering the asset-flip trap, publisher-wide review bombs, No Man's Sky's comeback, and whether Steam is filling up
with games nobody plays.

## Highlights

- **Mix effects, done carefully.** Each game's score is an empirical-Bayes estimate. A ridge model predicts it from
  its tags, and a tag mix's *effect* is how far its games beat that prediction. Statistics are **clustered by
  developer**: one studio's 30 near-identical games once topped the rankings, so each developer now counts once.
  Clone operations that ship look-alike games under a new developer name each time are grouped into one
  (shared publisher, near-identical titles, or self-named shells with matching tags and release windows).
  Each mix is compared with the model refitted without its own games (an exact closed form for ridge), which
  recovers 100% of a planted interaction instead of 87%. Rankings use 90% CIs with Benjamini–Hochberg
  false-discovery control.
- **Turning points in 5,000 review histories.** PELT change-point detection on monthly review scores, matched to the
  nearest developer update. It recovers No Man's Sky's comeback patch by patch, Cyberpunk 2077's recovery, and
  publisher-wide review bombs.
- **Comparing games at the same age.** Is a growing share of new games going unnoticed (under 10 reviews)?
  Counting reviews today says yes, but older games have simply had longer to collect them. A seeded random sample
  of over 15,000 games, measured over the same window (first 2 months, first year) from their review histories and
  weighted by each month's releases, says no: about half have gone unnoticed every year since 2018, with 90%
  intervals. Store-page signals (screenshots, languages, description length, price…) show which games are at risk,
  and a month-by-month list of every unnoticed release is there to browse and download.
- **Pausable data collection.** Every fetch stage is a persistent job queue in SQLite; results and "done" flags
  are written in one transaction, so a run can be stopped at any moment (Ctrl+C, `--budget 30m`, power loss) and
  resumed with no lost or duplicated work.
- **No backend.** The site is static Parquet/JSON, loaded per page as needed, and runs live, developer-clustered
  SQL in the browser with DuckDB-WASM. It's hosted on GitHub Pages under a custom domain; the build reads its
  address from the repository's Pages settings, and moves to any other host by setting `VITE_BASE`.

## Architecture

```
 Steam store APIs ──► fetch (rate-limited, resumable job queue) ──► SQLite raw cache
                                                                         │
                                       stp build ──► DuckDB tables ◄─────┘
                                                        │
                       stp analyze ──► scores · ridge model · combo effects · timelines
                                                        │
                       stp export  ──► web/public/data/*.parquet|json
                                                        │
            web/ (Vite + React + TS) ──► DuckDB-WASM + Observable Plot ──► GitHub Pages
                                                        ▲
 Steam (daily) ──► stp track ──► tracking-data branch (CSV) ──► new releases, unnoticed lists, same-age sample
```

```
pipeline/
  fetch/      client (rate limits, retries), job queue, run control, one module per endpoint
  build/      raw JSON → clean tables (games, tags, developers, monthly reviews, news)
  analysis/   shrinkage, ridge baseline, combo statistics, timeline metrics + change points
  export/     website data files, findings.json, unnoticed-release lists and trends
  tracking/   daily release tracker, launch dates, same-age review-history sample
web/src/      pages, components, DuckDB-WASM data layer
notebooks/    01 tag exploration · 02 combo effects review · 03 timeline validation
tests/        pytest: queue/resume, parsers, statistics on synthetic data with planted effects, tracking
```

## Running it

```bash
python -m venv .venv && .venv/Scripts/activate      # or: source .venv/bin/activate
pip install -e ".[analysis,notebook,dev]"
cp .env.example .env                                  # add a free Steam Web API key
```

```bash
stp fetch all --budget 30m      # app list → tag list → store details, developers and page signals (resumable)
stp fetch timelines --top 5000 # review history + announcements for the top 5,000 games
stp status                      # progress per stage
stp build && stp analyze && stp export
```

Any fetch can be stopped and resumed by running the same command again. Useful extras:
`--retry-failed`, `--stale-after 30d` (refresh old data), `stp probe items-batch` (measure endpoint limits).

```bash
cd web && npm install && npm run dev                  # site at http://localhost:5173
```

Tests and lint: `ruff check . && pytest`, and in `web/`: `npm test` (Vitest unit tests), `npm run build`,
then `npm run test:e2e` (Playwright smoke test of every page against the build). CI runs both on every push, plus
the tracker's tests with only its base dependencies installed (as the daily workflow runs it). Pushes to `main`
deploy the site.

## Monthly refresh

A scheduled workflow ([`refresh.yml`](.github/workflows/refresh.yml)) re-collects everything from Steam on the
2nd of each month (about 3 hours on a GitHub runner), rebuilds and re-analyses it, and checks the result against
the published data (`stp check-export`: no big drops in games, mixes or timelines; model fit and the
planted-effect check in range) before committing it and redeploying. A run that stops early caches its database,
so re-running the workflow that month resumes it. The site footer shows the data's date.

## Release tracking

A scheduled workflow ([track.yml](.github/workflows/track.yml)) runs every day and follows **every newly released
Steam game for its first year**. It finds new store pages, watches coming-soon games for their release, snapshots
each tracked game's review totals, and keeps exact positive and negative counts per day. It also saves each new game's store page
as it was on launch day. Data goes to the [`tracking-data`](../../tree/tracking-data) branch as plain CSV, and the
[New Releases](https://steam.amww.com.br/#/releases) and [Unnoticed Releases](https://steam.amww.com.br/#/unnoticed)
pages are rebuilt from it after every run. A backup run later in the day finishes a run that GitHub started late or
dropped, and a failed day opens an issue.

A second daily workflow ([launch-dates.yml](.github/workflows/launch-dates.yml)) fills in two slower datasets a
slice at a time: each game's first-review date (the real launch of early-access games), and review histories for
the same-age sample, which re-measures each game once its 2-month and 12-month windows have passed and adds 200
games from every month that finishes.

```bash
stp track seed --dir tracking-data      # one-time: start from the local cache
stp track daily --dir tracking-data     # what the workflow runs each day
stp track status --dir tracking-data
stp track history --dir tracking-data   # same-age sample (resumable); history-summary prints it
```

## Caveats

Scores use Steam's filtered review counts; tags are today's tags; delisted games are missing (which flatters older
years and makes the newest months look worse); mix effects are correlational; a turning point's "nearest
announcement" shows proximity, not cause; store-page signals describe pages as they are today.
Details on the [methodology page](https://steam.amww.com.br/#/methodology). Not affiliated with Valve.

See [PLAN.md](PLAN.md) for the original design and milestones.
