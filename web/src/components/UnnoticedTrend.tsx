import * as Plot from "@observablehq/plot";
import { useEffect, useRef } from "react";
import {
  type Share,
  type UnnoticedQuality,
  type UnnoticedTrend,
  describeMonths,
  trendDirection,
} from "../data/unnoticed";
import { SERIES_COLORS } from "../lib/colors";
import { fmtInt, fmtPct, fmtPp } from "../lib/format";

interface Point {
  x: Date;
  label: string;
  series: string;
  pct: number;
  low: number;
  high: number;
  note: string;
}

/** Lines with 90% bands; points without an interval draw as a plain line. */
export function ShareChart({ points, names, label }: { points: Point[]; names: string[]; label: string }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const chart = Plot.plot({
      width: el.clientWidth || 600,
      height: 260,
      marginLeft: 40,
      x: { type: "utc", label: null },
      y: { domain: [0, 100], label: "↑ % of games", grid: true },
      color: { domain: names, range: SERIES_COLORS, legend: true },
      marks: [
        Plot.areaY(points, { x: "x", y1: "low", y2: "high", fill: "series", z: "series", fillOpacity: 0.15 }),
        Plot.line(points, { x: "x", y: "pct", stroke: "series", strokeWidth: 2 }),
        Plot.dot(points, { x: "x", y: "pct", fill: "series", r: 3 }),
        Plot.tip(
          points,
          Plot.pointer({
            x: "x",
            y: "pct",
            title: (p: Point) => `${p.label}: ${p.pct.toFixed(0)}%\n${p.series}\n${p.note}`,
          }),
        ),
      ],
      style: { background: "transparent", fontSize: "12px" },
    });
    el.replaceChildren(chart);
    return () => chart.remove();
  }, [points, names]);
  return <div className="plot" ref={ref} role="img" aria-label={label} />;
}

const range = (s: Share) => `90% interval ${s[1].toFixed(0)}–${s[2].toFixed(0)}%`;

export const FIRST_YEAR = "Unnoticed in its first year";
const LOW_EFFORT = "Low-effort page (3+ of 5 signals)";
const EARLY_UNDER = "Under 10 reviews";
const EARLY_ZERO = "No reviews at all";
const YEAR_NAMES = [FIRST_YEAR, LOW_EFFORT];
const EARLY_NAMES = [EARLY_UNDER, EARLY_ZERO];

/** The first-year unnoticed share per release year, as chart points. */
export function firstYearPoints(t: UnnoticedTrend): Point[] {
  return t.years.map((y) => ({
    x: new Date(Date.UTC(y.year, 0)),
    label: String(y.year),
    series: FIRST_YEAR,
    pct: y.under[0],
    low: y.under[1],
    high: y.under[2],
    note: `${range(y.under)} · ${fmtInt(y.sampled)} games sampled`,
  }));
}

