# Steam Tag Analysis — Project Plan

Two interactive explorations of Steam data, published as a static website:

1. **Tag Mix Explorer**: every Steam game with 20+ reviews. Which combinations of user tags score above or below what their individual tags predict? The goal is to surface obscure, high-performing niches.
2. **Review Timelines**: the top ~1,000 games (expandable). How their positive-review percentage moves month by month, with patches and announcements marked on the chart.

Constraints: the scraper must be **pausable and resumable** (no multi-day runs), and the site must be **fully static** so it works on GitHub Pages now and on a personal domain later. The project should be presentable enough for a CV.

---

## 1. Data sources (tested 2026-11-18)

| Purpose | Endpoint | Auth | Notes |
|---|---|---|---|
| All app IDs | `api.steampowered.com/IStoreService/GetAppList/v1/` | **Steam Web API key** (403 without) | Paginated (`last_appid`, `max_results` ≤ 50k), with filters like `include_games=1` and `include_dlc=0`. A free key comes from steamcommunity.com/dev/apikey. |
| Tags with weights, review summary, release date, price | `api.steampowered.com/IStoreBrowseService/GetItems/v1/?input_json=…` | none | **Batched**: many app IDs per request. Returns `tags: [{tagid, weight}]` (top 20), `reviews.summary_filtered.{review_count, percent_positive}`, `release.original_steam_release_date` and `best_purchase_option`. This is the main source for the tag dataset. |
| Tag ID → name | `api.steampowered.com/IStoreService/GetTagList/v1/?language=english` | none | One call. |
| Monthly review history | `store.steampowered.com/appreviewhistogram/{appid}?l=english&review_score_preference=0` | none | `results.rollups[]` = `{date, recommendations_up, recommendations_down}` per month for the game's whole life. One call per game. |
| Patch notes and events | `api.steampowered.com/ISteamNews/GetNewsForApp/v2/?appid=…&count=…` | none | Used for the timeline markers. |
| Exact review counts (optional) | `store.steampowered.com/appreviews/{appid}?json=1&num_per_page=0&purchase_type=all` | none | `query_summary.total_positive/total_negative`. Only needed if the integer-rounded `percent_positive` from GetItems turns out to be too coarse. |
| Fallback app list | `steamspy.com/api.php?request=all&page=N` | none | 1,000 apps per page, max 1 request per 60 s. Use only if no API key is available. |

**Effect on scrape time:** because GetItems is batched, the full tag dataset should take **under ~1–2 hours of total runtime**, not days. Pausability is still built in from the start, because histograms, news and future refreshes are per-game calls.

### Scrape budget estimate
| Stage | Calls | Est. time at a polite rate |
|---|---|---|
| App list | ~3–5 pages | < 1 min |
| GetItems (~150k games ÷ 200 per batch, measured) | ~750 | 15–20 min |
| Histograms (top 1k) | 1k | ~20 min |
| News (top 1k) | 1k | ~20 min |

The real batch size and safe request rate get measured in Milestone 1. Expanding the timelines to 5–10k games is cheap if that's wanted later.

---

## 2. Architecture

```
            ┌───────────────────── pipeline/ (Python) ─────────────────────┐
 Steam APIs │  fetch  ──►  raw cache (SQLite)  ──►  build  ──►  analysis   │
            │   ▲  job queue + resumable state       DuckDB      stats     │
            └───┴──────────────────────────────────────────┬───────────────┘
                                                           │ export
                                                           ▼
                                     web/public/data/*.parquet | *.json
                                                           │
            ┌────────────── web/ (Vite + React + TS, static) ┴─────────────┐
            │  DuckDB-WASM queries over Parquet · charts · routing         │
            └──────────────────────────────────────────────────────────────┘
                     │ GitHub Actions build → GitHub Pages (later: own domain)
```

The website never calls Steam. It reads only precomputed files, so hosting is just a folder of files.

---

## 3. Repository layout

