// What a `ui.Field` says of the control in it: the label that names it, the
// help and the error that describe it, and whether what it holds is wrong.
// The label is drawn by the field and the control by a node inside it, so
// the control takes this from the context and puts it on its own element.

import { createContext, useContext, useEffect } from "react";

export interface InField {
  label: string;
  about: string | undefined;
  invalid: boolean;
  // Whether the field holds this one control. The label of a field with
  // several is the name of them all together, and each keeps its own.
  alone: boolean;
  // A control is there, until what this gives back is called.
  join: () => () => void;
}

export const FieldAround = createContext<InField | null>(null);

export interface Said {
  "aria-labelledby"?: string;
  "aria-describedby"?: string;
  "aria-invalid"?: true;
}

// `about` is what the control has of its own to be described by, a count.
// `itself` is the id of a button that says its value in its own words, which
// are then said after the label. `named` is for a control with words of its
// own beside it, which is called by those.
export function useInField({ about, itself, named }: { about?: string; itself?: string; named?: boolean } = {}): Said {
  const around = useContext(FieldAround);
  const join = around?.join;
  useEffect(() => join?.(), [join]);
  if (!around) return about ? { "aria-describedby": about } : {};
  const all = [around.about, about].filter(Boolean).join(" ");
  const label = named || !around.alone ? {} : { "aria-labelledby": itself ? `${around.label} ${itself}` : around.label };
  return { ...label, "aria-describedby": all || undefined, "aria-invalid": around.invalid || undefined };
}

const FOCUSABLE = "input, textarea, button, [role=checkbox], [role=switch], [role=radio], [tabindex]";

// A press on the label goes to the control that carries it, as it does for a
// label the browser knows. A checkbox or a switch is pressed, and of a group
// the choice that is made gets the keyboard, or the first. A label that no
// control carries goes nowhere, since what it is about is not known.
export function toControl(field: HTMLElement | null, label: string) {
  const carriers = Array.from(field?.querySelectorAll<HTMLElement>(`[data-slot=field-content] [aria-labelledby~="${CSS.escape(label)}"]`) ?? []);
  const at = carriers.find((el) => el.matches(FOCUSABLE));
  if (at) {
    at.focus();
    if (at.matches("[role=checkbox], [role=switch]")) at.click();
    return;
  }
  const group = carriers[0];
  const choice = group?.querySelector<HTMLElement>(":is([role=radio], button)[aria-checked=true], button[aria-pressed=true]") ?? group?.querySelector<HTMLElement>(FOCUSABLE);
  choice?.focus();
}