export function TrendPanels({ t, q }: { t: UnnoticedTrend; q: UnnoticedQuality }) {
  const first = t.years[0];
  const last = t.years.at(-1);
  const p = t.plateau;
  const start = p && t.years.find((y) => y.year === p.from);
  const effort = q.years.filter((y) => last && y.year <= last.year && y.effort_3plus != null);
  const peak = effort.reduce((a, b) => (b.effort_3plus! > a.effort_3plus! ? b : a), effort[0]);
  const latest = effort.at(-1);
  const r = t.recent;
  if (!first || !last) return null;

  const yearly: Point[] = [
    ...firstYearPoints(t),
    ...effort.map((y) => ({
      x: new Date(Date.UTC(y.year, 0)),
      label: String(y.year),
      series: LOW_EFFORT,
      pct: y.effort_3plus!,
      low: y.effort_3plus!,
      high: y.effort_3plus!,
      note: `${fmtInt(y.releases)} releases`,
    })),
  ];
  const early: Point[] = t.quarters.flatMap((k) => {
    const x = new Date(Date.UTC(Number(k.quarter.slice(0, 4)), (Number(k.quarter.slice(-1)) - 1) * 3));
    const series: [string, Share][] = [
      [EARLY_UNDER, k.early_under],
      [EARLY_ZERO, k.early_zero],
    ];
    return series.map(([name, s]) => ({
      x,
      label: describeMonths(k.months),
      series: name,
      pct: s[0],
      low: s[1],
      high: s[2],
      note: `${range(s)} · ${fmtInt(k.sampled)} games sampled`,
    }));
  });

  return (
    <>
      <div className="panel">
        <h2>
          {p && trendDirection(p) === "flat"
            ? `About ${p.mean.toFixed(0)}% of new games have gone unnoticed every year since ${p.from}`
            : "How many new games go unnoticed"}
        </h2>
        <p className="muted small">
          The share with fewer than {t.unnoticed_below} reviews in their first 12 months, so every year is compared at
          the same age. From a random sample of {fmtInt(t.sample)} games.
        </p>
        <ShareChart points={yearly} names={YEAR_NAMES} label="Share of games unnoticed in their first year" />
        <p>
          The share rose from {fmtPct(first.under[0], 0)} of {first.year}&apos;s games
          {start && ` to ${fmtPct(start.under[0], 0)} of ${start.year}'s`}.{" "}
          {p && (
            <>
              From {p.from} to {p.to} it{" "}
              {trendDirection(p) === "flat"
                ? "shows no clear trend"
                : trendDirection(p) === "up"
                  ? "kept rising"
                  : "fell"}{" "}
              ({fmtPp(p.slope)} a year, 90% interval {fmtPp(p.low)} to {fmtPp(p.high)}).{" "}
            </>
          )}
          {peak && latest && (
            <>
              Low-effort pages became rarer: {fmtPct(peak.effort_3plus, 0)} of {peak.year}&apos;s games and{" "}
              {fmtPct(latest.effort_3plus, 0)} of {latest.year}&apos;s.
            </>
          )}
        </p>
        <p className="muted small">
          Games removed from Steam can&apos;t be sampled. That makes older years look better than they were, so part of
          the early rise may not be real.
        </p>
      </div>

      <div className="panel">
        <h2>The newest games, two months after launch</h2>
        <p className="muted small">
          Reviews in the launch month and the month after, by release quarter. This shows changes sooner than the
          first-year measure.
        </p>
        <ShareChart points={early} names={EARLY_NAMES} label="Share of games with few reviews two months after launch" />
        {r && (
          <p>
            Of the sampled games released in {describeMonths(r.months)}, {fmtPct(r.zero.now, 0)} had no reviews after
            two months, against {fmtPct(r.zero.before, 0)} a year earlier (a difference of {fmtPp(r.zero.diff[0], 0)},
            90% interval {fmtPp(r.zero.diff[1], 0)} to {fmtPp(r.zero.diff[2], 0)}).{" "}
            {r.zero.diff[1] > 0
              ? "That is a clear rise, but some of it may fade: Steam removes some bad games over time, and the newest ones are still there."
              : r.zero.diff[2] < 0
                ? "That is a clear fall."
                : "That is within what chance could explain."}
          </p>
        )}
      </div>

      <div className="panel">
        <h2>Who releases the unnoticed games?</h2>
        <p className="muted small">
          Games unnoticed in their first year, split by who made them: developers in clone groups, prolific developers
          (10+ releases that year) and everyone else. <em>Poorly received</em> is the share under {t.poor_below}%
          positive among games that got {t.unnoticed_below}+ reviews in that year.
        </p>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Released</th>
                <th className="num">Games</th>
                <th className="num">Unnoticed</th>
                <th className="num">From clone groups</th>
                <th className="num">From prolific developers</th>
                <th className="num">From everyone else</th>
                <th className="num">Poorly received</th>
              </tr>
            </thead>
            <tbody>
              {[...t.years].reverse().map((y) => (
                <tr key={y.year}>
                  <td>{y.year}</td>
                  <td className="num">{fmtInt(y.released)}</td>
                  <td className="num" title={range(y.under)}>
                    {fmtPct(y.under[0], 0)}
                  </td>
                  <td className="num">{fmtPct(y.from.clone?.[0], 0)}</td>
                  <td className="num">{fmtPct(y.from.prolific?.[0], 0)}</td>
                  <td className="num">{fmtPct(y.from.other?.[0], 0)}</td>
                  <td className="num" title={y.poor ? range(y.poor) : undefined}>
                    {fmtPct(y.poor?.[0], 0)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