```
steam-tag-analysis/
├── README.md                # demo link, GIF, summary, how to run
├── PLAN.md
├── pyproject.toml           # uv-managed; ruff, pytest config
├── .env.example             # STEAM_API_KEY=
├── pipeline/
│   ├── cli.py               # Typer CLI entry: `stp fetch|build|analyze|export`
│   ├── config.py
│   ├── db.py                # SQLite connection, schema, migrations
│   ├── fetch/
│   │   ├── client.py        # httpx client, rate limiter, retries, backoff
│   │   ├── jobs.py          # job queue: enqueue / claim / complete / fail
│   │   ├── applist.py
│   │   ├── items.py         # GetItems batches
│   │   ├── histograms.py
│   │   └── news.py
│   ├── build/               # raw JSON → clean tables (DuckDB)
│   ├── analysis/
│   │   ├── shrinkage.py     # empirical-Bayes beta-binomial
│   │   ├── combos.py        # pair/triple mining, lift, interaction effects
│   │   ├── model.py         # baseline additive model (ridge on tag dummies)
│   │   └── timelines.py     # monthly %, drift, change points, news alignment
│   └── export/              # writes web/public/data/
├── notebooks/               # exploration only, not part of the pipeline
├── tests/                   # analysis math + parsers (fixtures from real responses)
├── data/                    # gitignored: steam.sqlite, analysis.duckdb
└── web/
    ├── vite.config.ts       # `base` from env → portable hosting
    ├── src/
    │   ├── pages/           # Home, TagExplorer, HiddenGems, Timelines, Findings, Methodology
    │   ├── components/
    │   ├── data/            # DuckDB-WASM init + typed query helpers
    │   └── lib/
    └── public/data/         # exported artifacts (committed or built in CI)
```

---

## 4. Pipeline design

### 4.1 Pausable, resumable fetching (core requirement)
All fetch state lives in SQLite (`data/steam.sqlite`), so stopping the process at any moment loses at most the request in flight.

**Tables**
- `jobs(kind, key, status, attempts, last_error, updated_at)`. `kind` ∈ `applist_page | items_batch | histogram | news`, and `status` ∈ `pending | done | failed`. Primary key `(kind, key)`.
- `raw_responses(kind, key, fetched_at, status_code, body_gz)`. The gzipped raw JSON is never thrown away, so parsers can be re-run without re-fetching.
- `meta(key, value)` for the app-list cursor, tag-list version hash and so on.

**Behavior**
- `stp fetch items` enqueues the missing jobs, then processes pending ones. Each job's result and its `done` status are written in **one transaction**, so it's crash-safe.
- **Ctrl+C** triggers a graceful stop: finish the current request, commit, exit. A hard kill or power loss is also safe because of the transactions.
- `--budget 30m` / `--max-requests N` stops cleanly after a time or request limit, for short sessions.
- Re-running the same command resumes where it stopped. `stp status` shows progress per stage (done/pending/failed and an ETA).
- Rate limiting uses a token bucket (configurable requests per second) with jitter. On 429 or 5xx: exponential backoff, honoring `Retry-After`. After N failures a job is marked `failed` and can be retried later with `stp fetch --retry-failed`.
- Refreshes: jobs carry `fetched_at`. `stp fetch histograms --stale-after 30d` re-queues only outdated entries, for monthly updates.

### 4.2 Fetch stages
1. **App list**: GetAppList (games only) → `apps(appid, name, last_modified)`.
2. **Items**: GetItems in batches → tags with weights, review summary, release date, price, type.
3. **Tag list**: one call → `tags(tagid, name)`.
4. **Select the timeline set**: the top N games by `review_count` (N=1000 by default, configurable). Optionally add a stratified sample of mid-size games so the set isn't popularity-only.
5. **Histograms** for the timeline set.
6. **News** for the timeline set. Only items with feed type "patch notes / announcements" are kept.

