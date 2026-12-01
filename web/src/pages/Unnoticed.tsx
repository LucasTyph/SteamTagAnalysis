import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ErrorNote, Loading } from "../components/Loading";
import { GenresView } from "../components/UnnoticedGenres";
import { QualityView } from "../components/UnnoticedQuality";
import {
  DEFAULT_UNNOTICED_FILTERS,
  type SortKey,
  type UnnoticedFilters,
  type UnnoticedGame,
  type UnnoticedIndex,
  filterGames,
  loadUnnoticedIndex,
  loadUnnoticedMonth,
  sortGames,
  toCsv,
} from "../data/unnoticed";
import { fmtInt, steamUrl } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { usePageMeta } from "../lib/pageMeta";

const PAGE = 100;

const monthName = (ym: string) =>
  new Date(`${ym}-01T00:00:00Z`).toLocaleDateString("en-US", { month: "long", year: "numeric", timeZone: "UTC" });
const fmtDay = (d: string | null) =>
  d ? new Date(`${d}T00:00:00Z`).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" }) : "–";

export function Unnoticed() {
  usePageMeta(
    "Unnoticed Releases",
    "Every Steam game released in a given month that still has fewer than 10 reviews, with its store-page details.",
  );
  const index = useAsync(loadUnnoticedIndex, []);
  const [params, setParams] = useSearchParams();
  const view = params.get("view");
  const genres = view === "genres";
  const signals = view === "signals";
  return (
    <section className="page">
      <header className="page-header">
        <h1>Unnoticed Releases</h1>
        <p className="lede">
          Every Steam game released in a month that, as of the last check, has fewer than{" "}
          {index.data?.threshold ?? 10} reviews. Reviews are checked daily for games from the last 12 months (by the{" "}
          <Link to="/releases">release tracker</Link>) and monthly before that.
        </p>
      </header>
      <div className="segmented page-tabs" role="tablist" aria-label="View">
        <button type="button" role="tab" aria-selected={!genres && !signals} onClick={() => setParams({})}>
          By month
        </button>
        <button type="button" role="tab" aria-selected={genres} onClick={() => setParams({ view: "genres" })}>
          By genre
        </button>
        <button type="button" role="tab" aria-selected={signals} onClick={() => setParams({ view: "signals" })}>
          Signals &amp; trends
        </button>
      </div>
      {signals ? (
        <QualityView />
      ) : genres ? (
        <GenresView />
      ) : (
        <>
          {index.error && <ErrorNote error={index.error} />}
          {!index.data && !index.error && <Loading label="Loading months…" />}
          {index.data && <MonthBrowser index={index.data} />}
        </>
      )}
    </section>
  );
}

function defaultMonth(index: UnnoticedIndex): string {
  // The last complete month: the current one is still filling up.
  const months = index.months.map((m) => m[0]);
  const current = (index.last_checked ?? "").slice(0, 7);
  const done = months.filter((m) => m < current);
  return done.at(-1) ?? months.at(-1) ?? "";
}

function MonthBrowser({ index }: { index: UnnoticedIndex }) {
  const [params, setParams] = useSearchParams();
  const months = index.months.map((m) => m[0]);
  const month = months.includes(params.get("month") ?? "") ? params.get("month")! : defaultMonth(index);
  const pos = months.indexOf(month);
  const go = (m: string) => setParams(m === defaultMonth(index) ? {} : { month: m });
  const years = useMemo(() => [...new Set(months.map((m) => m.slice(0, 4)))].reverse(), [months]);

  return (
    <div>
      <div className="filters unnoticed-months">
        <button type="button" className="button" disabled={pos <= 0} onClick={() => go(months[pos - 1])}>
          ← Earlier
        </button>
        <label>
          Month
          <select value={month} onChange={(e) => go(e.target.value)}>
            {years.map((y) => (
              <optgroup key={y} label={y}>
                {months
                  .filter((m) => m.startsWith(y))
                  .reverse()
                  .map((m) => (
                    <option key={m} value={m}>
                      {monthName(m)}
                    </option>
                  ))}
              </optgroup>
            ))}
          </select>
        </label>
        <button
          type="button"
          className="button"
          disabled={pos >= months.length - 1}
          onClick={() => go(months[pos + 1])}
        >
          Later →
        </button>
      </div>
      <MonthView key={month} month={month} threshold={index.threshold} />
    </div>
  );
}

