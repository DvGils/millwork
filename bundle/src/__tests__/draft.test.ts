import { describe, expect, it } from "vitest";
import { onTopOf } from "../draft";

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
