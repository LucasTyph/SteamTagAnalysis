import { type UnnoticedQuality, type UnnoticedTrend, loadUnnoticedQuality, loadUnnoticedTrend } from "../data/unnoticed";
import { fmtInt, fmtPct, fmtPp } from "../lib/format";
import { useAsync } from "../lib/hooks";
import { BarList } from "./BarList";
import { ErrorNote, Loading } from "./Loading";
import { TrendPanels } from "./UnnoticedTrend";

export function QualityView() {
  const doc = useAsync(loadUnnoticedQuality, []);
  const trend = useAsync(loadUnnoticedTrend, []);
  if (doc.error) return <ErrorNote error={doc.error} />;
  if (!doc.data) return <Loading label="Loading…" />;
  return <Quality q={doc.data} trend={trend.data ?? null} />;
}

const tone = (pp: number | null, worse = 3) =>
  pp == null ? "neutral" : pp > worse ? "negative" : pp < -worse ? "positive" : "neutral";

function Quality({ q, trend }: { q: UnnoticedQuality; trend: UnnoticedTrend | null }) {
  const v = q.validation;
  const effortLabels = q.signals.filter((s) => s.effort).map((s) => s.label.toLowerCase());

  return (
    <div>
      <p className="muted">
        Do more games go unnoticed than before, and are they low-effort? Signals come from each game&apos;s store
        page; <em>unnoticed</em> means fewer than {q.unnoticed_below} reviews, <em>poorly received</em> under{" "}
        {q.poor_below}% positive (among games with {q.unnoticed_below}+ reviews). Signal tests use the{" "}
        {fmtInt(v.games)} games released from {v.from_year} that are at least a year old.
      </p>

      {trend && <TrendPanels t={trend} q={q} />}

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

      <p className="muted small">
        These are store pages as they are today, not at launch: games that took off may have added languages,
        achievements or links since, which makes the gaps look larger than they were at release. The tracker now saves
        each new release&apos;s page on launch day, which will allow a cleaner test. Games removed from Steam are
        missing, which makes older years look cleaner.
      </p>
    </div>
  );
}
