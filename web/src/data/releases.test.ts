import { describe, expect, it } from "vitest";
import { type Aggregates, cohortPoints } from "./releases";

const agg = (cohorts: [string, ...number[]][]): Aggregates =>
  ({ cohorts, cohort_days: [7, 30] }) as unknown as Aggregates;

describe("cohortPoints", () => {
  it("turns counts into shares and skips weeks that haven't reached the day", () => {
    const points = cohortPoints(
      agg([
        ["2026-10-26", 100, 0, 0, 0, 95, 30, 70], // day 7 never measured; day 30 done
        ["2026-11-16", 200, 190, 95, 152, 10, 1, 9], // day 7 done; day 30 still filling in
      ]),
    );
    expect(points).toEqual([
      { week: "2026-10-26", games: 100, day: 30, measured: 95, zero: (100 * 30) / 95, under: (100 * 70) / 95 },
      { week: "2026-11-16", games: 200, day: 7, measured: 190, zero: 50, under: 80 },
    ]);
  });

  it("copes with exports from before cohorts existed", () => {
    expect(cohortPoints({} as Aggregates)).toEqual([]);
  });
});