### 4.3 Build (raw → clean, DuckDB)
- `games(appid, name, release_date, price_usd, is_free, is_early_access, review_count, pct_positive, n_pos, n_neg)`
- `game_tags(appid, tagid, rank, weight, weight_share)`, where `weight_share = weight / max weight for that game`
- `tags(tagid, name, n_games)`
- `review_monthly(appid, month, up, down)`
- `news(appid, date, title, url, feed)`
- Filters: game type only, `review_count ≥ 20`, no adult-only/test apps.

**Tag relevance rule** (important for "obscure" combos): a tag counts for a game only if it is in the game's **top 10 tags by votes** (about 9.3 tags per game). A vote-share cutoff was tested and dropped: shares decline so slowly that even the 20th tag has a median of 35% of the top tag's votes, so the cutoff readmitted almost everything (see `notebooks/01_explore_tags.ipynb`). The rank cutoff is a config value, and the site's methodology page shows a sensitivity check.

---

## 5. Analysis

### 5.1 Game-level score
Raw `n_pos / n` is noisy for small games. Fit a **beta-binomial prior** to all games (empirical Bayes) and use each game's posterior mean as its score. A game with 20 reviews moves toward the global mean; one with 200k reviews keeps its own score. Every game counts once, so big titles don't dominate a combo.

### 5.2 Combo statistics
- **Mining**: count co-occurrence for all tag pairs and triples among relevant tags, with minimum support (≥ 15 games, configurable). Apriori-style pruning keeps triples manageable.
- **For each combo**: `n_games`, mean shrunken score, bootstrap 90% CI, median review count, median release year.
- **Developer clustering**: games from one developer aren't independent (sequels, asset-flip series), so each developer's games are averaged first, and CIs and p-values use developers as the unit (`n_devs`, minimum 5). Without this, one studio's series of about 30 near-identical games topped the triple rankings.
- **Expected score**: fit a **ridge-regularized additive model**: logit(score) ~ Σ tag dummies, plus release-year and price controls. The combo's **interaction effect** = mean residual of games that have the combo. This is the main "this mix outperforms its parts" number.
- Interaction effects are **conservative**: without interaction terms, the additive model absorbs part of a real interaction into its tags' own coefficients (a test with a planted effect recovers roughly 40% of it). Rankings are still valid; absolute sizes are lower bounds. This goes on the methodology page. *(Fixed in P2.8: each mix is now compared with a leave-mix-out baseline.)*
- **Simpler lift metric** for display: combo mean − mean of its single-tag means.
- **Multiple-comparison caution**: thousands of combos means some look great by chance. Rank by the CI lower bound, apply a Benjamini-Hochberg flag, and say this on the methodology page.

### 5.3 "Hidden gems" ranking
Combos with **low support (15–100 games)**, a **high interaction effect** and a **tight CI**, excluding combos made of near-synonym tags (e.g. "Roguelike" + "Roguelite") detected by very high co-occurrence.

### 5.4 Timelines
For each game in the timeline set:
- monthly % positive, cumulative %, and 3-month rolling %, with months under ~20 reviews faded out
- **launch score** (first 3 months) vs **current score**, and **drift**
- **change-point detection** (`ruptures`, PELT) on the monthly series, with each change point matched to the nearest news item within ±30 days ("dip after update 1.4", "recovery after patch")
- aggregate views: average trajectory by primary tag, normalized to months since release

### 5.5 Known biases (shown on the Methodology page)
Survivorship (delisted games are missing). Early-access start dates are missing for many older games (e.g. Rust shows its 2018 1.0 date, not 2013), so release-year controls are approximate; for the timeline set, the first month with reviews is used instead. Tags are today's tags, not the ones at launch. `summary_filtered` excludes off-topic review bombs. GetItems' `percent_positive` is rounded to an integer. Free-to-play and early-access games are flagged and filterable. The timeline set is biased toward popular games.

---

## 6. Export (pipeline → web)

