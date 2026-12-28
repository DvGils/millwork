// Finding a component on the page by the id of its node, for what the
// server asks of one: the keyboard put in it, a highlight drawn over it.
//
// The wrapper every node is drawn in carries the node's id. It takes no
// room on the page itself, so what is acted on is inside it. A part that
// its parent draws itself, a tab's trigger or an accordion's item, carries
// the id on its own element. A field of a form carries its pointer, and a
// row of a table or a mark of a chart the name of the part it is.

// What the keyboard can be in.
export const FOCUSABLE = "input, textarea, select, button, a[href], [tabindex]:not([tabindex='-1'])";

// The elements a node is on the page as, or a field of a form in it, or a
// part of it by its name. None for a node that is hidden or not on the
// page, and for a part that is not drawn. A part of a chart is drawn in
// SVG, which is measured and brought into view as any element is.
export function elementsOf(id: string, field?: string, part?: string): HTMLElement[] {
  const out: HTMLElement[] = [];
  for (const holder of Array.from(document.querySelectorAll<HTMLElement>(`[data-node="${CSS.escape(id)}"]`))) {
    if (holder.style.display === "none") continue;
    if (part !== undefined) {
      out.push(...Array.from(holder.querySelectorAll<HTMLElement>(`[data-part="${CSS.escape(part)}"]`)));
    } else if (field !== undefined) {
      const inside = holder.querySelector<HTMLElement>(`[data-field="${CSS.escape(field)}"]`);
      if (inside) out.push(inside);
    } else if (holder.style.display === "contents") {
      for (const child of Array.from(holder.children)) if (child instanceof HTMLElement) out.push(child);
    } else {
      out.push(holder);
    }
  }
  return out;
}

// Put the keyboard in a node, or in a field of a form in it: in the first
// thing inside that takes it. One that is disabled or not on the screen is
// passed over for the next, so a card whose first field cannot be typed in
// gives it to the second. False when nothing took it.
export function focusNode(id: string, field?: string): boolean {
  for (const holder of elementsOf(id, field)) {
    const inside = [...(holder.matches(FOCUSABLE) ? [holder] : []), ...Array.from(holder.querySelectorAll<HTMLElement>(FOCUSABLE))];
    for (const element of inside) {
      if (element.matches(":disabled") || element.getClientRects().length === 0) continue;
      element.focus();
      if (document.activeElement === element) return true;
    }
  }
  return false;
}

// The nodes that are on the page and draw nothing yet, by their ids:
// components of the app's own whose code is on its way.
export const coming = new Set<string>();

// Whether what a node draws, or what it is drawn in, is on its way.
function onItsWay(id: string): boolean {
  for (const other of coming) {
    if (other === id || other.startsWith(`${id}/`) || id.startsWith(`${other}/`)) return true;
  }
  return false;
}

let waiting: (() => void) | null = null;

// The keyboard is not put anywhere any more that it was to go to once that
// is drawn: the page is another one, or it is asked for elsewhere.
export function dropFocus() {
  waiting?.();
  waiting = null;
}

// Put the keyboard in a node after two frames: the drawing that came just
// before is on the page by then, a dialog it opened included. Where a
// component is still on its way it waits for that, for as long as the
// person does nothing. Someone who has begun to type or to press by then
// is not taken away from it.
export function focusOnceDrawn(id: string, field?: string) {
  dropFocus();
  let over = false;
  const stop = () => {
    over = true;
    document.removeEventListener("keydown", stop, true);
    document.removeEventListener("pointerdown", stop, true);
  };
  waiting = stop;
  const look = (first: boolean) => {
    if (over) return;
    if (focusNode(id, field)) {
      stop();
    } else if (onItsWay(id)) {
      if (first) {
        document.addEventListener("keydown", stop, true);
        document.addEventListener("pointerdown", stop, true);
      }
      requestAnimationFrame(() => look(false));
    } else {
      stop();
      console.warn("millwork: nothing in", id, field ?? "", "takes the keyboard");
    }
  };
  requestAnimationFrame(() => requestAnimationFrame(() => look(true)));
}

export interface Box {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

// The box around some rectangles, without the ones that take no room.
export function around(rects: Box[]): Box | null {
  let box: Box | null = null;
  for (const r of rects) {
    if (r.right - r.left <= 0 || r.bottom - r.top <= 0) continue;
    box = box
      ? { left: Math.min(box.left, r.left), top: Math.min(box.top, r.top), right: Math.max(box.right, r.right), bottom: Math.max(box.bottom, r.bottom) }
      : { left: r.left, top: r.top, right: r.right, bottom: r.bottom };
  }
  return box;
}

// What two boxes have in common, or null when that is nothing.
export function common(a: Box, b: Box): Box | null {
  const box = { left: Math.max(a.left, b.left), top: Math.max(a.top, b.top), right: Math.min(a.right, b.right), bottom: Math.min(a.bottom, b.bottom) };
  return box.right - box.left > 0 && box.bottom - box.top > 0 ? box : null;
}
