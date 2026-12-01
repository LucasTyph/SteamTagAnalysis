import { describe, expect, it } from "vitest";
import { DEFAULT_UNNOTICED_FILTERS, type UnnoticedGame, filterGames, sortGames, toCsv } from "./unnoticed";

const game = (appid: number, extra: Partial<UnnoticedGame> = {}): UnnoticedGame => ({
  appid,
  name: `Game ${appid}`,
  release: "2026-10-01",
  reviews: 1,
  pct: 100,
  price: 4.99,
  free: false,
  ea: false,
  tags: ["Puzzle"],
  developer: "Dev",
  publisher: "Pub",
  group: 1,
  screenshots: 5,
  trailers: 1,
  languages: 1,
  desc_words: 100,
  links: 0,
  achievements: false,
  adult: false,
  deck: 0,
  checked: "2026-11-30",
  ...extra,
});

const games = [
  game(1, { name: "Pokémon-like Quest", reviews: 0, pct: null }),
  game(2, { adult: true, tags: ["Nudity"] }),
  game(3, { free: true, price: 0, trailers: 0, group: 3, developer: null }),
  game(4, { reviews: 9, screenshots: null }),
];

describe("filterGames", () => {
  it("hides adult games by default and searches without accents", () => {
    expect(filterGames(games, DEFAULT_UNNOTICED_FILTERS).map((g) => g.appid)).toEqual([1, 3, 4]);
    expect(filterGames(games, { ...DEFAULT_UNNOTICED_FILTERS, search: "pokemon" }).map((g) => g.appid)).toEqual([1]);
  });

  it("combines tag, price and signal filters", () => {
    const f = { ...DEFAULT_UNNOTICED_FILTERS, hideAdult: false };
    expect(filterGames(games, { ...f, tag: "Nudity" }).map((g) => g.appid)).toEqual([2]);
    expect(filterGames(games, { ...f, price: "free" }).map((g) => g.appid)).toEqual([3]);
    expect(filterGames(games, { ...f, zeroOnly: true }).map((g) => g.appid)).toEqual([1]);
    expect(filterGames(games, { ...f, noTrailer: true, groupedOnly: true }).map((g) => g.appid)).toEqual([3]);
  });
});

describe("sortGames", () => {
  it("sorts either way and keeps unknown values last", () => {
    expect(sortGames(games, "reviews", true).map((g) => g.appid)).toEqual([4, 2, 3, 1]);
    expect(sortGames(games, "screenshots", false).at(-1)?.appid).toBe(4);
    expect(sortGames(games, "screenshots", true).at(-1)?.appid).toBe(4);
    expect(sortGames(games, "price", false)[0].appid).toBe(3); // free counts as 0
  });
});

describe("toCsv", () => {
  it("escapes quotes and commas and adds the store link", () => {
    const csv = toCsv([game(7, { name: 'The "Best", Game', tags: ["A", "B"] })]);
    const [header, row] = csv.trim().split("\r\n");
    expect(header.startsWith("appid,name,release,reviews")).toBe(true);
    expect(header.endsWith(",steam_url")).toBe(true);
    expect(row).toContain('"The ""Best"", Game"');
    expect(row).toContain("A; B");
    expect(row.endsWith("https://store.steampowered.com/app/7")).toBe(true);
  });
});
