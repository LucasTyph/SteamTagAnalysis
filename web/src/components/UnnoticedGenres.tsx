import * as Plot from "@observablehq/plot";
import { useEffect, useMemo, useRef, useState } from "react";
import { type UnnoticedGenres, loadUnnoticedGenres, rankGenres, wilson } from "../data/unnoticed";
import { SERIES_COLORS } from "../lib/colors";
import { fmtInt, fmtPp } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { ErrorNote, Loading } from "./Loading";

const MIN_GAMES = 30;
const SHOWN = 25;

export function GenresView() {
  const doc = useAsync(loadUnnoticedGenres, []);
  if (doc.error) return <ErrorNote error={doc.error} />;
  if (!doc.data) return <Loading label="Loading genres…" />;
  return <Genres doc={doc.data} />;
}

function Genres({ doc }: { doc: UnnoticedGenres }) {
  // Default to the last complete year: the current one includes games only days old.
  const asOfYear = Number((doc.as_of ?? "").slice(0, 4)) || doc.years.at(-1)!;
  const [year, setYear] = useState(doc.years.includes(asOfYear - 1) ? asOfYear - 1 : doc.years.at(-1)!);
  const [kind, setKind] = useState<"any" | "main">("any");
  const [order, setOrder] = useState<"high" | "low">("high");
  const [showAll, setShowAll] = useState(false);
  const ranked = useMemo(() => rankGenres(doc, kind, year, MIN_GAMES), [doc, kind, year]);
  const rows = order === "high" ? ranked.rows : [...ranked.rows].reverse();
  const [picked, setPicked] = useState<string | null>(null);
  const tag = picked && doc[kind][picked] ? picked : ranked.rows[0]?.tag ?? null;

  return (
    <div>
      <p className="muted">
        Share of each genre&apos;s games, by release year, that have fewer than {doc.threshold} reviews today. Within a
        year the games are the same age, so genres compare fairly; across years they don&apos;t, since older games have
        had longer to collect reviews.
      </p>
      <div className="filters unnoticed-months">
        <label>
          Release year
          <select value={year} onChange={(e) => setYear(Number(e.target.value))}>
            {[...doc.years].reverse().map((y) => (
              <option key={y} value={y}>
                {y}
                {y === asOfYear ? " (so far)" : ""}
              </option>
            ))}
          </select>
        </label>
        <div className="segmented" role="tablist" aria-label="Which tags count">
          <button type="button" role="tab" aria-selected={kind === "any"} onClick={() => setKind("any")}>
            Any top-10 tag
          </button>
          <button type="button" role="tab" aria-selected={kind === "main"} onClick={() => setKind("main")}>
            Main tag only
          </button>
        </div>
        <div className="segmented" role="tablist" aria-label="Order">
          <button type="button" role="tab" aria-selected={order === "high"} onClick={() => setOrder("high")}>
            Most unnoticed
          </button>
          <button type="button" role="tab" aria-selected={order === "low"} onClick={() => setOrder("low")}>
            Least unnoticed
          </button>
        </div>
      </div>
      {year === asOfYear && (
        <p className="note warn">
          {year} isn&apos;t over: its latest games are days old, so its shares are high across the board.
        </p>
      )}

      <div className="two-col genre-layout">
        <div className="panel">
          <p className="unnoticed-summary">
            {ranked.overall == null ? null : (
              <>
                <strong>{ranked.overall.toFixed(0)}%</strong> of all games released in {year} have fewer than{" "}
                {doc.threshold} reviews. {fmtInt(ranked.rows.length)} genres had at least {MIN_GAMES} games.
              </>
            )}
          </p>
          <div className="table-wrap">
            <table className="genre-table">
              <thead>
                <tr>
                  <th>Genre</th>
                  <th className="num">Games</th>
                  <th>Under {doc.threshold} reviews (90% interval)</th>
                  <th className="num">vs all</th>
                </tr>
              </thead>
              <tbody>
                {(showAll ? rows : rows.slice(0, SHOWN)).map((r) => (
                  <tr key={r.tag} className={r.tag === tag ? "selected" : undefined}>
                    <td>
                      <button type="button" className="link" onClick={() => setPicked(r.tag)}>
                        {r.tag}
                      </button>
                    </td>
                    <td className="num">{fmtInt(r.games)}</td>
                    <td>
                      <ShareBar share={r.share} low={r.low} high={r.high} overall={ranked.overall} />
                    </td>
                    <td className={`num tone-${r.diff > 5 ? "negative" : r.diff < -5 ? "positive" : "neutral"}`}>
                      {fmtPp(r.diff, 0)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {rows.length > SHOWN && (
            <p className="more">
              <button type="button" className="link" onClick={() => setShowAll(!showAll)}>
                {showAll ? "Show fewer" : `Show all ${rows.length}`}
              </button>
            </p>
          )}
        </div>
        {tag && <GenreTrend doc={doc} kind={kind} tag={tag} />}
      </div>
      <p className="muted small">
        Tags are player-voted, and players add descriptive tags (like <em>Wholesome</em> or{" "}
        <em>Roguelike Deckbuilder</em>) mostly to games they played, so those tags lean toward games that got noticed.
        &ldquo;Main tag only&rdquo; is less affected: a game&apos;s most-voted tag is usually its genre. Review counts are
        from the monthly data refresh.
      </p>
    </div>
  );
}

function ShareBar({ share, low, high, overall }: { share: number; low: number; high: number; overall: number | null }) {
  const w = 160;
  const x = (v: number) => (v / 100) * w;
  return (
    <span className="share-bar">
      <svg width={w} height={14} role="img" aria-label={`${share.toFixed(0)}%, interval ${low.toFixed(0)} to ${high.toFixed(0)}%`}>
        <rect x={0} y={4} width={w} height={6} rx={3} className="track" />
        <rect x={0} y={4} width={x(share)} height={6} rx={3} className="fill" />
        <line x1={x(low)} x2={x(high)} y1={7} y2={7} className="ci" />
        {overall != null && <line x1={x(overall)} x2={x(overall)} y1={0} y2={14} className="avg" />}
      </svg>
      <span className="share-value">{share.toFixed(0)}%</span>
    </span>
  );
}

function GenreTrend({ doc, kind, tag }: { doc: UnnoticedGenres; kind: "any" | "main"; tag: string }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const rows = doc.years.flatMap((year, i) => {
      const out = [];
      const c = doc[kind][tag][i];
      if (c && c[0] >= MIN_GAMES) {
        const [low, high] = wilson(c[0], c[1]);
        out.push({ year, series: tag, pct: (100 * c[1]) / c[0], low, high, n: c[0] });
      }
      const o = doc.overall[i];
      if (o && o[0]) out.push({ year, series: "All games", pct: (100 * o[1]) / o[0], low: NaN, high: NaN, n: o[0] });
      return out;
    });
    const mine = rows.filter((r) => r.series === tag);
    const chart = Plot.plot({
      width: el.clientWidth || 420,
      height: 260,
      marginLeft: 40,
      x: { label: null, tickFormat: "d", ticks: 6 },
      y: { domain: [0, 100], label: `↑ % under ${doc.threshold} reviews`, grid: true },
      color: { domain: [tag, "All games"], range: [SERIES_COLORS[0], "currentColor"], legend: true },
      marks: [
        Plot.areaY(mine, { x: "year", y1: "low", y2: "high", fill: SERIES_COLORS[0], fillOpacity: 0.15 }),
        Plot.line(rows, { x: "year", y: "pct", stroke: "series", strokeWidth: 2, strokeOpacity: 0.9 }),
        Plot.dot(rows, { x: "year", y: "pct", fill: "series", r: 3 }),
        Plot.tip(
          rows,
          Plot.pointer({
            x: "year",
            y: "pct",
            title: (r) => `${r.series}, ${r.year}\n${r.pct.toFixed(0)}% under ${doc.threshold} reviews\n${fmtInt(r.n)} games`,
          }),
        ),
      ],
      style: { background: "transparent", fontSize: "12px" },
    });
    el.replaceChildren(chart);
    return () => chart.remove();
  }, [doc, kind, tag]);

  return (
    <div className="panel">
      <h2>{tag} by release year</h2>
      <div className="plot" ref={ref} />
      <p className="muted small">
        Years with fewer than {MIN_GAMES} {tag} games are left out. Every line rises toward recent years partly because
        newer games have had less time; compare {tag} with all games rather than with its own past.
      </p>
    </div>
  );
}
