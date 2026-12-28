// A row of texts and controls on a phone, which goes on to a next line when it is
// full. CSS breaks a line by the widths things would like to have, before
// anything gives way, so a field and its button that fit beside each other
// would come apart. Whether a row is full shows on one line alone: its
// things have given way as far as they can, and still take more than there
// is. So that is measured, and a row that is not full is laid out as if it
// could not wrap. On a wider screen nothing is measured and nothing wraps.

import { useLayoutEffect, useSyncExternalStore, type RefObject } from "react";

const FULL = "data-full";
// A place that is made to scroll sideways, and a header, which has the
// height of one line.
const ONE_LINE = '[data-slot^="scroll-area"], [class*="overflow-x-"], [data-slot="header"]';
const due = new Set<HTMLElement>();

// What stands in the row. Each node has a wrapper that takes no part in the
// layout.
const things = (row: HTMLElement) => Array.from(row.children).flatMap((at) => Array.from(at.children));

const px = (length: string) => parseFloat(length) || 0;

function placeOf(row: HTMLElement): HTMLElement | null {
  let at = row.parentElement;
  while (at && getComputedStyle(at).display === "contents") at = at.parentElement;
  return at;
}

// How much more than its box a thing needs for a row inside it that stays on
// one line, however deep in stacks that row sits. One that wraps by itself
// is measured by itself, and what clips or scrolls needs no more than it has.
function missing(el: HTMLElement): number {
  const style = getComputedStyle(el);
  if (!el.matches("[data-box]") || style.display !== "flex" || style.overflowX !== "visible") return 0;
  if (!style.flexDirection.startsWith("row")) {
    const inside = things(el).filter((at): at is HTMLElement => at instanceof HTMLElement && !at.matches(".mw-row-auto"));
    return Math.max(0, ...inside.map(missing));
  }
  if (style.flexWrap !== "nowrap") return 0;
  const edges = el.offsetWidth - el.clientWidth + px(style.paddingLeft) + px(style.paddingRight);
  return Math.max(0, taken(el).width + edges - el.getBoundingClientRect().width);
}

// How much of a line the things in a row take, each with its margins. From
// end to end, since what does not fit sticks out on the left as well in a
// row that starts from its end or its middle. A row among them can need
// more than the box it was given, and that counts too.
function taken(row: HTMLElement): { width: number; count: number } {
  let from = Infinity;
  let to = -Infinity;
  let more = 0;
  let count = 0;
  for (const el of things(row)) {
    const own = getComputedStyle(el);
    const box = el.getBoundingClientRect();
    // Not what lies outside the line: a select keeps a hidden input beside it.
    if (!box.width || own.position === "absolute" || own.position === "fixed") continue;
    if (el instanceof HTMLElement) more += missing(el);
    from = Math.min(from, box.left - px(own.marginLeft));
    to = Math.max(to, box.right + px(own.marginRight));
    count += 1;
  }
  return { width: count ? to - from + more : 0, count };
}

// How much wider than when it was found full a row's place has to be before
// the row is looked at again. A row that wraps can be less high than one
// that squeezes a text, which can take a scrollbar away and make the place
// wider by just that. Without this the row would go back and forth.
const SCROLLBAR = 20;
const fullAt = new WeakMap<HTMLElement, number>();

function isFull(row: HTMLElement, was: boolean): boolean {
  const style = getComputedStyle(row);
  // A class of the app's may make it a column, a grid or a strip to scroll.
  if (style.display !== "flex" || !style.flexDirection.startsWith("row") || style.overflowX !== "visible") return false;
  const place = placeOf(row);
  if (!place || row.closest(ONE_LINE)) return false;
  const around = getComputedStyle(place);
  const inside = place.clientWidth - px(around.paddingLeft) - px(around.paddingRight);
  const before = fullAt.get(row);
  if (was && before !== undefined && inside > before && inside <= before + SCROLLBAR) return true;
  const { width, count } = taken(row);
  if (count < 2) return false;
  // A dialog that opens is drawn smaller than it is.
  const scale = row.getBoundingClientRect().width / row.offsetWidth || 1;
  // A row can be wider than its place, which is then what there is.
  const wide = Math.min(row.offsetWidth, inside - px(style.marginLeft) - px(style.marginRight));
  const edges = row.offsetWidth - row.clientWidth + px(style.paddingLeft) + px(style.paddingRight);
  const full = width / scale > wide - edges + 1;
  if (full) fullAt.set(row, inside);
  return full;
}

