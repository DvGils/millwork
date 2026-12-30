// The Sortable: rows a person drags into another order, or into another
// list of the same group.
//
// A drag is the tab's own until the row is dropped. The row that is held
// is taken out of its list and a copy of it follows the pointer, and a gap
// opens where it would land, in whichever list of its group the pointer is
// over. Dropped, the copy settles in the gap and the list it was dropped in
// tells the session. The session moves the row in its state, and the page
// it draws from that is where the row is: the copy stands in until then,
// and a session that left the row where it was gets it back there.
//
// With the keyboard a row moves one place at a time, with Alt and an arrow.
// Past the end of a list it goes into the next list of the group. Presses can
// be faster than the page is drawn, so the places they ask for meanwhile are
// told as one move.

import { Children, useEffect, useId, useRef, useSyncExternalStore, type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import { GripVerticalIcon } from "lucide-react";
import { cn } from "cn";
import type { Renderer } from "../render";
import { store } from "../store";
import { emit as tell } from "../ws";
import { t } from "../theme";
import { gapClass } from "./layout";
import { EDGE, placeAt, scrollBy, sidesMeant, turnOf, type Sides } from "./drag-rows";

// ------------------------------------------------------------- the drag

interface Drag {
  // The lists the row may be dropped in besides its own: those of this group.
  group: string | null;
  row: string;
  source: string;
  // The row's place in its own list, the others counted.
  from: number;
  // The room the row takes, which is the room the gap gives.
  height: number;
  // The list the row is over and its place there, or no list.
  over: string | null;
  at: number;
  // Dropped: the copy stands in until the page says where the row is.
  settled: boolean;
}

// One drag at a time, on the whole page. Every list draws from it.
let drag: Drag | null = null;
const listeners = new Set<() => void>();
function setDrag(next: Drag | null) {
  drag = next;
  for (const listener of listeners) listener();
}
// The drag as one list shows it: the row that is held when it is this
// list's, and the gap when the row is over this list. A list draws again
// when that changes, and not for a gap that moves in another list, which
// on a page of many rows is most of what happens while a row is held.
function shownIn(list: string): string {
  if (!drag) return "";
  const held = drag.source === list ? drag.row : "";
  const gap = drag.over === list ? `${drag.at}:${drag.height}` : "";
  return held || gap ? `${held}|${gap}` : "";
}
function watch(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
function useDrag(list: string): Drag | null {
  const shown = useSyncExternalStore(
    watch,
    () => shownIn(list),
    () => "",
  );
  return shown ? drag : null;
}

// How long the session is waited for. It says when it is done with a move,
// taken or not. This is for one that says nothing, with its connection gone
// or a question to the person open.
const ANSWER = 8000;

// Call back once the session is done with a move into `over` and the page
// shows what came of it, or when it has said nothing for so long. The answer
// is a function that stops waiting.
function answered(over: string, then: () => void, patience: number | null = ANSWER): () => void {
  let waited = 0;
  const stop = () => {
    window.clearTimeout(waited);
    window.removeEventListener("mw:moved", heard);
  };
  const done = () => {
    stop();
    then();
  };
  const heard = (ev: Event) => {
    if ((ev as CustomEvent<{ node: string }>).detail.node !== over) return;
    window.removeEventListener("mw:moved", heard);
    window.clearTimeout(waited);
    waited = window.setTimeout(done);
  };
  window.addEventListener("mw:moved", heard);
  if (patience !== null) waited = window.setTimeout(done, patience);
  return stop;
}

// The row to give the keyboard to once the page has it where it was moved,
// what it was before, and whether to say where it is, which is for a move by
// the keyboard. Once the session is done with the move it is over, however
// long that takes: a row that was left where it was, and is moved there later
// by someone else, is not followed.
interface Follow {
  row: string;
  from: string;
  say: boolean;
}
let refocus: Follow | null = null;
function bring(to: Follow, over: string) {
  refocus = to;
  const done = () => {
    if (refocus === to) refocus = null;
  };
  answered(over, done, null);
}

const rowOf = (id: string) => document.querySelector<HTMLElement>(`[data-sortable-row="${CSS.escape(id)}"]`);
const gripOf = (row: HTMLElement) => row.querySelector<HTMLElement>(":scope > [data-sortable-grip]") ?? row;

// Give the keyboard to a row, unless the person has taken it elsewhere
// since: it is nowhere, as it is once the row that had it is out of sight,
// or still on that row.
function focusRow(id: string, from: string, how: FocusOptions) {
  const row = rowOf(id);
  const at = document.activeElement;
  const was = rowOf(from);
  if (row && (!at || at === document.body || (was && at === gripOf(was)))) gripOf(row).focus(how);
}

// A press that may become a drag is under way. One at a time: a second
// finger on another row would otherwise carry the first one's row.
let pressing = false;

// The rows of a list as the page has them, to tell whether they changed.
// The store hands out a new array with each change to the list, of its
// label say, so the ids are what is held against each other.
const rowsNow = (id: string) => (store.snapshot(id)?.children ?? []).join("\n");

const listOf = (id: string) => document.querySelector<HTMLElement>(`[data-sortable="${CSS.escape(id)}"]`);
const rowsOf = (list: HTMLElement) => Array.from(list.querySelectorAll<HTMLElement>(":scope > [data-sortable-row]"));

// The lists a row of `source` may be dropped in: its own, and those of
// its group that take rows. A list inside the row itself is none of them.
function listsFor(source: string, group: string | null, row: string): HTMLElement[] {
  const all = Array.from(document.querySelectorAll<HTMLElement>("[data-sortable]"));
  return all.filter((list) => {
    if (list.dataset.sortable === source) return true;
    if (list.dataset.sortable!.startsWith(`${row}/`)) return false;
    return group !== null && list.dataset.group === group && list.dataset.takes !== "false" && list.dataset.disabled !== "true";
  });
}

// What scrolls down under a point: the nearest thing above it that has more
// than it shows, or the window.
function scrollerAt(x: number, y: number): Element {
  for (let up = document.elementFromPoint(x, y); up && up !== document.body; up = up.parentElement) {
    const flow = getComputedStyle(up).overflowY;
    if ((flow === "auto" || flow === "scroll") && up.scrollHeight > up.clientHeight) return up;
  }
  return document.scrollingElement ?? document.documentElement;
}

// What can scroll sideways around the lists a row may go into, the inner
// ones first: a board that is wider than the page.
function stripsAround(lists: HTMLElement[]): HTMLElement[] {
  const seen = new Set<HTMLElement>();
  const strips: HTMLElement[] = [];
  for (const list of lists) {
    for (let up = list.parentElement; up && up !== document.body && !seen.has(up); up = up.parentElement) {
      seen.add(up);
      const flow = getComputedStyle(up).overflowX;
      if (flow === "auto" || flow === "scroll") strips.push(up);
    }
  }
  return strips;
}

// A strip as a drag has it: the sides the pointer means, and what the strip's
// own style says of how it scrolls.
interface Strip {
  el: HTMLElement;
  sides: Sides;
  snap: string;
  how: string;
}

// Scroll a strip for a row that is held at a side of it or past it, unless
// what it is held over is a list that is not in it. Within the strip that is
// only a list the pointer is really on: the row can be nearest to one that
// stands under the strip.
const FASTEST = 20;
function scrollAside(strips: Strip[], x: number, y: number, over: HTMLElement | null): boolean {
  const across = strips.filter(({ el }) => {
    const box = el.getBoundingClientRect();
    return y >= box.top && y <= box.bottom;
  });
  for (const { el, sides } of across.length ? across : strips) {
    if (el.scrollWidth <= el.clientWidth) continue;
    const box = el.getBoundingClientRect();
    if (over && !el.contains(over)) {
      const other = over.getBoundingClientRect();
      if (x < box.left || x > box.right || (y >= other.top && y <= other.bottom)) continue;
    }
    const by = Math.max(-FASTEST, Math.min(FASTEST, scrollBy(x, box.left, box.right)));
    if (!(by < 0 ? sides.left : by > 0 && sides.right)) continue;
    const before = el.scrollLeft;
    el.scrollLeft += by;
    if (el.scrollLeft !== before) return true;
  }
  return false;
}

// A press that is for what it landed on, in a row that is dragged by all
// of it: a button in the row, a field. A card that is pressed as a whole is
// none of these. A press that moves carries it, and one that does not is
// the card's.
const PRESSED = "button, a, input, textarea, select, label, summary, [role=combobox], [role=slider], [data-press], [contenteditable=true]";

// A press on a row's grip, or on a row that is dragged by all of it. With
// a finger on such a row, which is also how the page under it is scrolled,
// the row is held by resting the finger on it for a moment.
const HOLD = 300;

// The press that carried a row is no click on what it ends on, a card that
// opens say, also when the row was put back before the button came up. A
// click that is no longer waited for is let through.
function noClick(pointer: number) {
  const swallow = (ev: Event) => {
    // One that a script makes is not from this press.
    if (!ev.isTrusted) return;
    ev.preventDefault();
    ev.stopPropagation();
  };
  const stop = () => {
    window.removeEventListener("click", swallow, true);
    window.removeEventListener("pointerdown", stop, true);
    window.removeEventListener("keydown", key, true);
    window.removeEventListener("pointerup", up, true);
    window.removeEventListener("pointercancel", up, true);
  };
  const up = (ev: PointerEvent) => {
    // The click comes right behind it.
    if (ev.pointerId === pointer) window.setTimeout(stop);
  };
  const key = (ev: KeyboardEvent) => {
    if (ev.key !== "Escape") stop();
  };
  window.addEventListener("click", swallow, true);
  window.addEventListener("pointerdown", stop, true);
  window.addEventListener("keydown", key, true);
  window.addEventListener("pointerup", up, true);
  window.addEventListener("pointercancel", up, true);
}

function begin(e: ReactPointerEvent<HTMLElement>, list: string, group: string | null, row: string, byAll: boolean) {
  if (e.button !== 0 || drag || pressing) return;
  const rowEl = (e.currentTarget as HTMLElement).closest<HTMLElement>("[data-sortable-row]");
  if (!rowEl) return;
  pressing = true;
  const pointer = e.pointerId;
  const startX = e.clientX;
  const startY = e.clientY;
  let x = startX;
  let y = startY;
  let copy: HTMLElement | null = null;
  let offX = 0;
  let offY = 0;
  let frame = 0;
  let hold = 0;
  // What scrolls sideways while the row is held, and where the pointer last
  // went up or down.
  let strips: Strip[] = [];
  let turn = { x: startX, y: startY };
  const resting = byAll && e.pointerType === "touch";
  let stopWatching = () => {};

  // Where across the page the pointer is for a list: held within the strips
  // the list is in, which show no more of it than that.
  const seenAt = (list: HTMLElement): number => {
    let at = x;
    for (const { el } of strips) {
      if (!el.contains(list)) continue;
      const box = el.getBoundingClientRect();
      at = Math.max(box.left, Math.min(box.right, at));
    }
    return at;
  };

  // Where the row would land for a pointer at (x, y), put in the drag.
  const place = () => {
    const d = drag;
    if (!d || d.settled) return;
    // The list the pointer is over, the innermost of them. Above or below
    // every list it is the nearest one in that column, so a row can be let
    // go under the last row of a short list, where the list itself has
    // ended. Beside every list it is none, and the row goes back.
    const lists = listsFor(d.source, d.group, d.row).map((el) => ({ el, x: seenAt(el) }));
    const nearest = (from: typeof lists) => {
      let over: HTMLElement | null = null;
      let off = Infinity;
      for (const { el, x: at } of from) {
        const box = el.getBoundingClientRect();
        if (at < box.left - 8 || at > box.right + 8) continue;
        const away = y < box.top ? box.top - y : y > box.bottom ? y - box.bottom : 0;
        if (away < off || away === 0) {
          over = el;
          off = away;
        }
      }
      return over;
    };
    // A list that is out of sight in its strip lies under whatever stands
    // beside the strip, and is not what the pointer is over there. With
    // nothing beside it, a little past the side is at the side.
    const over = nearest(lists.filter((l) => l.x === x)) ?? nearest(lists.filter((l) => l.x !== x && Math.abs(l.x - x) <= EDGE));
    if (!over) {
      if (d.over !== null) setDrag({ ...d, over: null });
      return;
    }
    const id = over.dataset.sortable!;
    let at: number;
    if (id === d.source && over.dataset.reorder === "false") {
      // The rows keep their order, so back in its own list is back in its place.
      at = d.from;
    } else {
      const rows = rowsOf(over).filter((r) => r.dataset.sortableRow !== d.row);
      const spans = rows.map((r) => {
        const box = r.getBoundingClientRect();
        return { top: box.top, height: box.height };
      });
      const between = parseFloat(getComputedStyle(over).rowGap) || 0;
      at = placeAt(spans, y - offY + d.height / 2, d.height, between, d.over === id ? d.at : null);
    }
    if (d.over !== id || d.at !== at) setDrag({ ...d, over: id, at });
  };

  const follow = () => {
    if (copy) copy.style.transform = `translate(${x - offX}px, ${y - offY}px)`;
  };

  // What the pointer means by where it went, looked at as it goes: a quick
  // hand is at the other side of a strip by the next frame.
  const aim = (at: { x: number; y: number }) => {
    turn = turnOf(turn, at);
    for (const strip of strips) {
      strip.sides = sidesMeant(strip.sides, at, { x: startX, y: startY }, turn, strip.el.getBoundingClientRect(), window.innerWidth);
    }
  };

  // While the pointer is near an edge of what scrolls, that scrolls.
  const scroll = () => {
    frame = 0;
    if (!drag || drag.settled) return;
    const scroller = scrollerAt(x, y);
    const whole = scroller === (document.scrollingElement ?? document.documentElement);
    const box = whole ? { top: 0, bottom: window.innerHeight } : scroller.getBoundingClientRect();
    const by = scrollBy(y, box.top, box.bottom);
    const before = scroller.scrollTop;
    if (by) scroller.scrollTop += by;
    const aside = scrollAside(strips, x, y, drag.over === null ? null : listOf(drag.over));
    if (aside || scroller.scrollTop !== before) place();
    frame = requestAnimationFrame(scroll);
  };

  const lift = () => {
    const box = rowEl.getBoundingClientRect();
    offX = startX - box.left;
    offY = startY - box.top;
    copy = document.createElement("div");
    copy.className = "mw-sortable-copy";
    copy.setAttribute("aria-hidden", "true");
    copy.style.width = `${box.width}px`;
    copy.style.height = `${box.height}px`;
    const inner = rowEl.cloneNode(true) as HTMLElement;
    // A copy to look at: nothing in it is found by its id or its node.
    for (const el of [inner, ...Array.from(inner.querySelectorAll<HTMLElement>("[id], [data-node], [data-sortable], [data-sortable-row]"))]) {
      el.removeAttribute("id");
      el.removeAttribute("data-node");
      el.removeAttribute("data-sortable");
      el.removeAttribute("data-sortable-row");
    }
    copy.appendChild(inner);
    document.body.appendChild(copy);
    // The copy takes the pointer, so the pointer shows the copy's hand
    // wherever it goes. A class on the page for that would have every
    // element of the page styled anew, which on a long page is a pause as
    // the row is picked up.
    try {
      copy.setPointerCapture(pointer);
    } catch {
      // A pointer that is gone already has nothing to take.
    }
    // One that comes to rest at a column each time would not be moved by
    // less than a column.
    strips = stripsAround(listsFor(list, group, row)).map((el) => {
      const strip = { el, sides: { left: false, right: false }, snap: el.style.scrollSnapType, how: el.style.scrollBehavior };
      el.style.scrollSnapType = "none";
      el.style.scrollBehavior = "auto";
      return strip;
    });
    aim({ x: startX, y: startY });
    noClick(pointer);
    const rows = rowsOf(listOf(list)!);
    const from = rows.findIndex((r) => r.dataset.sortableRow === row);
    setDrag({ group, row, source: list, from, height: box.height, over: list, at: from, settled: false });
    follow();
    // The page may change the list while one of its rows is held, for what
    // someone else did say. The row stays in the hand for as long as the
    // list has it, and its place is looked up again once the list is drawn.
    stopWatching = store.subscribe(list, () => {
      if (!drag || drag.settled) return;
      const now = (store.snapshot(list)?.children ?? []).indexOf(row);
      if (now < 0) {
        end();
        return;
      }
      if (now !== drag.from) setDrag({ ...drag, from: now });
      requestAnimationFrame(place);
    });
    frame = requestAnimationFrame(scroll);
  };

  const stop = () => {
    window.removeEventListener("pointermove", onMove);
    window.removeEventListener("pointerup", onUp);
    window.removeEventListener("pointercancel", onCancel);
    window.removeEventListener("keydown", onKey, true);
    window.removeEventListener("touchmove", noScroll);
    window.removeEventListener("blur", onBlur);
    window.removeEventListener("dragstart", noText, true);
    document.removeEventListener("selectstart", noSelect);
    window.clearTimeout(hold);
    pressing = false;
    if (frame) cancelAnimationFrame(frame);
    frame = 0;
    stopWatching();
  };

  // The drag is over, and the row shows where the page has it. The copy
  // goes at once when the row is where it was dropped. A row that is
  // still where it was held, let go beside every list or left there by
  // the session, has the copy go back to it first.
  const end = (back = false) => {
    stop();
    const was = copy;
    copy = null;
    if (drag) setDrag(null);
    for (const { el, snap, how } of strips) {
      el.style.scrollSnapType = snap;
      el.style.scrollBehavior = how;
    }
    strips = [];
    if (!was) return;
    const home = back ? rowOf(row) : null;
    if (!home) {
      was.remove();
      return;
    }
    // The row shows again as the drag ends, which is by the next frame.
    requestAnimationFrame(() => {
      // The keyboard was on the grip, which was out of sight with its row.
      focusRow(row, row, { preventScroll: true });
      const box = home.getBoundingClientRect();
      was.classList.add("mw-sortable-settled");
      was.style.transform = `translate(${box.left}px, ${box.top}px)`;
      window.setTimeout(() => was.remove(), 140);
    });
  };

  const drop = () => {
    const d = drag;
    if (!d || d.over === null || (d.over === d.source && d.at === d.from)) {
      end(true);
      return;
    }
    stop();
    setDrag({ ...d, settled: true });
    // The copy settles in the gap, and stays until the page has the row.
    const gap = listOf(d.over)?.querySelector<HTMLElement>(":scope > [data-sortable-gap]");
    if (copy && gap) {
      const box = gap.getBoundingClientRect();
      copy.classList.add("mw-sortable-settled");
      copy.style.transform = `translate(${box.left}px, ${box.top}px)`;
    }
    const over = d.over;
    tell(over, "move", { key: d.row, source: d.source, to: d.at });
    // The keyboard goes with the row, to where the page puts it.
    bring({ row: `${over}/${d.row.slice(d.source.length + 1)}`, from: d.row, say: false }, over);
    const was = { source: rowsNow(d.source), over: rowsNow(over) };
    const changed = () => rowsNow(d.source) !== was.source || rowsNow(over) !== was.over;
    const finish = (back: boolean) => {
      stopWaiting();
      stopSource();
      stopOver();
      end(back);
    };
    // The page has the rows in another order: the row is where it is.
    const drawn = () => {
      if (changed()) finish(false);
    };
    const stopSource = store.subscribe(d.source, drawn);
    const stopOver = store.subscribe(over, drawn);
    // Rows that are as they were once the session is done with the move
    // mean the row was left where it was.
    const stopWaiting = answered(over, () => finish(!changed()));
  };

  // A held row is the finger's to carry, and the page under it stays put.
  const noScroll = (ev: TouchEvent) => {
    if (drag) ev.preventDefault();
  };
  const onMove = (ev: PointerEvent) => {
    if (ev.pointerId !== pointer) return;
    if (ev.pointerType === "mouse" && ev.buttons === 0) {
      // The button came up where this window did not see it.
      if (!drag?.settled) end(true);
      return;
    }
    x = ev.clientX;
    y = ev.clientY;
    if (!drag) {
      const far = Math.hypot(x - startX, y - startY);
      if (resting) {
        // A finger that moves before the row is held is scrolling the page.
        if (far > 8) end();
        return;
      }
      // A press that hardly moves is a press, and no drag.
      if (far < 6) return;
      lift();
    }
    if (drag?.settled) return;
    aim({ x, y });
    follow();
    place();
  };
  const onUp = (ev: PointerEvent) => {
    if (ev.pointerId !== pointer) return;
    if (!drag) end();
    else if (!drag.settled) drop();
  };
  const onCancel = (ev: PointerEvent) => {
    if (ev.pointerId === pointer && !drag?.settled) end(true);
  };
  // A press that carries a row marks no text on its way.
  const noSelect = (ev: Event) => ev.preventDefault();
  // Nor does it carry the text that was marked before it, which a browser
  // makes a drag of its own.
  const noText = (ev: Event) => ev.preventDefault();
  // The window is left with a row held, for another one say.
  const onBlur = () => {
    if (!drag?.settled) end(true);
  };
  const onKey = (ev: KeyboardEvent) => {
    if (ev.key !== "Escape" || !drag || drag.settled) return;
    // The key puts the row back, and is for nothing else on the page.
    ev.preventDefault();
    ev.stopPropagation();
    end(true);
  };
  window.addEventListener("pointermove", onMove);
  window.addEventListener("pointerup", onUp);
  window.addEventListener("pointercancel", onCancel);
  window.addEventListener("keydown", onKey, true);
  window.addEventListener("blur", onBlur);
  window.addEventListener("dragstart", noText, true);
  document.addEventListener("selectstart", noSelect);
  if (resting) {
    window.addEventListener("touchmove", noScroll, { passive: false });
    hold = window.setTimeout(() => {
      if (!drag) lift();
    }, HOLD);
  }
}

// The row that is being moved with the keyboard, what it is once it is there,
// and the places it is asked to go on by while the page has yet to show the
// move before: down counted up, and up counted down.
let stepping: { row: string; then: string; more: number } | null = null;

// A place up or down with the keyboard. Each press counts. A key that is
// held down asks again and again for as long as it is, so it is heard only
// when the page shows the move before, and the row stops where it is seen
// to be when the key comes up.
function step(list: string, row: string, by: -1 | 1, held: boolean) {
  if (!stepping || (row !== stepping.row && row !== stepping.then)) walk(list, row, by);
  else if (!held) stepping.more += by;
}

// Move a row by so many places, worked out from the page as it is. It goes
// to the end of its list at most, and from there into the next list of the
// group that takes rows, and what is left of the way follows once the page
// shows it there.
function walk(list: string, row: string, by: number) {
  stepping = null;
  const here = listOf(list);
  const ids = here ? rowsOf(here).map((r) => r.dataset.sortableRow) : [];
  const at = ids.indexOf(row);
  if (!here || at < 0 || !by) return;
  const way = Math.sign(by);
  const last = way < 0 ? 0 : ids.length - 1;
  let over = list;
  let to: number;
  let gone: number;
  if (at !== last) {
    if (here.dataset.reorder === "false") return;
    to = way < 0 ? Math.max(last, at + by) : Math.min(last, at + by);
    gone = to - at;
  } else {
    const group = here.dataset.group;
    if (group === undefined) return;
    const lists = listsFor(list, group, row);
    let at = lists.indexOf(here) + way;
    // One in a tab that is closed is passed over: the row would be gone.
    while (lists[at] && !lists[at].checkVisibility()) at += way;
    const next = lists[at];
    if (!next) return;
    over = next.dataset.sortable!;
    to = way < 0 ? rowsOf(next).length : 0;
    gone = way;
  }
  const then = `${over}/${row.slice(list.length + 1)}`;
  const now = { row, then, more: by - gone };
  stepping = now;
  bring({ row: then, from: row, say: true }, over);
  tell(over, "move", { key: row, source: list, to });
  answered(over, () => {
    if (stepping !== now) return;
    stepping = null;
    // A row that was left where it was goes no further.
    const rows = store.snapshot(over)?.children ?? [];
    if (over !== list ? rows.includes(then) : rows.indexOf(row) !== at) walk(over, then, now.more);
  });
}

// ------------------------------------------------------------- the list

export const Sortable: Renderer = ({ node, props, children }) => {
  const d = useDrag(node.id);
  const group = typeof props.group === "string" ? props.group : null;
  const disabled = Boolean(props.disabled);
  // A list with no handler has nobody to tell of a row dropped in it, so
  // it takes none and its rows keep their order. They may still leave.
  const heard = Boolean(props.on_move);
  const reorder = heard && props.reorder !== false;
  const takes = heard && props.takes !== false;
  const handle = props.handle !== false;
  const ids = node.children;
  const rows = Children.toArray(children);
  // A row can be held when it has somewhere to go.
  const movable = !disabled && (reorder || group !== null);
  const said = useRef<HTMLSpanElement>(null);
  const name = useId();

  // The keyboard goes with the row it moved, to where the page has it now.
  useEffect(() => {
    if (!refocus || !ids.includes(refocus.row)) return;
    const { row, from, say } = refocus;
    refocus = null;
    focusRow(row, from, { preventScroll: !say });
    if (say && said.current) {
      const words = { n: ids.indexOf(row) + 1, of: ids.length, list: String(props.label ?? "") };
      said.current.textContent = props.label ? t("row_moved_in", words) : t("row_moved", words);
    }
  }, [ids, props.label]);

  const here = d !== null && d.over === node.id;
  const gap = here ? <div key="mw-gap" role="none" aria-hidden="true" data-sortable-gap="" className="mw-sortable-gap" style={{ height: d.height }} /> : null;
  const shown: ReactNode[] = [];
  let others = 0;
  ids.forEach((id, i) => {
    const held = d !== null && d.row === id && d.source === node.id;
    if (here && !held && others === d.at) shown.push(gap);
    if (!held) others += 1;
    const keys = (e: ReactKeyboardEvent<HTMLElement>) => {
      if (!e.altKey || (e.key !== "ArrowUp" && e.key !== "ArrowDown") || e.target !== e.currentTarget) return;
      e.preventDefault();
      step(node.id, id, e.key === "ArrowUp" ? -1 : 1, e.repeat);
    };
    const press = (e: ReactPointerEvent<HTMLElement>) => {
      // A press in a list inside this row is that list's.
      if ((e.target as HTMLElement).closest("[data-sortable]")?.getAttribute("data-sortable") !== node.id) return;
      if (!handle && (e.target as HTMLElement).closest(PRESSED)) return;
      begin(e, node.id, group, id, !handle);
    };
    const gripped = movable && handle;
    shown.push(
      <div
        key={id}
        role="listitem"
        data-sortable-row={id}
        className={cn("mw-sortable-row", gripped && "mw-sortable-gripped", held && "hidden", movable && !handle && "cursor-grab select-none")}
        {...(movable && !handle ? { tabIndex: 0, onPointerDown: press, onKeyDown: keys, "aria-keyshortcuts": "Alt+ArrowUp Alt+ArrowDown" } : {})}
      >
        {gripped ? (
          <button
            type="button"
            data-sortable-grip=""
            aria-label={t("move_row")}
            aria-describedby={`${name}-${i}`}
            aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown"
            className="mw-sortable-grip"
            onPointerDown={press}
            onKeyDown={keys}
          >
            <GripVerticalIcon className="size-4" />
          </button>
        ) : null}
        <div id={`${name}-${i}`} className="mw-sortable-held">
          {rows[i]}
        </div>
      </div>,
    );
  });
  if (here && others <= d.at) shown.push(gap);
  const none = others === 0 && !here;

  return (
    <>
      <div
        role="list"
        aria-label={props.label ? String(props.label) : undefined}
        data-sortable={node.id}
        data-group={group ?? undefined}
        data-takes={takes ? undefined : "false"}
        data-reorder={reorder ? undefined : "false"}
        data-disabled={disabled ? "true" : undefined}
        className={cn("mw-sortable flex flex-col", gapClass(props.gap ?? 2), props.cls as string)}
      >
        {shown}
        {none ? (
          <div role="listitem" className="mw-sortable-empty">
            {props.empty ? String(props.empty) : null}
          </div>
        ) : null}
      </div>
      <span ref={said} aria-live="polite" className="mw-said" />
    </>
  );
};
