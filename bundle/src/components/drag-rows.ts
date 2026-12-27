// The arithmetic of dragging a row through lists of rows: which place the
// pointer means in a list, and what scrolls when the pointer is near an edge.

export interface Span {
  top: number;
  height: number;
}

// The place a held row would land in a list: the slot whose gap would be
// nearest to the row as it is held. `rows` are the other rows of the list,
// measured as the page shows them, `middle` is the height of the held
// row's middle, `held` is how high the row is and `between` the room
// between rows.
//
// The page shows the list with a gap open at `gapAt` when it has one, so a
// row at or after the gap is first counted as that much higher than it
// shows. A place is then the same with the gap as without, and does not
// flip as the gap opens. The gap at place i starts where row i starts, so
// the held row is nearer to place i + 1 once its middle is past the
// middle of that gap and row i taken together.
export function placeAt(rows: Span[], middle: number, held: number, between: number, gapAt: number | null): number {
  let n = 0;
  rows.forEach((row, i) => {
    const top = row.top - (gapAt !== null && i >= gapAt ? held + between : 0);
    if (top + (held + row.height + between) / 2 < middle) n++;
  });
  return n;
}

// How far to scroll this frame, for a pointer at `y` in something that
// shows from `top` to `bottom`: nothing in the middle, and more the
// nearer the pointer is to an edge.
export const EDGE = 48;
export function scrollBy(y: number, top: number, bottom: number): number {
  if (y < top + EDGE) return -Math.ceil(((top + EDGE - y) / EDGE) * 14);
  if (y > bottom - EDGE) return Math.ceil(((y - (bottom - EDGE)) / EDGE) * 14);
  return 0;
}

// Which sides of something that scrolls sideways a pointer means by coming
// near them. A grip lies at the edge of its list, which can be the edge of
// what scrolls, and a list can stand beside it, so being near a side is not
// enough. A side counts from when the pointer has been inside and well clear
// of it. A row that was picked up nearer to a side than that has to be
// carried on towards it, or to where the window ends. Once a side counts it
// counts for the rest of the drag.
export interface Sides {
  left: boolean;
  right: boolean;
}
interface Point {
  x: number;
  y: number;
}
const CARRIED = 16;
const END = 4;

// Where the pointer last went up or down more than sideways. What it is
// carried to a side is counted from there, so that a hand that drifts a
// little on its way down has not been carried anywhere.
export function turnOf(turn: Point, at: Point): Point {
  const down = Math.abs(at.y - turn.y);
  return down >= CARRIED && Math.abs(at.x - turn.x) < down / 2 ? at : turn;
}

export function sidesMeant(meant: Sides, at: Point, start: Point, turn: Point, box: { left: number; right: number }, window: number): Sides {
  const inside = (x: number) => x >= box.left && x <= box.right;
  const clear = (by: number) => inside(at.x) && by >= 2 * EDGE;
  const carried = (by: number) => inside(start.x) && by >= CARRIED && by >= Math.abs(at.y - turn.y) / 2;
  const left = clear(at.x - box.left) || carried(turn.x - at.x) || (inside(start.x) && at.x < start.x && at.x <= END);
  const right = clear(box.right - at.x) || carried(at.x - turn.x) || (inside(start.x) && at.x > start.x && at.x >= window - END);
  return { left: meant.left || left, right: meant.right || right };
}
