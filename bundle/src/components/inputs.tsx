// Inputs backed by shadcn: select, checkbox, switch, textarea, number.
//
// Owner rule: a prop on the wire (`value`, `checked`) means the server owns
// the state and the control shows exactly that; the draft lives here only
// when the key is absent.

import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import type React from "react";
import { useInField } from "./in-field";
import type { Renderer } from "../render";
import { cn } from "cn";
import { has, inRange, placed } from "../lib";
import { icon } from "../icons";
import { blankChosen, CHOSEN, optionLabel } from "./option-label";
import { typedOption } from "./typed-option";
import { OwnedText } from "../owned";
import { locale, t } from "../theme";
import { numberOf, written } from "../cell-edit";
import { NumberText } from "./number-field";
import { Combobox as ComboboxPrimitive } from "@base-ui/react";
import {
  Select as UiSelect,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Checkbox as UiCheckbox } from "@/components/ui/checkbox";
import { Switch as UiSwitch } from "@/components/ui/switch";
import { Textarea as UiTextarea } from "@/components/ui/textarea";
import { Input as UiInput } from "@/components/ui/input";
import {
  Combobox as UiCombobox,
  ComboboxContent,
  ComboboxEmpty,
  ComboboxInput,
  ComboboxItem,
  ComboboxList,
} from "@/components/ui/combobox";
import { useAnew } from "../store";
import { asOf, drawnPage, emitAsked, holdBack, isSecret, lostChange, noteGone, request, spot, unsaved, type Lost, type Ongoing } from "../ws";
import { Label } from "@/components/ui/label";

interface Opt {
  value: string;
  label?: string | null;
  description?: string | null;
  icon?: string | null;
  disabled?: boolean;
  group?: string | null;
  // The row that offers the text as typed, which is no option of the app's.
  typed?: boolean;
}

function opts(value: unknown): Opt[] {
  return Array.isArray(value) ? (value as Opt[]) : [];
}

// Options under the headings they name, in the order the headings first
// appear. Those that name none come under none.
export function grouped<T extends { group?: string | null }>(items: T[]): Array<{ group: string | null; items: T[] }> {
  const out: Array<{ group: string | null; items: T[] }> = [];
  for (const it of items) {
    const g = it.group ?? null;
    let bucket = out.find((b) => b.group === g);
    if (!bucket) {
      bucket = { group: g, items: [] };
      out.push(bucket);
    }
    bucket.items.push(it);
  }
  return out;
}

// A password field with a button that shows what was typed, for whoever is
// typing it. The same field serves ui.Input, a form's password widget and
// the sign-in form. Shown, it is a text field to the browser, which would
// spellcheck it and may send what it checks to a service: never a password.
export function PasswordInput({ className, type: _type, ...props }: React.ComponentProps<"input">) {
  const [shown, setShown] = useState(false);
  const Eye = icon(shown ? "eye-off" : "eye");
  return (
    <div className="relative flex w-full items-center">
      <UiInput type={shown ? "text" : "password"} className={cn("pr-8", className)} {...props} spellCheck={false} />
      {Eye ? (
        <button
          type="button"
          aria-label={t("show_password")}
          aria-pressed={shown}
          onClick={() => setShown((s) => !s)}
          disabled={props.disabled}
          className="absolute top-1/2 right-2 -translate-y-1/2 rounded-sm text-muted-foreground hover:text-foreground disabled:pointer-events-none"
        >
          <Eye className="size-4" />
        </button>
      ) : null}
    </div>
  );
}

// A draft kept here. Controlled: the server's value is taken over whenever it
// changes (by content, so a value rebuilt on every render does not loop) and
// what the user does in between stays until then. Uncontrolled: the draft
// starts at `initial` and is the component's own.
export function useOwned<T>(controlled: boolean, value: T, initial: T): [T, (v: T) => void] {
  const [draft, setDraft] = useState<T>(controlled ? value : initial);
  const key = JSON.stringify(value);
  const seen = useRef(key);
  useEffect(() => {
    if (!controlled || seen.current === key) return;
    seen.current = key;
    setDraft(value);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controlled, key]);
  return [draft, setDraft];
}