const COLUMNS: { key: SortKey | null; label: string; num?: boolean; title?: string }[] = [
  { key: "name", label: "Game" },
  { key: "release", label: "Released" },
  { key: "reviews", label: "Reviews", num: true },
  { key: "pct", label: "Positive", num: true },
  { key: "price", label: "Price", num: true },
  { key: null, label: "Tags" },
  { key: null, label: "Developer" },
  { key: "screenshots", label: "Shots", num: true, title: "Screenshots on the store page" },
  { key: "trailers", label: "Trailers", num: true },
  { key: "languages", label: "Lang.", num: true, title: "Supported languages" },
  { key: "desc_words", label: "Words", num: true, title: "Words in the store description" },
];

function MonthView({ month, threshold }: { month: string; threshold: number }) {
  const data = useAsync(() => loadUnnoticedMonth(month), [month]);
  const [filters, setFilters] = useState<UnnoticedFilters>(DEFAULT_UNNOTICED_FILTERS);
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>({ key: "release", desc: false });
  const [shown, setShown] = useState(PAGE);
  const games = data.data?.games ?? [];
  const filtered = useMemo(() => filterGames(games, filters), [games, filters]);
  const sorted = useMemo(() => sortGames(filtered, sort.key, sort.desc), [filtered, sort]);
  const tagCounts = useMemo(() => {
    const n = new Map<string, number>();
    for (const g of games) for (const t of g.tags) n.set(t, (n.get(t) ?? 0) + 1);
    return [...n].sort((a, b) => b[1] - a[1]);
  }, [games]);
  const adult = useMemo(() => games.filter((g) => g.adult).length, [games]);

  if (data.error) return <ErrorNote error={data.error} />;
  if (!data.data) return <Loading label="Loading the month…" />;
  const { released } = data.data;
  const set = <K extends keyof UnnoticedFilters>(k: K, v: UnnoticedFilters[K]) => {
    setFilters({ ...filters, [k]: v });
    setShown(PAGE);
  };
  const sortBy = (key: SortKey) =>
    setSort((s) => ({ key, desc: s.key === key ? !s.desc : key !== "name" && key !== "release" }));
  const download = () => {
    const url = URL.createObjectURL(new Blob([toCsv(sorted)], { type: "text/csv;charset=utf-8" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: `unnoticed-${month}.csv` });
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div>
      <p className="unnoticed-summary">
        <strong>{fmtInt(games.length)}</strong> of {fmtInt(released)} games released in {monthName(month)} (
        {released ? Math.round((100 * games.length) / released) : 0}%) have fewer than {threshold} reviews.
        {filtered.length !== games.length && <> Showing {fmtInt(filtered.length)} with these filters.</>}
      </p>

      <div className="panel">
        <div className="filters">
          <label>
            Search
            <input
              type="search"
              value={filters.search}
              placeholder="Game or developer"
              onChange={(e) => set("search", e.target.value)}
            />
          </label>
          <label>
            Tag
            <select value={filters.tag ?? ""} onChange={(e) => set("tag", e.target.value || null)}>
              <option value="">any</option>
              {tagCounts.map(([t, n]) => (
                <option key={t} value={t}>
                  {t} ({n})
                </option>
              ))}
            </select>
          </label>
          <label>
            Price
            <select value={filters.price} onChange={(e) => set("price", e.target.value as UnnoticedFilters["price"])}>
              <option value="any">any</option>
              <option value="paid">paid</option>
              <option value="free">free</option>
            </select>
          </label>
          <label>
            <input type="checkbox" checked={filters.zeroOnly} onChange={(e) => set("zeroOnly", e.target.checked)} />
            No reviews at all
          </label>
          <label>
            <input type="checkbox" checked={filters.noTrailer} onChange={(e) => set("noTrailer", e.target.checked)} />
            No trailer
          </label>
          <label title="Developers grouped with look-alike accounts (clone operations)">
            <input
              type="checkbox"
              checked={filters.groupedOnly}
              onChange={(e) => set("groupedOnly", e.target.checked)}
            />
            Clone groups only
          </label>
          <label>
            <input type="checkbox" checked={filters.hideAdult} onChange={(e) => set("hideAdult", e.target.checked)} />
            Hide adult games ({fmtInt(adult)})
          </label>
          <button type="button" className="button steam-button" onClick={download} disabled={!sorted.length}>
            Download CSV ({fmtInt(sorted.length)})
          </button>
        </div>

        <div className="table-wrap">
          <table className="unnoticed-table">
            <thead>
              <tr>
                {COLUMNS.map((c) => (
                  <th
                    key={c.label}
                    className={c.num ? "num" : undefined}
                    title={c.title}
                    aria-sort={c.key && sort.key === c.key ? (sort.desc ? "descending" : "ascending") : undefined}
                  >
                    {c.key ? (
                      <button type="button" className="sort" onClick={() => sortBy(c.key!)}>
                        {c.label}
                        {sort.key === c.key ? (sort.desc ? " ↓" : " ↑") : ""}
                      </button>
                    ) : (
                      c.label
                    )}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {sorted.slice(0, shown).map((g) => (
                <Row key={g.appid} g={g} />
              ))}
            </tbody>
          </table>
        </div>
        {sorted.length === 0 && <p className="muted">No games match these filters.</p>}
        {sorted.length > shown && (
          <p className="more">
            <button type="button" className="link" onClick={() => setShown(shown + PAGE)}>
              Show {fmtInt(Math.min(PAGE, sorted.length - shown))} more of {fmtInt(sorted.length - shown)}
            </button>
          </p>
        )}
        <p className="muted small">
          Store-page columns describe the page today, not at launch. Games shown without a developer were released
          after the last monthly data refresh, or Steam no longer returns them; the release tracker supplies their
          name, date and tags.
        </p>
      </div>
    </div>
  );
}

function Row({ g }: { g: UnnoticedGame }) {
  const num = (v: number | null) => (v == null ? "–" : fmtInt(v));
  return (
    <tr>
      <td className="wrap">
        <a href={steamUrl(g.appid)} target="_blank" rel="noreferrer">
          {g.name}
        </a>
        {g.ea && <span className="badge">EA</span>}
        {g.adult && <span className="badge">18+</span>}
      </td>
      <td>{fmtDay(g.release)}</td>
      <td className="num" title={g.checked ? `as of ${fmtDay(g.checked)}` : undefined}>
        {fmtInt(g.reviews)}
      </td>
      <td className="num">{g.pct == null ? "–" : `${g.pct}%`}</td>
      <td className="num">{g.free ? "Free" : g.price == null ? "–" : `$${g.price.toFixed(2)}`}</td>
      <td className="wrap muted">{g.tags.join(", ")}</td>
      <td className="wrap">
        {g.developer ?? <span className="muted">–</span>}
        {g.group > 1 && (
          <span className="badge warn" title={`Grouped with ${g.group - 1} look-alike developer accounts`}>
            group of {g.group}
          </span>
        )}
      </td>
      <td className="num">{num(g.screenshots)}</td>
      <td className="num">{num(g.trailers)}</td>
      <td className="num">{num(g.languages)}</td>
      <td className="num">{num(g.desc_words)}</td>
    </tr>
  );
}