| File | Contents | Expected size |
|---|---|---|
| `games.parquet` | game rows with shrunken score and core fields | ~2–4 MB |
| `game_tags.parquet` | relevant tags per game | ~2–3 MB |
| `tags.json` | tag ID → name, game count | small |
| `combos_pairs.parquet` / `combos_triples.parquet` | precomputed stats + effects | ~1–5 MB |
| `timelines/index.json` | timeline set: appid, name, summary metrics | small |
| `timelines/{appid}.json` | monthly series + change points + news markers, **lazy-loaded** | ~5–20 KB each |
| `meta.json` | scrape date, thresholds used, counts | tiny |

The Parquet files are loaded into **DuckDB-WASM**, so the explorer can run arbitrary user-chosen combos (e.g. 4 tags, custom filters) in the browser, not just the precomputed ones.

---

## 7. Website

**Stack:** Vite + React + TypeScript, React Router, DuckDB-WASM, Observable Plot (charts), plus d3-force for the co-occurrence network. Tailwind or CSS modules for styling. Light and dark theme.

### Pages
1. **Home**: one-sentence pitch, three headline findings as cards, links into both tools.
2. **Tag Explorer**
   - tag picker (autocomplete, multi-select) → live stats for that exact combo, with its CI and the games in it
   - "best companions" table for the chosen tags: which added tag raises or lowers the score most
   - scatter plot: combo popularity (n games) vs interaction effect, hover for details
   - filters: release year range, price, free-to-play, early access, minimum reviews
   - tag co-occurrence network (top ~150 tags), colored by average score
3. **Hidden Gems**: a curated, sortable list from §5.3, each item linking into the explorer.
4. **Timelines**
   - game search → monthly % chart with news markers and change-point annotations
   - compare up to 4 games, aligned by calendar date or by months since release
   - leaderboards: biggest recoveries, biggest declines, most stable
   - tag-aggregate trajectories
5. **Findings**: 5–10 written insights with embedded charts. This is the page someone reads in 30 seconds.
6. **Methodology**: data sources, the shrinkage and interaction model in plain language, thresholds, biases, scrape date.

### Portable hosting
- `base` in `vite.config.ts` comes from `VITE_BASE` (`/steam-tag-analysis/` for GitHub Pages, `/` or `/steam/` for your own domain).
- All data fetches use `import.meta.env.BASE_URL`, so there are no hard-coded absolute paths.
- **Hash router** (or a `404.html` SPA redirect) so deep links work on GitHub Pages without server config.
- Moving to your own domain = change `VITE_BASE` and deploy the same `dist/` folder anywhere.

### Quality bar
Responsive down to phone width. Loading states while DuckDB-WASM initializes (about 1–2 s). Shareable URLs (state in query params, e.g. `#/explore?tags=Roguelike,Farming`). Basic accessibility (keyboard navigation, chart alt text, color-blind-safe palette). Lighthouse performance check.

---

## 8. Engineering and CI

- **Python**: 3.12, `uv`, `httpx`, `duckdb`, `polars`, `numpy`/`scipy`, `scikit-learn` (ridge), `ruptures`, `typer`, `rich` (progress bars). `ruff` + `pytest`.
- **Tests**: parsers against saved real responses (fixtures); shrinkage and lift math against hand-computed cases; job-queue resume behavior (kill mid-run, verify no duplicate or lost jobs).
- **Web**: ESLint, TypeScript strict, Vitest for the query helpers.
- **GitHub Actions**
  - `ci.yml`: lint and test both halves on every push and PR.
  - `deploy.yml`: build `web/` and deploy to Pages on push to `main`.
  - The data refresh stays **local** for now (`stp fetch … && stp build && stp analyze && stp export`, then commit the exported files). A scheduled incremental refresh in Actions is possible later, since incremental updates fit well inside the 6-hour job limit.
- **Secrets**: `STEAM_API_KEY` goes in `.env` (gitignored). Raw data and `data/` are never committed; only the aggregated exports are published.

---

## 9. Milestones