// The same for a text that is typed, which says a change at a time while the
// person goes on typing. `onServer` hears when the server's value has taken
// the place of what was typed.
export function useOwnedText(node: string, controlled: boolean, value: string, initial: string, listens: boolean, onServer?: () => void, reads: (payload: unknown) => string = String) {
  const [draft, setDraft] = useState(controlled ? value : initial);
  const [own] = useState(() => new OwnedText(controlled ? value : initial));
  const settle = (taken: boolean) => {
    if (!taken) return;
    setDraft(own.held);
    onServer?.();
  };
  const anew = useAnew();
  const seen = useRef(anew);
  // A password is told of and not shown.
  const [secret] = useState(() => isSecret(node));
  // The next page can have a field by the same name, which is this one still.
  const typedOn = useRef(drawnPage());
  const run = () => `${own.name} ${own.run} ${typedOn.current}`;
  const say = (text: string, payload: unknown = text) => {
    const mine = own.says(text);
    void emitAsked(node, "change", payload, secret ? null : text, run()).then((through) => {
      if (controlled) settle(own.answered(mine, through));
    });
  };
  // A text that Python hears of when it is sent, and not as it is typed.
  const kept = () => (!listens && !secret && own.kept && draft ? [draft] : []);
  useHolds(node, kept);
  // Who follows a link or sends it has left the field, and who types on in it
  // as the next page comes has not.
  useTyping(node, () => (isIn(node) ? kept() : []));
  useEffect(() => {
    if (seen.current === anew) {
      if (controlled) settle(own.hears(value));
      return;
    }
    // Another session has the page.
    seen.current = anew;
    // A text that Python was never told of is the tab's alone.
    if (!listens && own.byHand) return;
    const now = controlled ? value : initial;
    const began = !controlled && own.held === now;
    // What was typed while there was no session at all is told to this one
    // when it holds a text of this tab's: it goes on from there.
    const unheard = lostChange(node);
    if (unheard && reads(unheard.payload) === draft && (own.isOwn(now) || began)) {
      own.held = now;
      unheard.back = true;
      return say(draft, unheard.payload);
    }
    const typed = run();
    const { take, gone } = own.startsAnew(now, draft, !controlled);
    if (take) {
      setDraft(now);
      onServer?.();
    }
    if (unheard) unheard.back = !gone;
    if (gone && draft) noteGone(node, secret ? null : draft, undefined, typed);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controlled, value, anew]);
  // The person went back with the keyboard in the field, and it goes along.
  useEffect(() => {
    const on = () => own.sent();
    window.addEventListener("mw:popped", on);
    return () => window.removeEventListener("mw:popped", on);
  }, [own]);
  return {
    current: draft,
    own,
    show: setDraft,
    // `due` when it is told in a moment.
    type: (next: string, due = false) => {
      own.types(due);
      typedOn.current = drawnPage();
      setDraft(next);
    },
    say,
    onFocus: () => own.enters(),
    onBlur: (e: React.FocusEvent) => settle(own.leaves(document.activeElement === e.currentTarget)),
  };
}

// A field for a longer text that is emptied as it is sent. When the page did
// not take it, it is put back, unless there is another one by then. A line for
// one entry after another is not given one back: the next is typed behind it.
export function usePutBack(node: string, empties: boolean, current: string, put: (text: string) => void) {
  const live = useRef(current);
  live.current = current;
  const returned = useReturned(node, current);
  useUnheard(node, "submit", (lost) => {
    if (!empties || live.current !== "" || typeof lost.payload !== "string") return;
    live.current = lost.payload;
    lost.back = true;
    returned(lost.payload);
    put(lost.payload);
  });
}

// What was typed in a component that Python is not told of until it is sent.
// When the session ends and the component goes with it, the person is shown
// it. An empty text stands for something that was lost and cannot be read.
export function useHolds(node: string, texts: () => string[]) {
  const live = useRef(texts);
  live.current = texts;
  useEffect(() => {
    unsaved.set(node, () => live.current());
    return () => void unsaved.delete(node);
  }, [node]);
}

// What is typed in a component right now, which says it when it is left. When
// the component goes before that, the person is shown it.
export function useTyping(node: string | undefined, text: () => string | string[]) {
  const live = useRef(text);
  live.current = text;
  // Before it is off the page, while the keyboard is still in it.
  useLayoutEffect(
    () => () => {
      const left = live.current();
      if (left.length) noteGone(node, left);
    },
    [node],
  );
}

