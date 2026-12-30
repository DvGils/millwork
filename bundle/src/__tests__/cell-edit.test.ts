import { describe, expect, it } from "vitest";
import { fieldText, neighbor, same, typed, numberOf, stepped, tidied } from "../cell-edit";

describe("what a cell's field starts with", () => {
  it("is the value as it would be typed", () => {
    expect(fieldText("Ada", "text", "en-US")).toBe("Ada");
    expect(fieldText(null, "number", "en-US")).toBe("");
    expect(fieldText(1234.5, "number", "en-US")).toBe("1234.5");
    expect(fieldText(1234.5, "currency", "nl-NL")).toBe("1234,5");
    expect(fieldText(12, "integer", "de-DE")).toBe("12");
    // A decimal comes as text, whole or with an exponent as well.
    expect(fieldText("12.500", "number", "nl-NL")).toBe("12,5");
    expect(["1", "1.00", "0.25"].map((v) => fieldText(v, "percent", "en-US"))).toEqual(["100", "100", "25"]);
    expect(fieldText("1E-7", "number", "en-US")).toBe("0.0000001");
    expect(fieldText("1234567890123456.25", "number", "nl-NL")).toBe("1234567890123456,25");
  });

  it("is the percent that is shown, with the digits it was typed with", () => {
    expect(fieldText(0.25, "percent", "en-US")).toBe("25");
    expect(fieldText(0.07, "percent", "en-US")).toBe("7");
    expect(fieldText(0.125, "percent", "nl-NL")).toBe("12,5");
  });
});

describe("what was typed into a cell", () => {
  it("is a text with its ends trimmed", () => {
    expect(typed("  Ada  ", "text", "en-US")).toEqual({ ok: true, value: "Ada" });
    expect(typed("", "text", "en-US")).toEqual({ ok: true, value: "" });
    expect(typed("12", "text", "en-US")).toEqual({ ok: true, value: "12" });
  });

  it("is a number as the locale writes one", () => {
    expect(typed("1234.5", "number", "en-US")).toEqual({ ok: true, value: 1234.5 });
    expect(typed("1,234.5", "number", "en-US")).toEqual({ ok: true, value: 1234.5 });
    expect(typed("1234,5", "number", "nl-NL")).toEqual({ ok: true, value: 1234.5 });
    expect(typed("1.234,5", "currency", "nl-NL")).toEqual({ ok: true, value: 1234.5 });
    expect(typed("-3", "number", "en-US")).toEqual({ ok: true, value: -3 });
    expect(typed(".5", "number", "en-US")).toEqual({ ok: true, value: 0.5 });
    expect(typed("1 234,5", "number", "fr-FR")).toEqual({ ok: true, value: 1234.5 });
  });

  it("is nothing when a number is emptied", () => {
    expect(typed("  ", "number", "en-US")).toEqual({ ok: true, value: null });
  });

  it("is refused when it is no number", () => {
    expect(typed("twelve", "number", "en-US")).toEqual({ ok: false });
    expect(typed("1.2.3", "number", "en-US")).toEqual({ ok: false });
    expect(typed("12abc", "number", "en-US")).toEqual({ ok: false });
    expect(typed("-", "number", "en-US")).toEqual({ ok: false });
    expect(typed("Infinity", "number", "en-US")).toEqual({ ok: false });
    expect(typed("1e5", "number", "en-US")).toEqual({ ok: false });
    expect(typed("12,34,567", "number", "en-US")).toEqual({ ok: false });
  });

  it("takes the other mark for the decimal one where it can be no other", () => {
    const read = (text: string, locale: string) => numberOf(text, locale);
    expect(["1.5", "0.125", "12.50", "1.234", "1.234,5", "12.345.678"].map((s) => read(s, "nl-NL"))).toEqual([1.5, 0.125, 12.5, 1234, 1234.5, 12345678]);
    expect(["1,5", "0,125", "1,234", "1,234.5"].map((s) => read(s, "en-US"))).toEqual([1.5, 0.125, 1234, 1234.5]);
    expect([read("1.5", "fr-FR"), read("1 234,5", "fr-FR"), read("1,5", "de-CH")]).toEqual([1.5, 1234.5, 1.5]);
    expect([read("", "nl-NL"), read(" ", "nl-NL"), read("1.2.3", "nl-NL"), read("-", "nl-NL")]).toEqual([null, null, undefined, undefined]);
    expect(["1e5", "1,5e-3", "€ 0,75", "12 %", "1x5", "1e", "e5"].map((s) => read(s, "nl-NL"))).toEqual([100000, 0.0015, 0.75, 12, undefined, undefined, undefined]);
    // More digits than a browser's number holds stay as they are.
    expect(read("9007199254740993", "nl-NL")).toBe("9007199254740993");
    expect(read("1234567890123456,25", "nl-NL")).toBe("1234567890123456.25");
  });

  it("shows how it was read once the keyboard has left", () => {
    expect(["1.234", "12.50", "€ 0,75", "007", "+5", ",5", "-,5", "1e3", "12,", "", "1x5"].map((s) => tidied(s, "nl-NL"))).toEqual(["1234", "12,50", "0,75", "7", "5", "0,5", "-0,5", "1000", "12", "", "1x5"]);
  });

  it("goes a step up or down, in whole steps from the lowest there is", () => {
    expect([stepped(null, 1, {}), stepped(12.5, 1, {}), stepped(12.5, -1, {}), stepped(-1, -1, {})]).toEqual([1, 13, 12, -2]);
    expect([stepped(1, 1, { min: 1, step: 5 }), stepped(9, -1, { min: 1, step: 5 }), stepped(0.2, 1, { step: 0.1 })]).toEqual([6, 6, 0.3]);
    expect(stepped(stepped(8712345678906, 1, {}), -1, {})).toBe(8712345678906);
    expect([stepped(1e-7, 1, { step: 1e-7 }), stepped(1.25, 1, { min: 0.25, step: 0.5 })]).toEqual([2e-7, 1.75]);
    expect([stepped(30, 1, { max: 30 }), stepped(2, -1, { min: 2 }), stepped(null, 1, { min: 5 })]).toEqual([30, 2, 5]);
  });

  it("is a whole number in a column of them", () => {
    expect(typed("12", "integer", "en-US")).toEqual({ ok: true, value: 12 });
    expect(typed("12.5", "integer", "en-US")).toEqual({ ok: false });
    expect(typed("12.0", "integer", "en-US")).toEqual({ ok: true, value: 12 });
  });

  it("is the fraction a percent stands for", () => {
    expect(typed("25", "percent", "en-US")).toEqual({ ok: true, value: 0.25 });
    expect(typed("7", "percent", "en-US")).toEqual({ ok: true, value: 0.07 });
    expect(typed("12,5%", "percent", "nl-NL")).toEqual({ ok: true, value: 0.125 });
  });
});

