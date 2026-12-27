import { describe, expect, it } from "vitest";
import { EDGE, placeAt, scrollBy, sidesMeant, turnOf } from "../components/drag-rows";

describe("the place a held row would land", () => {
  // Three rows of 40, with 8 between them, and a held row of 40.
  const rows = [
    { top: 0, height: 40 },
    { top: 48, height: 40 },
    { top: 96, height: 40 },
  ];
  const at = (middle: number) => placeAt(rows, middle, 40, 8, null);

  it("is the slot whose gap is nearest to the middle of the held row", () => {
    // A gap at place 0 would be from 0 to 40, at place 1 from 48 to 88.
    expect(at(20)).toBe(0);
    expect(at(43)).toBe(0);
    expect(at(45)).toBe(1);
    expect(at(68)).toBe(1);
    expect(at(93)).toBe(2);
    expect(at(500)).toBe(3);
    expect(placeAt([], 10, 40, 8, null)).toBe(0);
  });

  it("is the same with the gap open as without it", () => {
    for (const gapAt of [0, 1, 2, 3]) {
      // The rows from the gap on show 48 lower.
      const open = rows.map((row, i) => ({ ...row, top: row.top + (i >= gapAt ? 48 : 0) }));
      for (const middle of [-10, 20, 43, 45, 68, 93, 120, 500]) {
        expect(placeAt(open, middle, 40, 8, gapAt)).toBe(at(middle));
      }
    }
  });

  it("goes by how high each row is", () => {
    // A tall row is passed when the held row's middle is past half of both.
    const tall = [{ top: 0, height: 200 }];
    expect(placeAt(tall, 119, 40, 0, null)).toBe(0);
    expect(placeAt(tall, 121, 40, 0, null)).toBe(1);
  });
});

describe("scrolling near an edge", () => {
  it("is nothing in the middle and more toward an edge", () => {
    expect(scrollBy(300, 0, 600)).toBe(0);
    expect(scrollBy(EDGE - 1, 0, 600)).toBeLessThan(0);
    expect(scrollBy(600 - EDGE + 1, 0, 600)).toBeGreaterThan(0);
    expect(Math.abs(scrollBy(2, 0, 600))).toBeGreaterThan(Math.abs(scrollBy(40, 0, 600)));
  });
});

describe("sidesMeant", () => {
  const none = { left: false, right: false };
  const box = { left: 24, right: 366 };
  // The pointer is taken along these points, a few pixels at a time, as a
  // hand takes it, and the sides are looked at on the way.
  const taken = (points: [number, number][], inside = box) => {
    const start = { x: points[0][0], y: points[0][1] };
    let at = start;
    let turn = start;
    let sides = sidesMeant(none, at, start, turn, inside, 390);
    for (const [x, y] of points.slice(1)) {
      const from = at;
      const steps = Math.max(1, Math.ceil(Math.hypot(x - from.x, y - from.y) / 6));
      for (let i = 1; i <= steps; i++) {
        at = { x: from.x + ((x - from.x) * i) / steps, y: from.y + ((y - from.y) * i) / steps };
        turn = turnOf(turn, at);
        sides = sidesMeant(sides, at, start, turn, inside, 390);
      }
    }
    return sides;
  };

  it("counts a side once the pointer has been well clear of it", () => {
    expect(taken([[200, 0]])).toEqual({ left: true, right: true });
    expect(taken([[200, 0], [30, 0]])).toEqual({ left: true, right: true });
    // Pressed just clear of what is near the side, and drifting into it.
    for (const x of [76, 92, 110]) expect(taken([[x, 100], [x - 26, 270]]).left).toBe(false);
  });
  it("does not count the side a row was picked up at for a hand that drifts", () => {
    for (const drift of [0, 8, 14, 30]) expect(taken([[38, 100], [38 - drift, 220]]).left).toBe(false);
    // However far down it goes.
    expect(taken([[38, 0], [8, 600]]).left).toBe(false);
  });
  it("counts it for a row that is carried on to that side, also after it went down", () => {
    expect(taken([[38, 100], [13, 104]]).left).toBe(true);
    expect(taken([[38, 100], [36, 300], [11, 304]]).left).toBe(true);
    expect(taken([[352, 100], [354, 300], [380, 300]]).right).toBe(true);
  });
  it("counts it at the end of the window, for a row that has somewhere to go to it", () => {
    expect(taken([[20, 100], [3, 100]]).left).toBe(false);
    expect(taken([[26, 100], [3, 160]]).left).toBe(true);
    expect(taken([[3, 100], [3, 400]], { left: 0, right: 390 }).left).toBe(false);
  });
  it("counts no side for a list beside the strip until the pointer has been in it", () => {
    const strip = { left: 300, right: 900 };
    expect(taken([[38, 100], [5, 110]], strip)).toEqual(none);
    expect(taken([[38, 100], [320, 110]], strip)).toEqual({ left: false, right: true });
    expect(taken([[38, 100], [400, 110]], strip)).toEqual({ left: true, right: true });
  });
});