// Whether the keyboard is in a field of a component.
const isIn = (node: string) => {
  const at = document.activeElement;
  return Boolean(at?.matches("input, textarea") && at.closest(`[data-node="${CSS.escape(node)}"]`));
};

// A text that was sent and is put back is no draft: who sent it can have gone
// on without a look at it. When it goes with that in it, it is shown.
export function useReturned(node: string, current: string): (text: string) => void {
  const back = useRef("");
  // It was sent again, or taken out.
  useEffect(() => {
    if (!current.includes(back.current)) back.current = "";
  }, [current]);
  useTyping(node, () => (back.current && current.includes(back.current) ? current : ""));
  return (text) => {
    back.current = text;
  };
}

// What a component does when an event of its own came to nothing: the page
// did not take it, or it was for a session that has ended.
export function useUnheard(node: string, name: string, then: (lost: Lost) => void) {
  const live = useRef(then);
  live.current = then;
  useEffect(() => {
    const on = (e: Event) => {
      const { detail } = e as CustomEvent<Lost>;
      if (detail.node === node && detail.name === name) live.current(detail);
    };
    window.addEventListener("mw:unheard", on);
    return () => window.removeEventListener("mw:unheard", on);
  }, [node, name]);
}

// A field that says a whole list, of which a person changes one part at a
// time: ticks, chips, buttons. The next tick can come before the page shows
// the one before it, so it is laid on what was said last, for as long as the
// session is not done with that.
export function useListSaid(node: string, shown: string[]): (next: string[]) => string[] {
  const last = useRef<string[] | null>(null);
  return (next) => {
    const from = last.current ?? shown;
    const added = next.filter((v) => !shown.includes(v));
    const gone = shown.filter((v) => !next.includes(v));
    // Neither: they were put in another order.
    const list = added.length || gone.length ? [...from.filter((v) => !gone.includes(v) && !added.includes(v)), ...added] : next;
    last.current = list;
    void emitAsked(node, "change", list).then(() => {
      if (last.current === list) last.current = null;
    });
    return list;
  };
}

export interface Debounced {
  (fn: () => void): void;
  flush(): void;
}

// A debounce timer. `flush` runs what is pending now: before a submit, when
// the component goes away, and before anything else the tab sends, so the
// last change is never lost and never arrives after what followed it.
// How many times that pause a change is held back at most.
const LONGEST = 4;
export function useDebounced(ms: number): Debounced {
  const timer = useRef<number | null>(null);
  const pending = useRef<(() => void) | null>(null);
  const release = useRef<(() => void) | null>(null);
  const begun = useRef(0);
  const flush = useCallback(() => {
    if (timer.current) window.clearTimeout(timer.current);
    timer.current = null;
    release.current?.();
    release.current = null;
    const fn = pending.current;
    pending.current = null;
    if (fn) fn();
  }, []);
  useEffect(() => flush, [flush]);
  const later = useCallback(
    (fn: () => void) => {
      if (timer.current) window.clearTimeout(timer.current);
      else begun.current = performance.now();
      // It is of the page it was typed on, also when that has gone by the
      // time it is said.
      const at = spot();
      pending.current = () => asOf(at, fn);
      release.current ??= holdBack(flush);
      // Who types on and on is heard as well, now and then.
      timer.current = window.setTimeout(flush, Math.min(ms, Math.max(0, begun.current + LONGEST * ms - performance.now())));
    },
    [flush, ms],
  ) as Debounced;
  later.flush = flush;
  return later;
}

