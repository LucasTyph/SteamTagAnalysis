// Unnoticed releases (web/public/data/unnoticed/), written by `stp export` and updated
// with the release tracker's daily counts at deploy time (`stp track unnoticed`).
import { dataUrl } from "./url";

export interface UnnoticedIndex {
  threshold: number;
  last_checked: string | null;
  months: [string, number, number][]; // [YYYY-MM, released, under the threshold]
}

export interface UnnoticedGame {
  appid: number;
  name: string;
  release: string; // YYYY-MM-DD
  reviews: number;
  pct: number | null;
  price: number | null;
  free: boolean;
  ea: boolean;
  tags: string[];
  developer: string | null; // null: known only from the release tracker
  publisher: string | null;
  group: number; // developer accounts in its studio group (1 = not grouped)
  screenshots: number | null;
  trailers: number | null;
  languages: number | null;
  desc_words: number | null;
  links: number | null;
  achievements: boolean | null;
  adult: boolean;
  deck: number | null;
  checked: string | null;
}

export interface UnnoticedMonth {
  month: string;
  released: number;
  games: UnnoticedGame[];
}

let indexPromise: Promise<UnnoticedIndex> | null = null;
export function loadUnnoticedIndex(): Promise<UnnoticedIndex> {
  indexPromise ??= fetch(dataUrl("unnoticed/index.json")).then((r) => {
    if (!r.ok) throw new Error("Unnoticed-releases data not found");
    return r.json();
  });
  return indexPromise;
}

const months = new Map<string, Promise<UnnoticedMonth>>();
export function loadUnnoticedMonth(month: string): Promise<UnnoticedMonth> {
  let p = months.get(month);
  if (!p) {
    p = fetch(dataUrl(`unnoticed/${month}.json`))
      .then((r) => {
        if (!r.ok) throw new Error(`No data for ${month}`);
        return r.json();
      })
      .then((d: { month: string; released: number; cols: (keyof UnnoticedGame)[]; rows: unknown[][] }) => ({
        month: d.month,
        released: d.released,
        games: d.rows.map((row) => Object.fromEntries(d.cols.map((c, i) => [c, row[i]])) as unknown as UnnoticedGame),
      }));
    months.set(month, p);
  }
  return p;
}

// --- filtering, sorting and CSV (pure, unit-tested) -----------------------------------

export interface UnnoticedFilters {
  search: string;
  tag: string | null;
  price: "any" | "free" | "paid";
  hideAdult: boolean;
  zeroOnly: boolean;
  noTrailer: boolean;
  groupedOnly: boolean;
}

export const DEFAULT_UNNOTICED_FILTERS: UnnoticedFilters = {
  search: "",
  tag: null,
  price: "any",
  hideAdult: true,
  zeroOnly: false,
  noTrailer: false,
  groupedOnly: false,
};

const fold = (s: string) => s.toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "");

export function filterGames(games: UnnoticedGame[], f: UnnoticedFilters): UnnoticedGame[] {
  const q = fold(f.search.trim());
  return games.filter(
    (g) =>
      (!q || fold(g.name).includes(q) || fold(g.developer ?? "").includes(q)) &&
      (!f.tag || g.tags.includes(f.tag)) &&
      (f.price === "any" || (f.price === "free" ? g.free : !g.free)) &&
      (!f.hideAdult || !g.adult) &&
      (!f.zeroOnly || g.reviews === 0) &&
      (!f.noTrailer || g.trailers === 0) &&
      (!f.groupedOnly || g.group > 1),
  );
}

export type SortKey = "release" | "name" | "reviews" | "pct" | "price" | "screenshots" | "trailers" | "languages" | "desc_words";

export function sortGames(games: UnnoticedGame[], key: SortKey, desc: boolean): UnnoticedGame[] {
  const value = (g: UnnoticedGame): string | number | null =>
    key === "name" ? g.name.toLowerCase() : key === "price" ? (g.free ? 0 : g.price) : g[key];
  return [...games].sort((a, b) => {
    const x = value(a);
    const y = value(b);
    if (x == null && y == null) return 0;
    if (x == null) return 1; // unknowns last either way
    if (y == null) return -1;
    const c = x < y ? -1 : x > y ? 1 : 0;
    return (desc ? -c : c) || a.appid - b.appid;
  });
}

