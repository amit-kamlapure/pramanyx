import { describe, expect, it } from "vitest";
import { periodWords } from "./OntologyPieces";

// Audit 2026-12-08, R7a: a governed metric by month — each period said in its grain's words.
describe("periodWords", () => {
  it("says a period's start in its grain's words", () => {
    expect(periodWords("2026-11-01 00:00:00+00:00", "month")).toBe("Nov 2026");
    expect(periodWords("2026-04-01", "quarter")).toBe("Q2 2026");
    expect(periodWords("2026-01-01", "year")).toBe("2026");
    expect(periodWords("2026-03-02", "week")).toBe("week of 2026-03-02");
    expect(periodWords("2026-03-02T00:00:00", "day")).toBe("2026-03-02");
    expect(periodWords(null, "month")).toBe("No date");
  });
});