export const Select: Renderer = ({ props, emit }) => {
  const items = opts(props.options);
  const controlled = has(props, "value");
  const said = useInField();
  const [current, setDraft] = useOwned<string | null>(controlled, (props.value as string | null) ?? null, (props.default as string | null) ?? null);
  // What the closed field shows for the chosen option, icon included.
  // The chosen option as the trigger shows it, cut with three dots where
  // the trigger has no room for all of it.
  const labels = items.map((o) => ({ value: o.value, label: optionLabel(o, "size-4", true) }));
  const blank = blankChosen(current, items);
  const Clear = icon("x");
  const clearable = Boolean(props.clearable) && current !== null && !props.disabled;
  const clear = () => {
    if (!controlled) setDraft(null);
    if (props.on_change) emit("change", null);
  };
  // Whether a key is going down on the closed field, which picks the option
  // that starts with what is typed.
  const keyed = useRef(false);
  const select = (
    <UiSelect
      items={labels}
      value={current}
      onValueChange={(v, details) => {
        // Given new options, the select drops a value that is not among
        // them, and goes by the value it had before, also when the new one
        // came with the options. That change comes with no press of an
        // option, no event of the browser's and no key. Where the page
        // holds the value it is not the select's to change, so nothing is
        // said of it.
        const own = details.reason !== "none" || details.event.type !== "base-ui" || keyed.current;
        if (controlled && !own) {
          details.cancel();
          return;
        }
        const next = v === null ? null : String(v);
        if (!controlled) setDraft(next);
        if (props.on_change) emit("change", next);
      }}
      disabled={Boolean(props.disabled)}
    >
      <SelectTrigger
        {...said}
        {...(blank ? CHOSEN : undefined)}
        className={cn("w-full", clearable && "*:data-[slot=select-value]:pr-6", props.cls as string)}
        onKeyDownCapture={() => {
          // Until the key has been dealt with, which is within this task.
          keyed.current = true;
          setTimeout(() => (keyed.current = false), 0);
        }}
      >
        <SelectValue placeholder={props.placeholder && !blank ? String(props.placeholder) : undefined} />
      </SelectTrigger>
      <SelectContent>
        {grouped(items).map((bucket, i) => (
          <SelectGroup key={bucket.group ?? i}>
            {bucket.group ? <SelectLabel>{bucket.group}</SelectLabel> : null}
            {bucket.items.map((o) => (
              <SelectItem key={o.value} value={o.value} disabled={Boolean(o.disabled)}>
                {optionLabel(o)}
              </SelectItem>
            ))}
          </SelectGroup>
        ))}
      </SelectContent>
    </UiSelect>
  );
  if (!props.clearable) return select;
  return (
    <div className="relative">
      {select}
      {clearable && Clear ? (
        <button
          type="button"
          aria-label={t("clear")}
          onClick={clear}
          className="absolute top-1/2 right-8 -translate-y-1/2 rounded-sm text-muted-foreground hover:text-foreground"
        >
          <Clear className="size-4" />
        </button>
      ) : null}
    </div>
  );
};

export const Checkbox: Renderer = ({ node, props, emit }) => {
  const controlled = has(props, "checked");
  const said = useInField({ named: Boolean(props.label) });
  const [current, setDraft] = useOwned<boolean>(controlled, Boolean(props.checked), Boolean(props.default_checked));
  const id = `cb-${node.id}`;
  return (
    <div className={cn("flex items-start gap-2", props.cls as string)}>
      <UiCheckbox
        {...said}
        id={id}
        checked={current}
        disabled={Boolean(props.disabled)}
        onCheckedChange={(checked) => {
          const next = Boolean(checked);
          if (!controlled) setDraft(next);
          if (props.on_change) emit("change", next);
        }}
      />
      {props.label || props.description ? (
        <div className="grid gap-0.5 leading-none">
          {props.label ? <Label htmlFor={id}>{String(props.label)}</Label> : null}
          {props.description ? <p className="text-xs text-muted-foreground">{String(props.description)}</p> : null}
        </div>
      ) : null}
    </div>
  );
};

export const Switch: Renderer = ({ node, props, emit }) => {
  const controlled = has(props, "checked");
  const said = useInField({ named: Boolean(props.label) });
  const [current, setDraft] = useOwned<boolean>(controlled, Boolean(props.checked), Boolean(props.default_checked));
  const id = `sw-${node.id}`;
  return (
    <div className={cn("flex items-center gap-2", props.cls as string)}>
      <UiSwitch
        {...said}
        id={id}
        checked={current}
        disabled={Boolean(props.disabled)}
        onCheckedChange={(checked) => {
          const next = Boolean(checked);
          if (!controlled) setDraft(next);
          if (props.on_change) emit("change", next);
        }}
      />
      {props.label || props.description ? (
        <div className="grid gap-0.5 leading-none">
          {props.label ? <Label htmlFor={id}>{String(props.label)}</Label> : null}
          {props.description ? <p className="text-xs text-muted-foreground">{String(props.description)}</p> : null}
        </div>
      ) : null}
    </div>
  );
};

