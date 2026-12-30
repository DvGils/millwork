// A cell that is typed over: the text its field starts with, and what the
// text typed into it comes to. A number is typed the way the theme's
// locale writes one, 1,5 where the comma is the decimal mark, and a
// percent as the number shown, 25 for the 0.25 the row holds.

const NUMBERS = new Set(["number", "integer", "percent", "currency"]);

export function isNumber(format: string): boolean {
  return NUMBERS.has(format);
}

function marks(locale: string): { decimal: string; group: string } {
  const parts = new Intl.NumberFormat(locale, { numberingSystem: "latn" }).formatToParts(12345.6);
  return {
    decimal: parts.find((p) => p.type === "decimal")?.value ?? ".",
    group: parts.find((p) => p.type === "group")?.value ?? "",
  };
}

// What the field holds when it opens: the value as it would be typed, a
// number without the marks between its thousands or a sign of its money.
export function fieldText(value: unknown, format: string, locale: string): string {
  if (value === null || value === undefined) return "";
  // A decimal comes as text, and is written as any number is. One with more
  // digits than a browser's own number holds keeps them all.
  if (isNumber(format) && typeof value === "string" && value.trim() !== "" && Number.isFinite(Number(value))) {
    const plain = /^-?\d+(\.\d+)?$/.test(value);
    if (format !== "percent" && plain && value.replace(/\D|^0+/g, "").length > 15) return value.replace(".", marks(locale).decimal);
    value = Number(value);
  }
  if (!isNumber(format) || typeof value !== "number" || !Number.isFinite(value)) return String(value);
  // A fraction times a hundred is taken back to the digits it was typed
  // with: 0.07 is 7 and not 7.000000000000001.
  const shown = format === "percent" ? Number((value * 100).toPrecision(12)) : value;
  // In the digits a keyboard types and with the minus on its keys, which
  // is what `typed` reads: some locales write another minus, and some
  // other digits.
  const written = new Intl.NumberFormat(locale, { useGrouping: false, maximumFractionDigits: 20, numberingSystem: "latn" }).format(shown);
  return written.replace(MARKS, "").replace(/[\u2212\u2013]/g, "-");
}

// The marks a locale that reads from right to left puts beside a number,
// which say which way it runs and are no part of it.
const MARKS = /[\u200e\u200f\u061c]/g;