### M0 — Setup (½ day)
- [ ] git init, repo skeleton, `uv` project, ruff/pytest, `.env.example`, `.gitignore`
- [ ] Vite + React + TS app skeleton with `VITE_BASE` wiring and a deploy workflow (an empty site live on Pages early)

### M1 — Resumable fetcher (1–2 days)
- [ ] SQLite schema, job queue, rate-limited client with backoff
- [ ] Graceful Ctrl+C, `--budget`, `stp status`
- [ ] Stages: applist → items → taglist
- [x] Measure the real GetItems batch limit (200 OK, 400 rejected) and record it in config
- [ ] Confirm a safe sustained request rate during the first full run
- [ ] Test: interrupt and resume with no lost or duplicated jobs

### M2 — Build + first exploration (1–2 days)
- [x] Raw → clean tables in DuckDB (`stp build`, ~26 s)
- [x] Notebook: tag distributions, choosing the tag relevance thresholds, sanity checks against the Steam store (`notebooks/01_explore_tags.ipynb`)
- [x] Tag relevance rule decided: top 10 tags by votes only

### M3 — Tag-mix analysis (2–3 days)
- [x] Shrinkage, combo mining, additive model, interaction effects, CIs (`stp analyze`, ~10 s)
- [x] Developer info fetch (`stp fetch basic`) and developer-clustered combo statistics
- [x] Notebook: first candidate "hidden gems". Check that they're real and not tag synonyms or noise (`notebooks/02_combo_effects.ipynb`)
- [x] Export to Parquet and JSON (`stp export`, ~4.8 MB)

### M4 — Tag Explorer + Hidden Gems pages (3–4 days)
- [x] DuckDB-WASM data layer (self-hosted engine, developer-clustered live queries), tag picker, combo stats, companions table, scatter, filters, URL state
- [x] Co-occurrence network (landing state of the explorer)
- [x] Hidden Gems / Cursed Combos page over the precomputed combos
- [x] Turn on GitHub Pages (source: GitHub Actions) and check the live deploy

### M5 — Timelines pipeline (1–2 days)
- [x] Timeline-set selection, histogram + news fetch stages (resumable, same queue; `stp fetch timelines`, ~45 min for 1k games)
- [x] Monthly metrics, change points, news alignment, export (weekly rollups for newer games are summed into months)
- [x] Review notebook (`notebooks/03_review_timelines.ipynb`)

### M6 — Timelines page (2–3 days)
- [x] Single-game chart with turning-point markers, review volume, and nearest-announcement table
- [x] Comparison mode (up to 4 games, calendar or since-launch alignment, optional smoothing), shareable URLs
- [x] Leaderboards (comebacks, declines, most improved, most consistent) and tag-aggregate trajectories

### M7 — Story and polish (2–3 days)
- [x] Findings page (8 findings; numbers generated into findings.json by `stp export`) and Methodology page
- [x] Home page with headline cards and tool links
- [x] Responsive and dark-mode pass, accessibility (skip link, focus rings, reduced motion, CVD-validated chart palette), code-split bundles
- [x] README with screenshots, architecture and live links

---

## 10. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Undocumented endpoints (GetItems, histogram) change or get stricter | Raw responses are cached, so the analysis survives; parsers are isolated per endpoint; SteamSpy is a fallback for tags and summaries |
| Rate limiting / IP throttling | Conservative token bucket, backoff, budgeted sessions; the total call count is low thanks to batching |
| No API key available | SteamSpy `request=all` as the app list (slower, slightly incomplete coverage) |
| "Interesting" combos are statistical noise | Shrinkage, CI-lower-bound ranking, minimum support, multiple-comparison flag, manual review in M3 |
| Tag synonyms dominate the results | Detect near-synonym pairs (co-occurrence ratio), exclude or merge them |
| DuckDB-WASM bundle size / load time | Lazy-load it only on the Explorer page; the precomputed JSON views render first |

---