// The limit a field was given, when it is one a field can have.
export function limitOf(value: unknown): number | undefined {
  return typeof value === "number" && Number.isInteger(value) && value >= 0 ? value : undefined;
}

// How much a text field holds, against its limit when it has one. The length
// is counted the way the browser counts it for `maxlength`, so the two agree
// on when the field is full.
export function Count({ id, length, max }: { id?: string; length: number; max?: number }) {
  const full = max !== undefined && length >= max;
  return (
    <p id={id} data-slot="count" data-full={full || undefined} className={cn("mt-1 text-right text-xs whitespace-nowrap tabular-nums", full ? "text-destructive" : "text-muted-foreground")}>
      {max !== undefined ? `${length} / ${max}` : length}
    </p>
  );
}

// Text controls: a controlled one shows the server's value and emits each change
// (debounced); an uncontrolled one keeps its draft and emits the same way.
export const Textarea: Renderer = ({ node, props }) => {
  const controlled = has(props, "value");
  const { current, own, type, say, onFocus, onBlur } = useOwnedText(node.id, controlled, String(props.value ?? ""), String(props.default ?? ""), Boolean(props.on_change));
  const later = useDebounced(typeof props.debounce_ms === "number" ? props.debounce_ms : 250);
  const change = (next: string) => {
    type(next);
    if (props.on_change) say(next);
  };
  usePutBack(node.id, Boolean(props.clear_on_submit), current, change);
  const max = limitOf(props.max_length);
  const countId = useId();
  const counted = Boolean(props.counter);
  const said = useInField({ about: counted ? countId : undefined });
  // With a count under it the field is in a box. The box takes over the
  // classes that place the field among its neighbours, and the field keeps
  // the rest, so a class does with a count what it does without one.
  const { box, rest } = placed(props.cls);
  const rows = typeof props.rows === "number" ? props.rows : 3;
  const field = (
    <UiTextarea
      value={current}
      rows={rows}
      maxLength={max}
      spellCheck={typeof props.spellcheck === "boolean" ? props.spellcheck : undefined}
      placeholder={props.placeholder ? String(props.placeholder) : undefined}
      disabled={Boolean(props.disabled)}
      readOnly={Boolean(props.read_only)}
      autoFocus={Boolean(props.autofocus)}
      {...said}
      onFocus={onFocus}
      onBlur={onBlur}
      // In the box the field takes the height there is, for a box that was
      // given more than the field asks for.
      // A field that grows with its text opens as high as its `rows`, which
      // a browser that sizes it by its content does not go by itself.
      style={props.autosize ? ({ "--rows": rows } as React.CSSProperties) : undefined}
      className={cn(props.autosize ? "field-sizing-content min-h-[min(60dvh,max(4rem,calc(var(--rows)*1lh+1rem+2px)))]" : "resize-y", counted ? cn("grow", rest) : (props.cls as string))}
      onChange={(e) => {
        const next = e.target.value;
        type(next, Boolean(props.on_change));
        if (props.on_change) later(() => say(next));
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && props.on_submit && !props.read_only) {
          later.flush();
          // Answered, so that one that was heard is known from one that was not.
          void emitAsked(node.id, "submit", current, current);
          own.sent(true);
          if (props.clear_on_submit) {
            // Emptied here and now, for the next entry: a handler that
            // cleared the value would do it a round trip later, on top of
            // what was typed meanwhile.
            change("");
          }
        }
      }}
    />
  );
  if (!counted) return field;
  return (
    <div className={cn("flex w-full flex-col", box)}>
      {field}
      <Count id={countId} length={current.length} max={max} />
    </div>
  );
};

