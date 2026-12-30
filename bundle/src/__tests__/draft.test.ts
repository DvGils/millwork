import { describe, expect, it } from "vitest";
import { onTopOf, ROW } from "../draft";

describe("a draft that was saved while it was filled in", () => {
  it("takes what the page made of it, and keeps what was changed since", () => {
    const sent = { "@start": "a", name: "bolt", note: "", place: { shelf: "1", box: "" } };
    const next = { "@start": "b", id: 7, name: "Bolt", note: "", place: { shelf: "1", box: "x" } };
    expect(onTopOf(next, sent, sent)).toEqual(next);
    expect(onTopOf(next, { ...sent, note: "big", place: { shelf: "2", box: "" } }, sent)).toEqual({
      "@start": "b",
      id: 7,
      name: "Bolt",
      note: "big",
      place: { shelf: "2", box: "x" },
    });
  });

  it("keeps each row of a list with the row it was", () => {
    const [a, b, c] = [{ "@row": 1, n: "a" }, { "@row": 2, n: "b" }, { n: "c" }];
    const sent = { "@start": "a", rows: [a, b, c] };
    const next = { "@start": "b", rows: ["a", "b", "c"].map((n, i) => ({ "@row": i, id: i + 10, n })) };
    const now = (rows: unknown[]) => (onTopOf(next, { ...sent, rows }, sent) as any)?.rows;
    const [A, B, C] = next.rows;
    // One changed, one added, one taken out, and two that changed places.
    expect(now([a, { ...b, n: "B!" }, c])).toEqual([A, { ...B, n: "B!" }, C]);
    expect(now([a, b, { n: "C!" }, { n: "d" }])).toEqual([A, B, { ...C, n: "C!" }, { n: "d" }]);
    expect(now([{ ...b, n: "B!" }, c])).toEqual([{ ...B, n: "B!" }, C]);
    expect(now([c, a, b])).toEqual([C, A, B]);
    expect(now([])).toEqual([]);
  });

  it("does not guess when the page has other rows than were sent", () => {
    const sent = { "@start": "a", rows: [{ n: "a" }], tags: ["x"] };
    const next = { "@start": "b", rows: [{ "@row": 0, n: "a" }, { "@row": 1, n: "z" }], tags: ["x", "y"] };
    expect(onTopOf(next, { ...sent, tags: ["x", "q"] }, sent)).toEqual({ ...next, tags: ["x", "q"] });
    expect(onTopOf(next, { ...sent, rows: [{ n: "b" }] }, sent)).toBeNull();
  });
});

describe("a draft on a start that someone else made", () => {
  const line = (n: number, id: number, name: string, amount: number) => ({ [ROW]: n, id, name, amount });
  const was = { city: "Utrecht", lines: [line(0, 1, "Apples", 1), line(1, 2, "Bread", 1)] };
  const held = { city: "Utrecht", lines: [{ ...was.lines[0], amount: 19 }, was.lines[1]] };

  it("keeps a change to a row when the rows are the same ones", () => {
    const now = { city: "Gouda", lines: was.lines };
    expect(onTopOf(now, held, was, false)).toEqual({ city: "Gouda", lines: held.lines });
  });

  it("does not put it on another row", () => {
    const now = { city: "Utrecht", lines: [line(0, 2, "Bread", 1), line(1, 3, "Dates", 1)] };
    expect(onTopOf(now, held, was, false)).toBeNull();
    // A list that nobody touched here is as it is there.
    expect(onTopOf(now, { ...was, city: "Gouda" }, was, false)).toEqual({ city: "Gouda", lines: now.lines });
  });

  it("knows a file by what it is, and takes it from the session there is", () => {
    const file = (id: string) => ({ id, name: "a.txt", size: 1, mime: "text/plain" });
    const at = (id: string, note: string) => ({ lines: [{ [ROW]: 0, slip: file(id), note }] });
    expect(onTopOf(at("new", ""), at("old", "typed"), at("old", ""), false)).toEqual(at("new", "typed"));
  });
});