// All that are due at once, first what is written and then what is read, so
// that a page of many rows is laid out once and not once for each.
function measure() {
  for (const row of due) {
    // With the rows in it, whose widths go by theirs.
    for (const inner of row.querySelectorAll<HTMLElement>(".mw-row-auto")) due.add(inner);
  }
  // A row that does not show has no width to go by, and stays as it was.
  const rows = Array.from(due).filter((row) => row.isConnected && row.clientWidth > 0);
  due.clear();
  // It keeps its height while it is on one line, or a page that is scrolled
  // to its end would jump.
  const were = rows.filter((row) => row.hasAttribute(FULL));
  const wrapped = new Set(were);
  const heights = were.map((row) => row.offsetHeight);
  were.forEach((row, i) => {
    row.style.height = `${heights[i]}px`;
    row.removeAttribute(FULL);
  });
  // The rows further out first: one that wraps leaves more to the ones in it.
  const depths = new Map<number, HTMLElement[]>();
  for (const row of rows) {
    let depth = 0;
    for (let at = row.parentElement?.closest(".mw-row-auto"); at; at = at.parentElement?.closest(".mw-row-auto")) depth += 1;
    const level = depths.get(depth);
    if (level) level.push(row);
    else depths.set(depth, [row]);
  }
  for (const depth of Array.from(depths.keys()).sort((a, b) => a - b)) {
    const level = depths.get(depth) ?? [];
    const full = level.map((row) => isFull(row, wrapped.has(row)));
    level.forEach((row, i) => row.toggleAttribute(FULL, full[i]));
  }
  for (const row of were) row.style.height = "";
}

// Narrower than where the second count of a grid begins, `md`. The page
// listens once for all its rows, so that they are drawn and measured
// together when the window changes from the one to the other.
let narrow: MediaQueryList | undefined;
const rowsTold = new Set<() => void>();
function phone(): MediaQueryList {
  if (!narrow) {
    narrow = window.matchMedia("(max-width: 767px)");
    narrow.addEventListener("change", () => rowsTold.forEach((tell) => tell()));
  }
  return narrow;
}
const whenPhone = (tell: () => void) => {
  rowsTold.add(tell);
  return () => void rowsTold.delete(tell);
};
const isPhone = () => phone().matches;

let frame = 0;
let soon = false;

// `drawn` is the row's classes, which its gap is among: another gap is
// another width.
export function useWrapWhenFull(ref: RefObject<HTMLElement | null>, auto: boolean, children: unknown, drawn: string) {
  const on = useSyncExternalStore(whenPhone, isPhone) && auto;
  useLayoutEffect(() => {
    const row = ref.current;
    if (!on || !row) return;
    return () => row.removeAttribute(FULL);
  }, [ref, on]);
  useLayoutEffect(() => {
    const row = ref.current;
    if (!on || !row) return;
    // The widths of what is watched. A change of height alone, of a text
    // above the row that grows by a line, is nothing to a row.
    const widths = new WeakMap<Element, number>();
    const watchAll = () => {
      for (const el of [placeOf(row), row, ...things(row)]) {
        if (!el || widths.has(el)) continue;
        widths.set(el, -1);
        watch.observe(el, { box: "border-box" });
      }
    };
    // In the next frame: a row that changed its height in here would be
    // reported to the page as a loop.
    const watch = new ResizeObserver((entries) => {
      watchAll();
      let changed = false;
      for (const { target, borderBoxSize } of entries) {
        const width = borderBoxSize[0].inlineSize;
        changed ||= widths.get(target) !== width;
        widths.set(target, width);
      }
      if (!changed) return;
      due.add(row);
      frame ||= requestAnimationFrame(() => {
        frame = 0;
        measure();
      });
    });
    watchAll();
    // Before the page is painted, once every row of this drawing is there.
    due.add(row);
    if (!soon) {
      soon = true;
      queueMicrotask(() => {
        soon = false;
        measure();
      });
    }
    return () => {
      watch.disconnect();
      due.delete(row);
    };
  }, [ref, on, children, drawn]);
}