export const NumberInput: Renderer = ({ node, props }) => {
  const controlled = has(props, "value");
  const said = useInField();
  // The value the server last heard is not sent again, so Enter and then Tab
  // is one change, not two. Once the server's own value is there the same
  // number may be tried again.
  const sent = useRef<number | string | null | undefined>(undefined);
  const [wrong, setWrong] = useState(false);
  const { current, own, show, type, say, onFocus, onBlur } = useOwnedText(node.id, controlled, written(props.value, locale()), written(props.default, locale()), Boolean(props.on_change), () => {
    sent.current = undefined;
    setWrong(false);
  }, (payload) => written(payload, locale()));
  useTyping(node.id, () => (props.on_change && own.unsaid ? current : ""));
  useEffect(() => {
    sent.current = undefined;
  }, [props.value]);
  const start = controlled ? props.value : props.default;
  const min = typeof props.min === "number" ? props.min : undefined;
  const max = typeof props.max === "number" ? props.max : undefined;
  // Enter reports, and so does leaving the field with something typed in it.
  const report = () => {
    const read = numberOf(current, locale());
    setWrong(read === undefined);
    if (!props.on_change || read === undefined) return current;
    const value = typeof read === "string" ? read : inRange(read, props.min, props.max, typeof start === "number" ? start : null);
    const text = value === read ? current : written(value, locale());
    if (text !== current) type(text);
    if (sent.current !== undefined && sent.current === value) own.repeats();
    else {
      sent.current = value;
      // As the server's value reads here, once it comes back.
      say(written(value, locale()), value);
    }
    return text;
  };
  return (
    <div className={cn("flex items-center gap-2", props.cls as string)} data-press="">
      <NumberText
        {...said}
        text={current}
        min={min}
        max={max}
        step={typeof props.step === "number" ? props.step : undefined}
        placeholder={props.placeholder ? String(props.placeholder) : undefined}
        disabled={Boolean(props.disabled)}
        autoFocus={Boolean(props.autofocus)}
        aria-invalid={wrong || said["aria-invalid"] || undefined}
        onText={(next) => {
          type(next);
          setWrong(false);
        }}
        onFocus={onFocus}
        onBlur={(e) => {
          const text = own.unsaid ? report() : current;
          const read = numberOf(text, locale());
          if (read !== undefined) show(written(read, locale()));
          onBlur(e);
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter") report();
        }}
      />
      {props.suffix ? <span className="text-sm text-muted-foreground">{String(props.suffix)}</span> : null}
    </div>
  );
};

