import { describe, expect, it } from "vitest";

import { nextRunWords, rhythmCron } from "./schedules";

// Wednesday 9 December 2026, 10:00 UTC — 15:30 in Kolkata.
const NOW = new Date("2026-12-09T10:00:00Z");

describe("a rhythm a person says, as the scheduler's UTC cron (audit R9: 'send me this every Monday')", () => {
  it("every Monday at 09:00 in Kolkata is 03:30 UTC on Monday, first on Monday 14 December", () => {
    const got = rhythmCron({ period: "week", weekday: 1, day: 1, time: "09:00" }, "Asia/Kolkata", NOW);
    expect(got).toEqual({ cron: "30 3 * * 1", first: new Date("2026-12-14T03:30:00Z"), words: "Every Monday at 09:00 Asia/Kolkata" });
  });

  it("a time that falls on the day before in UTC moves the weekday with it", () => {
    const got = rhythmCron({ period: "week", weekday: 1, day: 1, time: "02:00" }, "Asia/Kolkata", NOW);
    expect("cron" in got && got.cron).toBe("30 20 * * 0");          // Sunday 20:30 UTC is Monday 02:00 in Kolkata
  });

  it("every day, and a month's day, in UTC's own clock unchanged", () => {
    expect(rhythmCron({ period: "day", weekday: 0, day: 1, time: "09:00" }, "UTC", NOW)).toMatchObject({ cron: "0 9 * * *" });
    expect(rhythmCron({ period: "month", weekday: 0, day: 15, time: "08:30" }, "UTC", NOW))
      .toMatchObject({ cron: "30 8 15 * *", first: new Date("2026-12-15T08:30:00Z") });
  });

  it("refuses the 1st when its time falls in the month before in UTC, and says why", () => {
    expect(rhythmCron({ period: "month", weekday: 0, day: 1, time: "02:00" }, "Asia/Kolkata", NOW)).toHaveProperty("refused");
  });
});

describe("a next run in the person's words", () => {
  it("names the day, the time and the clock; a time passed is due, never said as to come", () => {
    expect(nextRunWords("2026-12-14T03:30:00Z", NOW, "Asia/Kolkata")).toBe("next Mon 14 Dec 09:00 (Asia/Kolkata)");
    expect(nextRunWords("2026-12-09T09:00:00Z", NOW, "UTC")).toBe("due now — its run has not started yet");
  });
});
