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
