import { describe, expect, it } from "vitest";
import { weekdays, weekStart, western } from "../calendar-locale";

describe("a calendar in a locale", () => {
  it("starts the week where the locale does", () => {
    expect(["en", "en-US", "en-GB", "nl", "de-AT", "pt-BR"].map(weekStart)).toEqual([0, 0, 1, 1, 1, 0]);
  });
  it("does so in a browser that cannot say", () => {
    const known = Intl.Locale;
    class Silent extends known {
      getWeekInfo = undefined;
      weekInfo = undefined;
    }
    (Intl as { Locale: unknown }).Locale = Silent;
    try {
      expect(["en", "en-US", "en-GB", "nl", "de-AT", "pt-BR", "ja"].map(weekStart)).toEqual([0, 0, 1, 1, 1, 0, 0]);
    } finally {
      (Intl as { Locale: unknown }).Locale = known;
    }
  });
  it("names the western months, and leaves the years as they are counted", () => {
    const march = (tag: string) => new Intl.DateTimeFormat(western(tag), { month: "numeric", year: "numeric" }).formatToParts(new Date(2026, 2, 4)).find((p) => p.type === "month")?.value;
    expect(["nl", "fa-u-nu-latn", "ar-SA-u-nu-latn", "th-u-nu-latn"].map(march)).toEqual(["3", "3", "3", "3"].map((m) => expect.stringContaining(m)));
    expect(western("th")).toBe("th");
  });
  it("names the days in two letters where that tells them apart", () => {
    expect(weekdays("en")).toEqual(["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"]);
    expect(weekdays("nl")).toEqual(["zo", "ma", "di", "wo", "do", "vr", "za"]);
    expect(new Set(weekdays("ar")).size).toBe(7);
  });
});