## 11. Open decisions
- Get a Steam Web API key (recommended) or use the SteamSpy fallback.
- Timeline set size: 1k to start. Expanding to 5k is cheap if the first results are interesting.
- Project name and repo name (used in the Pages URL, e.g. `you.github.io/<repo>/`).
- Whether exported data files are committed or built in CI (default: committed, since they're small and reproducible).

---

# Phase 2 — improvements (planned 2026-11-19)

Phase 1 (M0–M7) is complete and live, and daily release tracking runs on GitHub Actions
(`tracking-data` branch). Phase 2 is grouped by purpose and ordered by priority; the
first group protects the tracker, which can't recover days it misses.

### A. Protect the tracker
- [x] **P2.1 Weekly tracking files.** Partition `snapshots/` and `daily_reviews/` by ISO week
  (`YYYY-Www.csv`) instead of month. At ~200 releases/day a monthly file would reach ~55 MB,
  past GitHub's 50 MB warning and near its 100 MB block. Existing monthly files migrate
  automatically on the next run.
- [x] **P2.2 Keep-alive.** GitHub disables schedules after 60 days without repository
  activity. A monthly workflow makes an empty commit to `main` only when `main` has been
  quiet for 30+ days.
- [x] **P2.3 Alerts.** A failed scheduled run opens (or comments on) a `tracking-alert` issue;
  the backup run also alerts if the day still isn't complete. A later successful run closes
  the issue.

### B. New features on the site
- [x] **P2.4 New Releases page** from the tracking data: per-game first-year curves at daily
  resolution; how % positive moves after week 1; early-access vs full launches; which genres
  collect reviews fastest. Needs an export step on the tracking branch (or in the workflow).
- [x] **P2.5 Timelines for the top 5,000 games** (~3 h fetch). Trim per-game news to the 15 latest
  plus announcements linked to turning points; slim `index.json` for search.
- [x] **P2.6 Per-game page**: search any of the ~60k games for its tags, score vs predicted, the
  mixes it belongs to, and its timeline when available.

### C. Better analysis
- [x] **P2.7 Real launch dates for early-access games** from the first month of review history
  (fetched gradually through the scheduled workflow for all ~60k games).
- [x] **P2.8 Stronger mix model** with explicit, regularised pair terms so effect sizes are no longer
  lower bounds; validate on planted effects and document it on the Methodology page.
  *Done differently:* pair terms only lifted planted-effect recovery from 68% to 72% (every game has ~10
  tags, so a tag's main effect and its pair terms are nearly collinear). Instead each mix is compared with
  the ridge model refitted without its own games, via the exact leave-group-out formula: 100% recovery vs
  87% for the shared baseline, checked on every `stp analyze`.
- [x] **P2.9 Clone-studio grouping**: cluster by publisher and near-identical names from the same
  release window, on top of developer grouping. Plus a third rule for self-named shells (the Chinese
  "传奇" MMO clones that topped Hidden Gems). Publisher and name links only apply to games under 2,000
  reviews, so franchises and big publishers' studios stay apart: 489 developer accounts → 155 groups.

### D. Keeping it current
- [x] **P2.10 Scheduled refresh of the main dataset** (monthly): slim the cached store data so a
  runner can refresh it, then re-run build/analyze/export and redeploy, with "data as of" on the site.
  *No slim cache needed:* a full re-fetch takes ~3 h on a runner (1,000 GetItems batches, 300 developer
  batches, 5,000 histograms + news in parallel), so `refresh.yml` starts fresh each month, caches its
  database only to resume a stopped run, and gates publishing on `stp check-export`.

### E. Presentation
- [x] **P2.11 Link previews and metadata**: per-route titles, description, preview image.
  Favicon, Open Graph/Twitter tags with absolute URLs from `VITE_SITE_URL`, a 1200x630 card drawn from
  the data (`scripts/og_image.py`), and per-page titles/descriptions (game names, tag mixes). Previews
  are site-wide: with hash routing, crawlers only ever fetch index.html.
- [x] **P2.12 Write-up**: a short article on the most interesting findings (asset-flip trap,
  publisher-wide review bombs, No Man's Sky's comeback), linked from the README and site.
  On the site at `#/writeup`, dated November 2026 (its argument quotes fixed numbers; its charts read
  the live data), linked from Home, Findings, the footer and the README.
- [x] **P2.13 Frontend tests**: Vitest for query/stats helpers and a browser smoke test in CI.
  24 Vitest unit tests (CIs, formatting, timeline windows, URL state, tag pull, and the Explorer's
  precomputed-vs-live choice against a mocked DuckDB) and an 8-page Playwright smoke test on the
  production build that fails on any console error. Both run in CI.

---

# Phase 3 — Is Steam filling up with low-effort games? (planned 2026-11-30)

Question: has the share of releases that go unnoticed or look low-effort risen, which genres
are most affected, and which games are they? A first look at the existing data shows the
share of games with fewer than 10 reviews rising from 15% (2016) to 50% (2025), but that
compares review totals *today*, so older games had years more to collect them. Three more
gaps: games removed from Steam are missing (making older years look cleaner); we store no
store-page quality signals; and developer info exists only for games with 20+ reviews, so
every small game counts as its own developer.

Two kinds of "low quality", kept separate so they can be compared:
- **Outcome**: *unnoticed* = fewer than 10 reviews at a fixed age (30 days, 1 year);
  *poorly received* = under 60% positive once it has 10+ reviews.
- **Effort**: signals from the store page (below).

### A. Data
- [x] **P3.1 Developer and publisher for every released game**, not only those with 20+ reviews
  (~700 batched GetItems requests, ~12 min), and studio grouping over the whole catalogue. Part
  of the monthly refresh. Enables "releases per developer per year" (prolific mills).
  *Done:* the items request now includes them (no separate stage): 140,640 of 140,815 released
  games. Grouping runs over every released game, with a new **copy** rule (shared description,
  exact or by SimHash, or 2+ identical screenshots). At catalogue scale the publisher rule chained
  labels (BFG, 8floor, Kagura) into 80-account groups, so it now skips publishers whose small games
  come from more than 8 developer accounts: 929 accounts → 368 groups.
- [x] **P3.2 Store-page signals for every game**: screenshot and trailer counts, languages,
  description length, feature categories (achievements, cards, controller), Steam Deck status,
  website/social links, age-rating descriptors. Same batched endpoint (~1,000 requests, ~20 min),
  stored as a compact table, refreshed monthly. Caveat: today's page, not the launch page.
  *Done:* fetched with the same items requests (~25 min for 201k apps, ~0.5 s more per batch);
  `fetch/signals.py` reduces each page to counts and fingerprints before storing (~1.2 KB per
  game), and the build writes `game_signals`. Pre-2014-style pages use sequential screenshot
  names, so they get no screenshot fingerprints.
- [x] **P3.3 Fair historical comparison**: review histograms for a random sample of ~300 games per
  release quarter, 2014–2026 (~15,000 requests, ~7 h, run by the backfill workflow over two days),
  giving reviews in the first 30 days and first year per game (about ±3 pp per quarter).
  *Done:* 15,577 games sampled across 52 quarters (`stp track history-sample`, seeded), fetched by
  the backfill workflow (`stp track history`, round-robin across quarters so partial runs stay
  balanced) into `history/reviews.csv`. Windows are calendar months (launch month + next; first 12
  months), because older histograms are monthly. `stp track history-summary` prints the table.
- [x] **P3.4 Launch-day data in the tracker**: record the P3.2 signals when a game is first tracked
  (genuinely at launch), plus weekly release-cohort metrics: share with 0 and with under 10 reviews
  at days 7 and 30. Accumulates from 2026-12-18 (30 days after tracking began).
  *Done:* the tracker's daily GetItems already returns full pages (P3.2), so each tracked game's
  page is saved once to `pages/<week>.csv` with no extra requests (games tracked before this get
  theirs on the next run, with `days_after_release`). Cohorts use the daily snapshots rather than
  the 21-day histograms, so day-30 figures already exist for releases from 2026-10-19; shown on New
  Releases once 90% of a week's games reach the day. Launch pages also fill in developer and
  page details for tracker-only rows on Unnoticed Releases.

### B. Analysis
- [x] **P3.5 The trend**: per release month, releases, share unnoticed at a fixed age (P3.3, then
  P3.4 going forward), share poorly received, and share with several low-effort signals. Check that
  the signals actually predict fewer reviews or lower scores before using them; split the trend by
  prolific developers and clone groups vs everyone else to see where any rise comes from. State the
  removed-games bias.
  *Part done (2026-12-01):* `unnoticed/quality.json` and a "Signals & trends" tab. Five page signals
  stack (19% unnoticed with none, 72% with all five); adjusted gaps: no achievements +18 pts, one
  language +17, no links +10, minimum screenshots +10, free to play -36. Low-effort pages peaked in
  2018 (48% of releases) and fell to 29% in 2025, and ~90% of unnoticed games come from neither
  clone groups nor prolific developers.
  *Done (2026-12-09):* the same-age trend (`unnoticed/trend.json`, weighted by releases per month,
  90% intervals) **overturned the first reading that the unnoticed share keeps rising**: that was an
  artifact of comparing today's totals. In their first year, 16% of 2014's games had under 10
  reviews, 52% of 2018's, and about 50% every year since (+0.1 points a year, -0.3 to +0.6).
  October 2026 stands out: 33% had no reviews after two months vs 18% a year earlier (+8 to +22),
  as releases surged. The backfill workflow now adds 200 games per finished month and re-measures
  each game when a window passes, so this keeps updating.
- [x] **P3.6 Genres**: per tag and release year, the share of games with fewer than 10 reviews,
  with game counts and intervals (tags with at least ~30 games that year). Comparing tags *within*
  a year is fair even with today's totals, since those games are the same age; comparing years uses
  the fixed-age data where the sample allows. Also by each game's most-voted tag.
  *Done:* `unnoticed/genres.json` (games and games under 10 reviews per tag and year, by any top-10
  tag and by main tag), shown in a "By genre" tab on Unnoticed Releases: a ranked table with 90%
  Wilson intervals and the gap to the year's average, plus each tag's trend against all games.
  Caveat on the page: player-added tags (Wholesome, Roguelike Deckbuilder) lean toward played games.

### C. Site
- [x] **P3.7 "Unnoticed releases" list**: pick a month and see every game released that month that,
  as of the last check, has fewer than 10 reviews (including zero). Columns: name (linked to
  Steam), release date, reviews, % positive, price, top tags, developer, store-page signals, and when
  it was last checked; sortable and filterable (tag, price, free, has trailer, languages) with a
  name search, and a CSV download for your own review. Data: the monthly dataset for all years,
  overlaid with the tracker's daily snapshots for the last 365 days so recent months are current.
  About 60k rows in all: one Parquet file queried with DuckDB in the browser.
  *Done differently:* one JSON file per month instead (the largest is ~210 KB gzipped, no DuckDB
  needed), written by `stp export` and updated at every deploy by `stp track unnoticed` with the
  tracker's latest counts. On the site at `#/unnoticed`, linked from New Releases.
- [x] **P3.8 Charts and write-up**: on the New Releases page (or its own page), the monthly trend,
  a genre × year heatmap of the share with under 10 reviews, and the composition split; a Findings
  entry; and a note in the write-up once the data supports a conclusion.
  *Done (2026-12-11):* trend and composition charts on Unnoticed Releases (P3.5); a genre × year
  heatmap coloured by each cell's gap to its year's average (fair across years); Findings #9; a
  write-up section ("Is Steam filling up with games nobody plays?", including the age trap); and an
  "Unnoticed games" section on the Methodology page.

Order: P3.1 and P3.2 first (they feed everything and need ~30 min of fetching), then P3.7 (useful on
its own straight away), P3.3, P3.6, P3.5, P3.4, P3.8.
