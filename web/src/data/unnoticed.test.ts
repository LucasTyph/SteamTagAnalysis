import { describe, expect, it } from "vitest";
import {
  DEFAULT_UNNOTICED_FILTERS,
  type UnnoticedGame,
  type UnnoticedGenres,
  describeMonths,
  filterGames,
  genreHeatmap,
  rankGenres,
  sortGames,
  toCsv,
  trendDirection,
  wilson,
} from "./unnoticed";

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

describe("wilson", () => {
  it("matches the Wilson score interval and stays inside 0-100", () => {
    // 30 of 100 at 90% (z = 1.645): Wilson interval 23.07% to 37.98%, computed with scipy
    const [lo, hi] = wilson(100, 30);
    expect(lo).toBeCloseTo(23.07, 1);
    expect(hi).toBeCloseTo(37.98, 1);
    expect(wilson(20, 0)[0]).toBe(0);
    expect(wilson(20, 20)[1]).toBe(100);
  });
});

describe("rankGenres", () => {
  const doc: UnnoticedGenres = {
    threshold: 10,
    as_of: "2026-12-01",
    years: [2024, 2025],
    overall: [[1000, 400], [1000, 500]],
    any: { Puzzle: [[50, 40], [60, 30]], Racing: [[40, 10], [20, 19]], Tiny: [null, [5, 5]] },
    main: {},
  };

  it("ranks genres by share within a year and skips small ones", () => {
    const { overall, rows } = rankGenres(doc, "any", 2025, 30);
    expect(overall).toBe(50);
    expect(rows.map((r) => r.tag)).toEqual(["Puzzle"]); // Racing (20) and Tiny (5) are too small
    expect(rows[0].share).toBe(50);
    expect(rows[0].diff).toBe(0);
    const y2024 = rankGenres(doc, "any", 2024, 30).rows;
    expect(y2024.map((r) => [r.tag, r.share])).toEqual([["Puzzle", 80], ["Racing", 25]]);
    expect(y2024[0].low).toBeLessThan(80);
    expect(y2024[0].high).toBeGreaterThan(80);
  });
});

describe("trend wording", () => {
  it("only calls a slope a rise or fall when its interval clears zero", () => {
    expect(trendDirection({ low: -0.3, high: 0.6 })).toBe("flat");
    expect(trendDirection({ low: 0.1, high: 0.6 })).toBe("up");
    expect(trendDirection({ low: -0.6, high: -0.1 })).toBe("down");
  });

  it("names the months a quarter covers", () => {
    expect(describeMonths(["2026-10"])).toBe("October 2026");
    expect(describeMonths(["2026-07", "2026-08", "2026-09"])).toBe("July–September 2026");
  });
});

describe("genreHeatmap", () => {
  const doc: UnnoticedGenres = {
    threshold: 10,
    as_of: "2026-12-01",
    years: [2024, 2025, 2026],
    overall: [[1000, 500], [1000, 400], [1000, 700]],
    any: {
      Big: [[400, 300], [400, 200], [400, 300]], // 75% and 50%: +25 and +10
      Small: [[50, 10], [10, 1], [50, 40]], // 20% (-30); 2025 too few games
      Rare: [[5, 5], [5, 5], [5, 5]], // never 30 games: no row
    },
    main: {},
  };

  it("colours each cell by its gap to that year and drops the current year", () => {
    const h = genreHeatmap(doc, "any", 2026, 30, 30);
    expect(h.years).toEqual([2024, 2025]);
    expect(h.tags).toEqual(["Big", "Small"]); // sorted by average gap
    const cell = (tag: string, year: number) => h.cells.find((c) => c.tag === tag && c.year === year);
    expect(cell("Big", 2024)?.gap).toBeCloseTo(25);
    expect(cell("Big", 2025)?.gap).toBeCloseTo(10);
    expect(cell("Small", 2024)?.gap).toBeCloseTo(-30);
    expect(cell("Small", 2025)).toBeUndefined();
  });

  it("keeps only the most common genres", () => {
    expect(genreHeatmap(doc, "any", 2026, 1).tags).toEqual(["Big"]);
  });
});
