import * as Plot from "@observablehq/plot";
import { useEffect, useRef } from "react";
import { type UnnoticedQuality, loadUnnoticedQuality } from "../data/unnoticed";
import { SERIES_COLORS } from "../lib/colors";
import { fmtInt, fmtPct, fmtPp } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { BarList } from "./BarList";
import { ErrorNote, Loading } from "./Loading";

export function QualityView() {
  const doc = useAsync(loadUnnoticedQuality, []);
  if (doc.error) return <ErrorNote error={doc.error} />;
  if (!doc.data) return <Loading label="Loading…" />;
  return <Quality q={doc.data} />;
}

const tone = (pp: number | null, worse = 3) =>
  pp == null ? "neutral" : pp > worse ? "negative" : pp < -worse ? "positive" : "neutral";

function Quality({ q }: { q: UnnoticedQuality }) {
  const v = q.validation;
  const effortLabels = q.signals.filter((s) => s.effort).map((s) => s.label.toLowerCase());
  const latest = q.years.filter((y) => y.year < Number((q.as_of ?? "").slice(0, 4))).at(-1) ?? q.years.at(-1)!;
  const peak = q.years.reduce((a, b) => ((b.effort_3plus ?? 0) > (a.effort_3plus ?? 0) ? b : a));

  return (
    <div>
      <p className="muted">
        Are unnoticed games low-effort, and is low effort what&apos;s growing? Signals come from each game&apos;s store
        page; <em>unnoticed</em> means fewer than {q.unnoticed_below} reviews, <em>poorly received</em> under{" "}
        {q.poor_below}% positive (among games with {q.unnoticed_below}+ reviews). Signal tests use the{" "}
        {fmtInt(v.games)} games released from {v.from_year} that are at least a year old.
      </p>

      <div className="panel">
        <h2>The more corners a page cuts, the likelier the game goes unnoticed</h2>
        <p className="muted small">
          Games by how many of these five a store page shows: {effortLabels.join(", ")}.
        </p>
        <BarList
          rows={q.effort.map((e) => ({
            key: e.lacking,
            label: e.lacking === 0 ? "None of the five" : `${e.lacking} of 5`,
            value: e.unnoticed ?? 0,
            note: `${fmtPct(e.share, 0)} of games · ${fmtPct(e.poor, 0)} of rated ones poorly received`,
          }))}
        />
      </div>

      <div className="panel">
        <h2>Each signal on its own</h2>
        <p className="muted small">
          Gap: the share with the signal minus the share without it, compared within each release year. Adjusted: the
          same gap from a logistic regression that holds the other signals, the year, price band and early access
          equal, so overlapping signals aren&apos;t counted twice.
        </p>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Signal</th>
                <th className="num">Of games</th>
                <th className="num">Unnoticed: with / without</th>
                <th className="num">Gap</th>
                <th className="num">Adjusted</th>
                <th className="num">Poorly received: with / without</th>
                <th className="num">Adjusted</th>
              </tr>
            </thead>
            <tbody>
              {q.signals.map((s) => (
                <tr key={s.key}>
                  <td className="wrap">{s.label}</td>
                  <td className="num">{fmtPct(s.share, 0)}</td>
                  <td className="num">
                    {fmtPct(s.unnoticed_with, 0)} / {fmtPct(s.unnoticed_without, 0)}
                  </td>
                  <td className={`num tone-${tone(s.unnoticed_gap)}`}>{fmtPp(s.unnoticed_gap, 0)}</td>
                  <td className={`num tone-${tone(s.unnoticed_adjusted)}`}>{fmtPp(s.unnoticed_adjusted, 0)}</td>
                  <td className="num">
                    {fmtPct(s.poor_with, 0)} / {fmtPct(s.poor_without, 0)}
                  </td>
                  <td className={`num tone-${tone(s.poor_adjusted, 2)}`}>{fmtPp(s.poor_adjusted, 0)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="panel">
        <h2>More games go unnoticed, but low-effort pages are getting rarer</h2>
        <p className="muted small">
          Pages with three or more of the five signals peaked at {fmtPct(peak.effort_3plus, 0)} of {peak.year}&apos;s
          releases and were {fmtPct(latest.effort_3plus, 0)} in {latest.year}, while the share of games that went
          unnoticed kept rising. Recent years&apos; unnoticed shares are inflated because those games have had less
          time; the fixed-age comparison will replace this line once the history sample is complete.
        </p>
        <TrendChart q={q} />
      </div>

      <div className="panel">
        <h2>Who releases the unnoticed games?</h2>
        <p className="muted small">
          Share of each year&apos;s unnoticed games from developers in clone groups, prolific developers (10+ releases
          that year) and everyone else.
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
              </tr>
            </thead>
            <tbody>
              {[...q.years].reverse().map((y) => (
                <tr key={y.year}>
                  <td>{y.year}</td>
                  <td className="num">{fmtInt(y.releases)}</td>
                  <td className="num">{fmtPct(y.unnoticed, 0)}</td>
                  <td className="num">{fmtPct(y.groups.clone_group.share_of_unnoticed, 0)}</td>
                  <td className="num">{fmtPct(y.groups.prolific.share_of_unnoticed, 0)}</td>
                  <td className="num">{fmtPct(y.groups.other.share_of_unnoticed, 0)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <p className="muted small">
        These are store pages as they are today, not at launch: games that took off may have added languages,
        achievements or links since, which makes the gaps look larger than they were at release. The tracker now saves
        each new release&apos;s page on launch day, which will allow a cleaner test. Games removed from Steam are
        missing, which makes older years look cleaner.
      </p>
    </div>
  );
}

function TrendChart({ q }: { q: UnnoticedQuality }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const series = [
      { key: "unnoticed", name: `Unnoticed (under ${q.unnoticed_below} reviews today)` },
      { key: "effort_3plus", name: "Low-effort page (3+ of 5 signals)" },
    ] as const;
    const rows = q.years.flatMap((y) =>
      series.map((s) => ({ year: y.year, series: s.name, pct: y[s.key] ?? NaN, releases: y.releases })),
    );
    const chart = Plot.plot({
      width: el.clientWidth || 600,
      height: 260,
      marginLeft: 40,
      x: { label: "Release year →", tickFormat: "d" },
      y: { domain: [0, 100], label: "↑ % of releases", grid: true },
      color: { domain: series.map((s) => s.name), range: SERIES_COLORS, legend: true },
      marks: [
        Plot.line(rows, { x: "year", y: "pct", stroke: "series", strokeWidth: 2 }),
        Plot.dot(rows, { x: "year", y: "pct", fill: "series", r: 3 }),
        Plot.tip(
          rows,
          Plot.pointer({
            x: "year",
            y: "pct",
            title: (r) => `${r.year}: ${r.pct.toFixed(0)}% ${r.series.split(" (")[0].toLowerCase()}\n${fmtInt(r.releases)} releases`,
          }),
        ),
      ],
      style: { background: "transparent", fontSize: "12px" },
    });
    el.replaceChildren(chart);
    return () => chart.remove();
  }, [q]);
  return <div className="plot" ref={ref} role="img" aria-label="Unnoticed share and low-effort page share by release year" />;
}