const CSV_COLS: (keyof UnnoticedGame)[] = [
  "appid", "name", "release", "reviews", "pct", "price", "free", "ea", "tags", "developer", "publisher",
  "group", "screenshots", "trailers", "languages", "desc_words", "links", "achievements", "adult", "deck", "checked",
];

export function toCsv(games: UnnoticedGame[]): string {
  const cell = (v: unknown) => {
    const s = v == null ? "" : Array.isArray(v) ? v.join("; ") : String(v);
    return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const lines = [
    [...CSV_COLS, "steam_url"].join(","),
    ...games.map((g) => [...CSV_COLS.map((c) => cell(g[c])), `https://store.steampowered.com/app/${g.appid}`].join(",")),
  ];
  return `${lines.join("\r\n")}\r\n`;
}

// --- genres by release year (unnoticed/genres.json) -------------------------------------

export type GenreCounts = [number, number] | null; // [games, under the threshold]

export interface UnnoticedGenres {
  threshold: number;
  as_of: string | null;
  years: number[];
  overall: GenreCounts[];
  any: Record<string, GenreCounts[]>; // tag among a game's top 10
  main: Record<string, GenreCounts[]>; // a game's most-voted tag
}

let genresPromise: Promise<UnnoticedGenres> | null = null;
export function loadUnnoticedGenres(): Promise<UnnoticedGenres> {
  genresPromise ??= fetch(dataUrl("unnoticed/genres.json")).then((r) => {
    if (!r.ok) throw new Error("Genre data not found");
    return r.json();
  });
  return genresPromise;
}

/** Wilson score interval for a proportion, in percent (90% by default). */
export function wilson(n: number, k: number, z = 1.645): [number, number] {
  if (!n) return [0, 100];
  const p = k / n;
  const denom = 1 + (z * z) / n;
  const centre = (p + (z * z) / (2 * n)) / denom;
  const half = (z * Math.sqrt((p * (1 - p)) / n + (z * z) / (4 * n * n))) / denom;
  return [100 * Math.max(0, centre - half), 100 * Math.min(1, centre + half)];
}

export interface GenreRow {
  tag: string;
  games: number;
  under: number;
  share: number;
  low: number;
  high: number;
  diff: number; // share minus the year's overall share, in points
}

export function rankGenres(
  doc: UnnoticedGenres,
  kind: "any" | "main",
  year: number,
  minGames = 30,
): { overall: number | null; rows: GenreRow[] } {
  const i = doc.years.indexOf(year);
  const all = doc.overall[i];
  const overall = all && all[0] ? (100 * all[1]) / all[0] : null;
  const rows: GenreRow[] = [];
  for (const [tag, series] of Object.entries(doc[kind])) {
    const c = series[i];
    if (!c || c[0] < minGames) continue;
    const share = (100 * c[1]) / c[0];
    const [low, high] = wilson(c[0], c[1]);
    rows.push({ tag, games: c[0], under: c[1], share, low, high, diff: overall == null ? 0 : share - overall });
  }
  rows.sort((a, b) => b.share - a.share || b.games - a.games);
  return { overall, rows };
}

// --- signals and trends (unnoticed/quality.json) ---------------------------------------

export interface QualitySignal {
  key: string;
  label: string;
  share: number | null;
  games: number;
  unnoticed_with: number | null;
  unnoticed_without: number | null;
  unnoticed_gap: number | null;
  unnoticed_adjusted: number | null;
  poor_with: number | null;
  poor_without: number | null;
  poor_gap: number | null;
  poor_adjusted: number | null;
  effort: boolean;
}

interface QualityGroup {
  share_of_releases: number | null;
  share_of_unnoticed: number | null;
  unnoticed: number | null;
}

export interface UnnoticedQuality {
  as_of: string | null;
  unnoticed_below: number;
  poor_below: number;
  validation: { from_year: number; min_age_days: number; games: number; rated_games: number };
  effort_signals: string[];
  signals: QualitySignal[];
  effort: { lacking: number; games: number; share: number | null; unnoticed: number | null; poor: number | null }[];
  years: {
    year: number;
    releases: number;
    unnoticed: number | null;
    signals: Record<string, number | null>;
    effort_3plus: number | null;
    groups: { clone_group: QualityGroup; prolific: QualityGroup; other: QualityGroup };
  }[];
}

let qualityPromise: Promise<UnnoticedQuality> | null = null;
export function loadUnnoticedQuality(): Promise<UnnoticedQuality> {
  qualityPromise ??= fetch(dataUrl("unnoticed/quality.json")).then((r) => {
    if (!r.ok) throw new Error("Signal data not found");
    return r.json();
  });
  return qualityPromise;
}

// --- unnoticed at the same age (unnoticed/trend.json) ------------------------------------

export type Share = [number, number, number]; // [percent, low, high] (90% interval)

export interface UnnoticedTrend {
  as_of: string | null;
  unnoticed_below: number;
  poor_below: number;
  sample: number;
  quarters: {
    quarter: string; // "2026Q3"
    months: string[]; // release months sampled so far, YYYY-MM
    released: number;
    sampled: number;
    early_zero: Share;
    early_under: Share;
    year_under: Share | null;
  }[];
  years: {
    year: number;
    released: number;
    sampled: number;
    zero: Share;
    under: Share;
    median: number;
    poor: Share | null;
    under_other: Share | null;
    from: { clone: Share | null; prolific: Share | null; other: Share | null };
  }[];
  plateau: { from: number; to: number; mean: number; slope: number; low: number; high: number } | null;
  recent: {
    months: string[];
    n: number;
    n_before: number;
    zero: { now: number; before: number; diff: Share };
    under: { now: number; before: number; diff: Share };
  } | null;
}

let trendPromise: Promise<UnnoticedTrend | null> | null = null;
/** Null when this build has no trend data, so the rest of the page still works. */
export function loadUnnoticedTrend(): Promise<UnnoticedTrend | null> {
  trendPromise ??= fetch(dataUrl("unnoticed/trend.json")).then((r) => (r.ok ? r.json() : null));
  return trendPromise;
}

/** Whether a slope's interval clears zero: only then is it called a rise or a fall. */
export function trendDirection(s: { low: number; high: number }): "up" | "down" | "flat" {
  return s.low > 0 ? "up" : s.high < 0 ? "down" : "flat";
}

/** ["2026-10"] → "October 2026"; ["2026-07", …, "2026-09"] → "July–September 2026". */
export function describeMonths(months: string[]): string {
  const name = (m: string) =>
    new Date(`${m}-01T00:00:00Z`).toLocaleDateString("en-US", { month: "long", timeZone: "UTC" });
  const first = months[0];
  const last = months[months.length - 1];
  return `${first === last ? name(first) : `${name(first)}–${name(last)}`} ${last.slice(0, 4)}`;
}

export interface HeatCell {
  tag: string;
  year: number;
  games: number;
  share: number; // % under the threshold
  gap: number; // share minus the year's overall share, in points
}

/**
 * Genre × year cells for the most common tags. Colour encodes the gap to that year's
 * average, which compares fairly across years even though newer games have had less
 * time (every game in a year has). Years from `lastYear` on and cells under
 * `minGames` games are left out; rows are sorted by their average gap.
 */
export function genreHeatmap(
  doc: UnnoticedGenres,
  kind: "any" | "main",
  lastYear: number,
  rows = 30,
  minGames = 30,
): { tags: string[]; years: number[]; cells: HeatCell[] } {
  const idx = doc.years.map((y, i) => [y, i] as const).filter(([y]) => y < lastYear);
  const overall = new Map(idx.map(([y, i]) => [y, doc.overall[i]]));
  const totals = Object.entries(doc[kind]).map(([tag, s]) => [tag, idx.reduce((n, [, i]) => n + (s[i]?.[0] ?? 0), 0)] as const);
  const top = totals.sort((a, b) => b[1] - a[1]).slice(0, rows).map(([t]) => t);
  const cells: HeatCell[] = [];
  for (const tag of top) {
    for (const [year, i] of idx) {
      const c = doc[kind][tag][i];
      const o = overall.get(year);
      if (!c || c[0] < minGames || !o || !o[0]) continue;
      const share = (100 * c[1]) / c[0];
      cells.push({ tag, year, games: c[0], share, gap: share - (100 * o[1]) / o[0] });
    }
  }
  const mean = (t: string) => {
    const g = cells.filter((c) => c.tag === t);
    return g.reduce((s, c) => s + c.gap, 0) / (g.length || 1);
  };
  const tags = top.filter((t) => cells.some((c) => c.tag === t)).sort((a, b) => mean(b) - mean(a));
  return { tags, years: idx.map(([y]) => y), cells };
}