// Combobox: static `options` filter in the tab; with `on_search` every change of the
// text (debounced) asks the server over the socket and shows what comes back.
// With `allow_custom` a last row offers the text as typed. Enter takes the row
// that is lit. With static options that is the first match as soon as there is
// text, and the typed text when it is the only row or the one moved to. With
// `on_search` the list is the answer to an earlier keystroke, so no row is lit
// until one is moved to, and Enter with none lit takes the text as typed.
export const Combobox: Renderer = ({ node, props }) => {
  const controlled = has(props, "value");
  const said = useInField();
  const [current, setDraft] = useOwned<string | null>(controlled, (props.value as string | null) ?? null, (props.default as string | null) ?? null);
  const remote = Boolean(props.on_search);
  const staticItems = opts(props.options);
  const [results, setResults] = useState<Opt[]>([]);
  const [text, setText] = useState("");
  const later = useDebounced(150);
  const found = remote ? results : staticItems;
  // Labels of every option seen so far: a chosen item keeps its label after the
  // results move on, and a controlled value whose option came earlier still reads.
  const labels = useRef(new Map<string, string>());
  for (const o of [...found, ...staticItems]) labels.current.set(o.value, o.label ?? o.value);
  // One object per value: the primitive treats a new object as a new value and
  // would reset the typed text on every render.
  const selectedLabel = current === null ? null : (labels.current.get(current) ?? current);
  const selected = useMemo<Opt | null>(
    () => (current === null ? null : { value: current, label: selectedLabel }),
    [current, selectedLabel],
  );
  const allowCustom = Boolean(props.allow_custom);
  const typed = useMemo(() => (allowCustom ? typedOption(found, text, selected) : null), [allowCustom, found, text, selected]);
  const items = useMemo<Opt[]>(() => (typed ? [...found, typed] : found), [found, typed]);
  const { contains } = ComboboxPrimitive.useFilter();

  // One search in flight: a newer one cancels the older, whose answer (or
  // "cancelled") must not touch the list.
  const inflight = useRef<Ongoing<unknown> | null>(null);
  const search = (q: string) => {
    inflight.current?.cancel();
    const mine = request(node.id, "search", q);
    inflight.current = mine;
    mine
      .then((r) => {
        if (inflight.current === mine) setResults(opts(r));
      })
      .catch(() => {
        if (inflight.current === mine) setResults([]);
      })
      .finally(() => {
        if (inflight.current === mine) inflight.current = null;
      });
  };
  useEffect(() => () => inflight.current?.cancel(), []);
  // Whether there is text typed since the last choice. A choice ends what was
  // typed, so leaving the field after one sends nothing more, also while a
  // controlled value has yet to follow.
  const typedSince = useRef(false);
  // What it holds is not changed under the hands of someone who types.
  const stands = useRef(selected);
  if (!typedSince.current) stands.current = selected;
  // Left without a choice, it shows what it holds by now.
  const [, again] = useState(0);
  const done = () => {
    typedSince.current = false;
    again((n) => n + 1);
  };
  const own = () => (allowCustom && typedSince.current ? text.trim() : "");
  useTyping(node.id, own);
  const shut = Boolean(props.disabled);
  useEffect(() => {
    const left = own();
    if (!shut || !left) return;
    typedSince.current = false;
    noteGone(node.id, left);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shut]);
  // `words` is what was typed for it, to be shown when nobody heard it.
  const choose = (next: string | null, words = "") => {
    typedSince.current = false;
    if (!controlled) setDraft(next);
    if (props.on_change) void emitAsked(node.id, "change", next, words);
  };
  // Text that is typed and left becomes the value when custom entries are
  // allowed, as the option it names or as it stands. An option that is
  // disabled cannot be chosen by its name either.
  const commitCustom = () => {
    const left = text.trim();
    if (!allowCustom || !typedSince.current || !left || left === (selected?.label ?? selected?.value)) return;
    const match = found.find((o) => o.value === left || o.label === left);
    if (match?.disabled) return;
    choose(match ? match.value : left, left);
  };
  const lit = useRef(false);

  return (
    <UiCombobox
      items={items}
      value={stands.current}
      onValueChange={(v) => choose(v ? (v as Opt).value : null)}
      // The typed row stays whatever is typed. With `on_search` the server
      // has done the matching.
      filter={remote ? null : (o: Opt, query: string) => Boolean(o.typed) || contains(o.label ?? o.value, query)}
      autoHighlight={!remote}
      onItemHighlighted={(item: Opt | undefined) => {
        lit.current = item !== undefined;
      }}
      itemToStringLabel={(o: Opt) => o.label ?? o.value}
      isItemEqualToValue={(a: Opt, b: Opt) => a.value === b.value}
      onInputValueChange={(s: string) => {
        setText(s);
        if (remote) later(() => search(s));
      }}
      onOpenChange={(open: boolean) => {
        if (open && remote && results.length === 0) search(text);
      }}
      disabled={Boolean(props.disabled)}
    >
      <ComboboxInput
        {...said}
        placeholder={props.placeholder ? String(props.placeholder) : undefined}
        showClear={Boolean(props.clearable) && current !== null}
        className={cn("w-full", props.cls as string)}
        // What is typed takes the place of what it holds.
        onFocus={(e: React.FocusEvent<HTMLInputElement>) => {
          const field = e.currentTarget;
          window.setTimeout(() => document.activeElement === field && !typedSince.current && field.select());
        }}
        onBlur={() => {
          commitCustom();
          done();
        }}
        onChange={() => {
          typedSince.current = true;
        }}
        onKeyDown={(e: React.KeyboardEvent) => {
          if (e.key === "Enter" && !lit.current) commitCustom();
          if (e.key === "Escape") done();
        }}
      />
      <ComboboxContent>
        <ComboboxEmpty>{t("no_results")}</ComboboxEmpty>
        <ComboboxList>
          {(item: Opt) => (
            <ComboboxItem key={item.typed ? "\u0000typed" : item.value} value={item} disabled={Boolean(item.disabled)}>
              {item.typed ? t("use_typed", { text: item.value }) : optionLabel(item)}
            </ComboboxItem>
          )}
        </ComboboxList>
      </ComboboxContent>
    </UiCombobox>
  );
};