describe("a number as its field shows it", () => {
  it("is read back as the number it was, in any locale", () => {
    const locales = ["en-US", "nl-NL", "de-DE", "de-CH", "fr-FR", "sv-SE", "fi-FI", "nb-NO", "en-IN", "ar-EG", "hi-IN", "fa-IR", "he-IL"];
    for (const locale of locales) {
      for (const value of [0, 7, -5, 1234.5, -1234567.25, 0.001]) {
        expect([locale, value, typed(fieldText(value, "number", locale), "number", locale)]).toEqual([locale, value, { ok: true, value }]);
      }
      for (const value of [0.25, -0.07, 1.5]) {
        expect([locale, value, typed(fieldText(value, "percent", locale), "percent", locale)]).toEqual([locale, value, { ok: true, value }]);
      }
    }
  });

  it("takes the minus and the apostrophe a locale writes as well as the ones on the keys", () => {
    expect(typed("\u22125", "number", "en-US")).toEqual({ ok: true, value: -5 });
    expect(typed("1\u2019234.5", "number", "de-CH")).toEqual({ ok: true, value: 1234.5 });
    expect(typed("1'234.5", "number", "de-CH")).toEqual({ ok: true, value: 1234.5 });
  });

  it("is not two numbers with a space between them", () => {
    expect(typed("1 5", "number", "en-US")).toEqual({ ok: false });
    expect(typed(" 15 ", "number", "en-US")).toEqual({ ok: true, value: 15 });
  });
});

describe("what a cell already holds", () => {
  it("is not said again", () => {
    expect(same("a", "a")).toBe(true);
    expect(same(null, "")).toBe(true);
    expect(same(undefined, null)).toBe(true);
    expect(same(0, null)).toBe(false);
    expect(same("a", "b")).toBe(false);
    expect(same(false, null)).toBe(false);
  });
});

describe("the cell a key goes to", () => {
  it("is beside or over or under, and nothing past an edge", () => {
    expect(neighbor(3, 2, 1, 0, "right")).toEqual([1, 1]);
    expect(neighbor(3, 2, 1, 1, "right")).toBeNull();
    expect(neighbor(3, 2, 1, 1, "left")).toEqual([1, 0]);
    expect(neighbor(3, 2, 0, 1, "up")).toBeNull();
    expect(neighbor(3, 2, 2, 1, "down")).toBeNull();
    expect(neighbor(3, 2, 1, 1, "down")).toEqual([2, 1]);
  });

  it("goes on to the next row with Tab and back with Shift and Tab", () => {
    expect(neighbor(3, 2, 0, 0, "next")).toEqual([0, 1]);
    expect(neighbor(3, 2, 0, 1, "next")).toEqual([1, 0]);
    expect(neighbor(3, 2, 2, 1, "next")).toBeNull();
    expect(neighbor(3, 2, 1, 0, "prev")).toEqual([0, 1]);
    expect(neighbor(3, 2, 0, 0, "prev")).toBeNull();
    expect(neighbor(3, 2, -1, 0, "next")).toBeNull();
  });
});
