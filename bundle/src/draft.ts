// A form that was saved while it was being filled in. What was accepted is
// the page's now, which opens the form with it: with the id a new record got,
// say. What was changed by hand since stays on top of that.

type Row = Record<string, unknown>;

// Where a row of a list says which row of the form's start it is.
export const ROW = "@row";

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
const plain = (v: unknown): v is Row => typeof v === "object" && v !== null && !Array.isArray(v);

// The files in it by what they are, since another session has the same file
// under another id.
function nameless(v: unknown): unknown {
  if (Array.isArray(v)) return v.map(nameless);
  if (!plain(v)) return v;
  if (FILE.every((k) => k in v)) return FILE.slice(1).map((k) => v[k]);
  return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, nameless(x)]));
}
const FILE = ["id", "name", "size", "mime"];

// The draft put on the next start. What still is as it was accepted is as
// that start has it. Null when the rows of a list cannot be told apart any
// more, since the page has more or fewer of them than were sent. After a
// save, `own`, a row is the one at its place: the page answers with the rows
// it was sent. In a start that came about in another way they can be other
// rows, so a list has to be as it was.
export function onTopOf(next: Row, draft: Row, accepted: Row, own = true): Row | null {
  let known = true;

  const put = (held: unknown, was: unknown, now: unknown): unknown => {
    if (same(held, was)) return now;
    if (plain(held) && plain(was) && plain(now)) {
      const out: Row = { ...now };
      for (const name of Object.keys(held)) out[name] = name in now ? put(held[name], was[name], now[name]) : held[name];
      return out;
    }
    if (Array.isArray(held) && Array.isArray(was) && Array.isArray(now) && [...held, ...was].some(plain)) return rows(held, was, now);
    return held;
  };

  const rows = (held: unknown[], was: unknown[], now: unknown[]): unknown[] => {
    if (was.length !== now.length || !(own || same(nameless(was), nameless(now)))) {
      known = false;
      return held;
    }
    // A row is the one it was: left as it is, or by its place in the start,
    // or by its place in the list when none was taken out.
    const left = new Set(was.keys());
    const find = (fits: (row: unknown) => boolean) => [...left].find((n) => fits(was[n]));
    const found = held.map((row) => {
      const n = find((r) => same(r, row));
      if (n !== undefined) left.delete(n);
      return n;
    });
    return held.map((row, i) => {
      let n = found[i];
      if (n === undefined) {
        n = plain(row) && ROW in row ? find((r) => plain(r) && r[ROW] === row[ROW]) : undefined;
        if (n === undefined && held.length >= was.length && left.has(i)) n = i;
        if (n !== undefined) left.delete(n);
      }
      return n === undefined ? row : put(row, was[n], now[n]);
    });
  };

  const out = put(draft, accepted, next) as Row;
  return known ? out : null;
}