// The digits of a number as it is typed, with a point as every program
// writes it, or nothing when it is no number.
function digitsOf(text: string, locale: string): string | null {
  const { decimal, group } = marks(locale);
  // The marks between thousands are spaces in some locales, of more than
  // one kind, and a person types the plain one.
  const spaced = group !== "" && group.trim() === "";
  // The minus a locale writes and the one on the keys are one, and so are
  // the two apostrophes where an apostrophe is the mark.
  let digits = text.replace(MARKS, "").replace(/^\p{Sc}|[%\p{Sc}]$/gu, "").trim().replace(/[\u2212\u2013]/g, "-");
  if (group === "'" || group === "\u2019") digits = digits.replace(/['\u2019]/g, group);
  if (spaced) digits = digits.replace(/[\s\u00a0\u202f]/g, " ");
  else if (/\s/.test(digits)) return null;
  const mark = spaced ? " " : group;
  if (mark) {
    // It stands before three digits, behind a number that begins with no
    // zero, and nowhere else.
    const [whole, ...rest] = digits.split(decimal);
    const parts = whole.split(mark);
    if (parts.length > 1 && /^[+-]?[1-9]\d{0,2}$/.test(parts[0]) && parts.slice(1).every((p) => /^\d{3}$/.test(p))) {
      digits = [parts.join(""), ...rest].join(decimal);
    }
  }
  // One point or comma that is no such mark can only be the decimal one:
  // 1.5 on a number pad where the locale writes 1,5.
  if (!digits.includes(decimal) && digits.match(/[.,]/g)?.length === 1) digits = digits.replace(/[.,]/, decimal);
  if (decimal !== ".") {
    if (digits.includes(".")) return null;
    digits = digits.replace(decimal, ".");
  }
  return /^[+-]?(\d+\.?\d*|\.\d+)$/.test(digits) ? digits : null;
}

const tooLong = (digits: string) => digits.replace(/\D/g, "").replace(/^0+/, "").length > 15;

// What a text typed into a number field comes to: a number, nothing for an
// empty one, and undefined for what is no number. One with more digits than
// a browser can hold keeps them all, as text.
export function numberOf(text: string, locale: string): number | string | null | undefined {
  if (text.trim() === "") return null;
  const digits = digitsOf(text.trim(), locale);
  if (digits === null) {
    // 1e5, as programs write a long one.
    const [front, power, ...more] = text.trim().split(/e/i);
    const begin = power !== undefined && !more.length && /^[+-]?\d{1,3}$/.test(power) ? digitsOf(front, locale) : null;
    const whole = begin === null ? NaN : Number(`${begin}e${power}`);
    return Number.isFinite(whole) ? whole : undefined;
  }
  return tooLong(digits) ? digits.replace(/^\+/, "") : Number(digits);
}

// The same with every digit as it was typed, 12.50 for a price, as text.
export function digitsTyped(text: string, locale: string): string | null | undefined {
  const read = numberOf(text, locale);
  if (typeof read !== "number") return read;
  return digitsOf(text.trim(), locale)?.replace(/^\+/, "").replace(/\.$/, "") ?? String(read);
}

// A number as it stands in a number field: with the decimals it came with,
// and what is no number as it is.
export function written(value: unknown, locale: string): string {
  if (typeof value === "string" && /^-?\d+(\.\d+)?$/.test(value)) return value.replace(".", marks(locale).decimal);
  return fieldText(value, "number", locale);
}

function decimals(n: number): number {
  const [front, power = "0"] = String(n).split("e");
  return Math.min(20, Math.max(0, (front.split(".")[1]?.length ?? 0) - Number(power)));
}

// The text of a number once the keyboard has left it, which shows how it was
// read: 1.234 is 1234 where the point stands between thousands. The decimals
// stay as they were typed, and what is no number stays as it is.
export function tidied(text: string, locale: string): string {
  const read = numberOf(text, locale);
  if (read === null) return "";
  if (read === undefined) return text;
  const digits = digitsOf(text.trim(), locale);
  if (digits === null) return written(read, locale);
  const [whole, part] = digits.replace(/^\+/, "").split(".");
  const front = whole.replace(/^(-?)0+(?=\d)/, "$1").replace(/^-?$/, "$&0");
  return part ? `${front}${marks(locale).decimal}${part}` : front;
}

// The number an arrow key goes to: the next one that is a whole number of
// steps from the lowest there is, within the limits.
export function stepped(from: number | null, way: 1 | -1, { min, max, step = 1 }: { min?: number; max?: number; step?: number }): number {
  const base = min ?? 0;
  const at = ((from ?? 0) - base) / step;
  const near = Math.abs(at - Math.round(at)) < 1e-9 ? Math.round(at) : at;
  const to = way > 0 ? Math.floor(near) + 1 : Math.ceil(near) - 1;
  // To as many decimals as there are in the steps, and no more.
  const next = Number((base + to * step).toFixed(Math.max(decimals(base), decimals(step))));
  return Math.min(max ?? Infinity, Math.max(min ?? -Infinity, next));
}

export type Typed = { ok: true; value: unknown } | { ok: false };

// What a text typed into a cell comes to in the column's format. A text is
// itself, its ends trimmed. A number that is emptied is nothing, and one
// that is no number, or no whole one in a column of them, is refused.
export function typed(text: string, format: string, locale: string): Typed {
  const said = text.trim();
  if (!isNumber(format)) return { ok: true, value: said };
  if (said === "") return { ok: true, value: null };
  const digits = digitsOf(said, locale);
  if (digits === null) return { ok: false };
  const n = Number(digits);
  if (!Number.isFinite(n)) return { ok: false };
  if (format === "integer" && !Number.isInteger(n)) return { ok: false };
  // One too long for a browser's own number goes as it was typed.
  if (format === "integer" && !Number.isSafeInteger(n) && /^-?\d+$/.test(digits)) return { ok: true, value: digits };
  return { ok: true, value: format === "percent" ? Number((n / 100).toPrecision(12)) : n };
}

// Whether what was typed is what the cell already holds, so nothing is said.
export function same(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  const empty = (v: unknown) => v === null || v === undefined || v === "";
  return empty(a) && empty(b);
}

// The cell a key goes to from one cell, among the columns that are typed
// over and the rows of the page. `next` and `prev` are Tab and Shift+Tab,
// which go on to the row after or before at the end of a row. Nothing
// when there is no such cell.
export type Way = "left" | "right" | "up" | "down" | "next" | "prev";
export function neighbor(rows: number, columns: number, row: number, column: number, way: Way): [number, number] | null {
  if (row < 0 || column < 0) return null;
  switch (way) {
    case "left":
      return column > 0 ? [row, column - 1] : null;
    case "right":
      return column < columns - 1 ? [row, column + 1] : null;
    case "up":
      return row > 0 ? [row - 1, column] : null;
    case "down":
      return row < rows - 1 ? [row + 1, column] : null;
    case "next":
      return column < columns - 1 ? [row, column + 1] : row < rows - 1 ? [row + 1, 0] : null;
    case "prev":
      return column > 0 ? [row, column - 1] : row > 0 ? [row - 1, columns - 1] : null;
  }
}
