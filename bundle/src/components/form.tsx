// The Form: a field spec from Python, a draft kept here, issues by JSON pointer.

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ComponentProps, type CSSProperties, type ReactElement, type ReactNode } from "react";
import type { Renderer } from "../render";
import { cn } from "cn";
import { icon } from "../icons";
import { Count, grouped, limitOf, PasswordInput, useHolds, useTyping, useUnheard } from "./inputs";
import { NumberField } from "./number-field";
import { digitsTyped, numberOf, written } from "../cell-edit";
import { blankChosen, CHOSEN, optionLabel } from "./option-label";
import { InfoTip, Marked, Tipped } from "./info-tip";
import { locale, t } from "../theme";
import { onTopOf, ROW } from "../draft";
import { setSaving } from "../saving";
import { emitAsked, getSessionId, onStatus } from "../ws";
import { formatSize, notTaken, uploadAll, type FileRef } from "./files";
import { DatePickerControl, MultiSelectControl } from "./choices";
import { ColorPickerControl } from "./color";
import { gridColumns } from "./surfaces";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldGroup,
  FieldLabel,
  FieldLegend,
  FieldSet,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Checkbox } from "@/components/ui/checkbox";
import { Switch } from "@/components/ui/switch";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import { Slider } from "@/components/ui/slider";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

// A choice of a field. What an option of a Select can carry, a choice can
// too, and the widgets below draw it as the standalone controls do.
interface Opt {
  value: string | number | boolean;
  label: string;
  description?: string | null;
  icon?: string | null;
  disabled?: boolean;
  group?: string | null;
}

interface FieldSpec {
  name: string;
  pointer: string;
  label: string;
  help?: string | null;
  placeholder?: string | null;
  required?: boolean;
  default?: unknown;
  group?: string | null;
  widget: string;
  options?: Opt[];
  clearable?: boolean;
  max_length?: number;
  counter?: boolean;
  rows?: number;
  integer?: boolean;
  exact?: boolean;
  min?: number;
  max?: number;
  step?: number;
  item?: FieldSpec;
  item_label?: string;
  tooltip?: string | null;
  accept?: string[] | null;
  max_files?: number;
  max_items?: number | null;
  sortable?: boolean;
  swatches?: string[];
  min_date?: string | null;
  max_date?: string | null;
  fields?: FieldSpec[];
  title?: string | null;
  discriminator?: string | null;
  variants?: Variant[];
  // The field holds one value, which its model names.
  fixed?: boolean;
}

// One of the models a union field can hold. `unseen` names what a row of
// it holds and the form does not show.
interface Variant {
  tag: string | number;
  // All of them, for a model that goes by more than one.
  tags?: (string | number)[];
  label: string;
  fields: FieldSpec[];
  unseen?: string[];
}

interface Issue {
  pointer: string;
  message: string;
  code?: string | null;
}

type Draft = Record<string, unknown>;

// ------------------------------------------------------------- pointers

export function parts(pointer: string): string[] {
  return pointer.split("/").slice(1).map((p) => p.replace(/~1/g, "/").replace(/~0/g, "~"));
}

export function getAt(obj: unknown, pointer: string): unknown {
  let cur: unknown = obj;
  for (const p of parts(pointer)) {
    if (cur === null || cur === undefined) return undefined;
    cur = (cur as Record<string, unknown>)[p];
  }
  return cur;
}

export function setAt(obj: unknown, pointer: string, value: unknown): unknown {
  const ps = parts(pointer);
  const walk = (cur: unknown, i: number): unknown => {
    if (i === ps.length) return value;
    const key = ps[i];
    const isIndex = /^\d+$/.test(key);
    const base = cur === null || cur === undefined ? (isIndex ? [] : {}) : cur;
    if (Array.isArray(base)) {
      const copy = [...base];
      copy[Number(key)] = walk(copy[Number(key)], i + 1);
      return copy;
    }
    const copy = { ...(base as Record<string, unknown>) };
    copy[key] = walk(copy[key], i + 1);
    return copy;
  };
  return walk(obj, 0);
}

function defaultFor(f: FieldSpec): unknown {
  if (f.default !== undefined) return f.default;
  switch (f.widget) {
    case "fieldset":
      return defaults(f.fields ?? []);
    case "list":
    case "tags":
    case "checkboxes":
    case "multiselect":
    case "files":
      return [];
    case "file":
      return null;
    case "slider":
      // A slider stands somewhere, and that is what it says.
      return f.clearable ? null : (f.min ?? 0);
    case "switch":
    case "checkbox":
      return false;
    case "union": {
      const v = f.variants?.[0];
      return v ? { ...(defaults(v.fields)), ...(f.discriminator ? { [f.discriminator]: v.tag } : {}) } : null;
    }
    default:
      return f.clearable ? null : "";
  }
}

export function defaults(fields: FieldSpec[]): Draft {
  const out: Draft = {};
  for (const f of fields) out[f.name] = defaultFor(f);
  return out;
}

const plain = (v: unknown): v is Draft => typeof v === "object" && v !== null && !Array.isArray(v);

// What a form opens with, with the start of every field it leaves out, at any
// depth: a field shows what the model has for it, which is what is saved.
export function filled(fields: FieldSpec[], value: Draft): Draft {
  const out: Draft = { ...defaults(fields), ...value };
  for (const f of fields) if (f.name in value) out[f.name] = filledIn(f, value[f.name]);
  return out;
}
function filledIn(f: FieldSpec | undefined, value: unknown): unknown {
  if (f?.widget === "list" && Array.isArray(value)) return value.map((row) => filledIn(f.item, row));
  if (!f || !plain(value)) return value;
  if (f.widget === "fieldset") return filled(f.fields ?? [], value);
  const variant = f.widget === "union" ? variantOf(f, value) : undefined;
  return variant ? filled(variant.fields, value) : value;
}

// What was typed in a form since it began, for a person to read: the name of
// each field with its text. What was chosen can be chosen again, and a
// password is not shown.
const TYPED = new Set(["input", "textarea", "number", "tags"]);
const FIELDS = "input, textarea";
export function typedIn(fields: FieldSpec[], draft: Draft, begun: Draft | undefined): string[] {
  return fields.flatMap((f) => typedOf(f, draft[f.name], begun?.[f.name]));
}
function typedOf(f: FieldSpec, value: unknown, was: unknown): string[] {
  if (value === null || value === undefined || value === "" || JSON.stringify(value) === JSON.stringify(was)) return [];
  if (f.widget === "list" && f.item && Array.isArray(value)) {
    const { item } = f;
    return value.flatMap((row, i) => typedOf(item, row, Array.isArray(was) ? was[i] : undefined));
  }
  if (plain(value)) {
    const inner = f.widget === "fieldset" ? f.fields : f.widget === "union" ? variantOf(f, value)?.fields : undefined;
    return inner ? typedIn(inner, value, plain(was) ? was : undefined) : [];
  }
  if (!TYPED.has(f.widget)) return [];
  const text = Array.isArray(value) ? writeTags(value) : typeof value === "number" ? written(value, locale()) : String(value);
  return text ? [`${f.label}: ${text}`] : [];
}

// The model of a union that a value says it is. A tag can be a number, and a
// model can go by more than one.
function variantOf(f: FieldSpec, value: Draft): Variant | undefined {
  const tag = String(value[f.discriminator ?? "type"] ?? "");
  return f.variants?.find((v) => (v.tags ?? [v.tag]).some((t) => String(t) === tag));
}

// Widgets whose value has a shape of its own, which two fields share only
// when they are the same field.
const SHAPED = new Set(["fieldset", "list", "union", "file", "files"]);

// Whether what one field held fits another of the same name.
function fits(was: FieldSpec, f: FieldSpec, value: unknown): boolean {
  if (was.widget !== f.widget || was.fixed || f.fixed) return false;
  if (SHAPED.has(f.widget)) return JSON.stringify(was) === JSON.stringify(f);
  if (Boolean(was.integer) !== Boolean(f.integer)) return false;
  if (f.options) {
    const allowed = new Set(f.options.map((o) => o.value));
    return (Array.isArray(value) ? value : [value]).every((v) => v === null || allowed.has(v as Opt["value"]));
  }
  return true;
}

// What each field takes, without the words around it, to tell a field that is
// said another way from one that is another field.
const SAID = new Set(["label", "help", "tooltip", "placeholder", "title", "description", "item_label", "group", "order", "icon", "rows", "counter"]);
function shapes(fields: FieldSpec[]): Record<string, string> {
  return Object.fromEntries(fields.map((f) => [f.name, JSON.stringify(f, (key, value) => (SAID.has(key) ? undefined : value))]));
}

// Where a form's start says which start it is.
const START = "@start";

// What a row keeps when it becomes another variant: the fields both show in
// the same way, and what both hold unseen, such as the row's id. What was
// typed in a name is not lost to a change of the row's type.
export function carried(from: Variant | undefined, to: Variant, row: Draft | null): Draft {
  const out: Draft = {};
  if (!from || !row) return out;
  for (const f of to.fields) {
    const was = from.fields.find((g) => g.name === f.name);
    // A field left empty takes the other variant's default, which may be
    // a field that cannot be empty.
    if (was && row[f.name] != null && fits(was, f, row[f.name])) out[f.name] = row[f.name];
  }
  for (const name of to.unseen ?? []) {
    if (from.unseen?.includes(name) && name in row) out[name] = row[name];
  }
  // Which row of the form's start this is, for the server, which holds what
  // the row does not show.
  if (ROW in row) out[ROW] = row[ROW];
  return out;
}

function itemDefault(item: FieldSpec | undefined): unknown {
  if (!item) return null;
  return defaultFor(item);
}

// A field's pointer in the spec has no index for the lists it is in, and its
// place in the draft has one. A field is placed at its parent's place plus
// what its own pointer adds to the parent's:
// rebase("/ops/0", "/ops/source", "/ops") is "/ops/0/source".
export function rebase(base: string, schemaPointer: string, schemaBase: string): string {
  return base + schemaPointer.slice(schemaBase.length);
}

// ------------------------------------------------------------- the component

// How long a submit may take before the form's button says that it is under way.
const SLOW_MS = 300;

export const Form: Renderer = ({ node, props, emit }) => {
  const schema = (props.schema ?? { fields: [] }) as { title?: string; fields: FieldSpec[] };
  const initial = (props.initial ?? null) as Draft | null;
  const serverIssues = useMemo(() => (Array.isArray(props.issues) ? (props.issues as Issue[]) : []), [props.issues]);
  const readOnly = Boolean(props.read_only);
  const disabled = Boolean(props.disabled);

  const start = useMemo(() => filled(schema.fields, initial ?? {}), [schema, initial]);
  const [draft, setDraft] = useState<Draft>(start);
  // The draft as it is now, for what goes on beside the drawing: a file that
  // comes in, and a submit that waited for one.
  const held = useRef<Draft>(start);
  // Whether there is something in it that was changed by hand and not saved.
  // A change can come between a drawing of the page and what the form makes
  // of that, so it is known at once and not by the next drawing.
  const dirty = useRef(false);
  const mark = useCallback((on: boolean) => {
    dirty.current = on;
  }, []);
  const words = (what: Draft) => typedIn(schema.fields, what, begun.current);
  useHolds(node.id, () => {
    if (!dirty.current) return [];
    const said = words(held.current);
    return said.length ? said : [""];
  });
  // Who sends it, cancels it or follows a link has left its fields. What is
  // typed while it is being saved is not saved with it, and the window it is
  // in can close on that.
  useTyping(node.id, () => {
    const at = document.activeElement;
    const inside = under.current !== edits.current && Boolean(at?.closest(FIELDS)) && Boolean(formRef.current?.contains(at));
    return dirty.current && (late.current || inside) ? words(held.current) : [];
  });
  const [issues, setIssues] = useState<Issue[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const formId = props.form_id ? String(props.form_id) : null;
  useEffect(() => {
    if (formId === null) return;
    setSaving(formId, submitting);
    return () => setSaving(formId, false);
  }, [formId, submitting]);
  // Whether it was last changed while it was being saved.
  const late = useRef(false);
  const busy = useRef(false);
  busy.current = submitting;

  // A new `initial` replaces a clean draft, never a dirty one. With the same
  // `initial` the form was drawn again for something else, a label say, and
  // what is filled in stays, next to the fields that are new.
  const opened = useRef({ start: start[START], fields: shapes(schema.fields) });
  const latest = useRef(start);
  latest.current = start;
  // The draft as it was last sent, and as it was last accepted, for as long
  // as the form has not opened anew since.
  const sent = useRef<Draft>(start);
  const accepted = useRef<Draft | null>(null);
  // What the draft was begun from, as the form showed it.
  const begun = useRef<Draft>(start);
  // What was accepted is the page's now, which opens the form with it: an id
  // that a new record got, say. What was changed by hand since stays on top.
  const goOn = () => {
    const next = latest.current;
    if (!accepted.current || next[START] === opened.current.start) return false;
    const draft = onTopOf(next, held.current, accepted.current);
    accepted.current = null;
    if (!draft) return false;
    held.current = draft;
    opened.current = { start: next[START], fields: shapes(schema.fields) };
    begun.current = next;
    setDraft(held.current);
    return true;
  };
  // The session does not know any more what the draft was begun from: the tab
  // was away for so long that it has another one, say. What was changed by
  // hand is laid on the form as it is now, for the person to look over.
  const beginAgain = () => {
    const next = latest.current;
    if (next[START] === opened.current.start) return false;
    const draft = onTopOf(next, held.current, begun.current, false);
    if (!draft) return false;
    held.current = draft;
    opened.current = { start: next[START], fields: shapes(schema.fields) };
    begun.current = next;
    setDraft(draft);
    return true;
  };
  useLayoutEffect(() => {
    if (dirty.current && goOn()) return;
    const was = opened.current;
    const fields = shapes(schema.fields);
    const again = start[START] === was.start;
    if (!dirty.current && !again) {
      held.current = start;
      accepted.current = null;
    } else {
      // A field that takes something else now, another model's by the same
      // name say, begins with its own start, unless there is work to lose.
      const stays = ([name]: [string, unknown]) => dirty.current || fields[name] === was.fields[name];
      held.current = { ...start, ...Object.fromEntries(Object.entries(held.current).filter(stays)) };
    }
    opened.current = { start: dirty.current ? was.start : start[START], fields };
    if (!dirty.current || again) begun.current = start;
    setDraft(held.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [start]);

  // A submit that was on its way as the connection went is sent again when it
  // is back, so the button stays off. It is on again when that comes to
  // nothing: another session, or no word of it for long after a cut.
  const cut = useRef(false);
  // How often the draft was changed by hand, and how often it was when it was
  // sent. What is typed while a form is being saved is not saved with it.
  const edits = useRef(0);
  const sentAt = useRef(0);
  // The same while it is on its way, and has no answer yet.
  const under = useRef<number | null>(null);
  useEffect(
    () =>
      onStatus((s) => {
        if (s !== "open") cut.current = true;
      }),
    [],
  );
  // The last word on one that was sent before can come when the next is on
  // its way, after a cut, and is not about that one.
  const nth = useRef(0);
  const say = (what: Draft) => {
    const session = getSessionId();
    const mine = (nth.current += 1);
    cut.current = false;
    sentAt.current = edits.current;
    under.current = edits.current;
    sent.current = what;
    void emitAsked(node.id, "submit", what, words(what)).then((through) => {
      if (nth.current === mine && (through || cut.current || getSessionId() !== session)) setSubmitting(false);
    });
  };

  // A submit that takes a moment says so on the button. One that is answered
  // at once shows nothing, so the button does not flicker on every save.
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (!submitting) {
      setSlow(false);
      return;
    }
    const timer = setTimeout(() => setSlow(true), SLOW_MS);
    return () => clearTimeout(timer);
  }, [submitting]);

  const settle = useRef(goOn);
  settle.current = goOn;
  const renew = useRef(beginAgain);
  renew.current = beginAgain;
  useEffect(() => {
    const onIssues = (e: Event) => {
      const d = (e as CustomEvent<{ node: string; issues: Issue[] }>).detail;
      if (d.node !== node.id) return;
      if (d.issues.length) under.current = null;
      const again = d.issues.some((i) => i.code === "form_changed") && renew.current();
      setIssues(again ? [{ pointer: "", message: t("form_again") }] : d.issues);
      setSubmitting(false);
      if (d.issues.length) return;
      accepted.current = sent.current;
      if (edits.current === sentAt.current) mark(false);
      settle.current();
    };
    window.addEventListener("mw:form-issues", onIssues);
    return () => {
      window.removeEventListener("mw:form-issues", onIssues);
    };
  }, [node.id]);

  // The page did not take the submit: it is not answered, and what was
  // filled in can be sent again.
  useUnheard(node.id, "submit", (lost) => {
    // It keeps what is in it. With the session gone nobody knows whether it
    // was saved, and that is said, since it looks as it does when it was.
    // What was sent is told of as well when something was typed over it.
    if (!lost.ended) lost.back = true;
    else if (edits.current === sentAt.current) lost.text = "";
    under.current = null;
    setSubmitting(false);
  });

  // An issue for a place with no field of its own, one tag of a list of
  // tags or a field the form leaves out, is said at the nearest field above
  // it, and at the foot of the form when there is none. Which fields there
  // are is read off the form as it was drawn.
  const formRef = useRef<HTMLFormElement>(null);
  const [moved, setMoved] = useState<Issue[]>([]);
  useEffect(() => {
    const form = formRef.current;
    if (!form) return;
    const drawn = (pointer: string) => pointer === "" || form.querySelector(`[data-field="${CSS.escape(pointer)}"]`) !== null;
    const next: Issue[] = [];
    for (const issue of [...serverIssues, ...issues]) {
      let pointer = issue.pointer;
      if (drawn(pointer)) continue;
      while (!drawn(pointer)) {
        const cut = pointer.lastIndexOf("/");
        pointer = cut > 0 ? pointer.slice(0, cut) : "";
      }
      next.push({ pointer, message: issue.message });
    }
    setMoved((was) => (JSON.stringify(was) === JSON.stringify(next) ? was : next));
  }, [serverIssues, issues, draft, schema]);

  const allIssues = useMemo(() => [...serverIssues, ...issues, ...moved], [serverIssues, issues, moved]);
  const issueFor = useCallback((pointer: string) => allIssues.filter((i) => i.pointer === pointer), [allIssues]);

  const change = useCallback((pointer: string, next: (was: unknown) => unknown) => {
    held.current = setAt(held.current, pointer, next(getAt(held.current, pointer))) as Draft;
    edits.current += 1;
    late.current = busy.current;
    setDraft(held.current);
    mark(true);
    // What was said of the places under this one was said of what it held
    // before: the rows of a list that has lost one, the fields of a variant
    // that was swapped for another.
    setIssues((was) => (was.some((i) => i.pointer.startsWith(`${pointer}/`)) ? was.filter((i) => !i.pointer.startsWith(`${pointer}/`)) : was));
  }, []);

  const update = useCallback((pointer: string, value: unknown) => change(pointer, () => value), [change]);

  // The files on their way into the form, each answering whether it got
  // there. The form is being filled in from when one was chosen.
  const coming = useRef(new Set<Promise<boolean>>());
  const sending = useCallback((files: Promise<boolean>) => {
    const one: Promise<boolean> = files.finally(() => coming.current.delete(one));
    coming.current.add(one);
    mark(true);
  }, []);
  const here = useRef(true);
  useEffect(() => {
    here.current = true;
    return () => {
      here.current = false;
    };
  }, []);

  // A submit waits for the files that are on their way. When one of them is
  // refused its field says so, and the form is for the person to look at.
  const submit = async () => {
    if (!props.on_submit || submitting || disabled || readOnly) return;
    setSubmitting(true);
    let all = true;
    while (coming.current.size) all = (await Promise.all(coming.current)).every(Boolean) && all;
    if (!here.current) return;
    if (all) say(held.current);
    else setSubmitting(false);
  };

  const layout = props.layout;
  const orientation = layout === "horizontal" ? "horizontal" : "vertical";
  // A count of columns is for a screen wide enough to hold them. Below
  // that the fields are under each other.
  const gridCols = typeof layout === "number" ? layout : 0;
  const ctx: Ctx = { node: node.id, draft, update, change, sending, issueFor, disabled: disabled || readOnly, readOnly, orientation, columns: gridCols > 0 };

  return (
    <form
      ref={formRef}
      id={props.form_id ? `mw-form-${String(props.form_id)}` : undefined}
      className={cn("flex flex-col gap-5", props.cls as string)}
      // What a field takes is for the server to say, in the theme's words and
      // knowing what the form opened with. Only a date that is half typed is
      // the browser's to tell of, since it hands over nothing.
      noValidate
      onSubmit={(e) => {
        e.preventDefault();
        const half = Array.from(e.currentTarget.elements).find((c) => c instanceof HTMLInputElement && c.validity.badInput);
        if (half) (half as HTMLInputElement).reportValidity();
        else void submit();
      }}
    >
      <FieldGroup className={cn(gridCols > 0 && "mw-grid grid gap-4")} style={gridCols > 0 ? (gridColumns({ sm: 1, md: gridCols }) as CSSProperties) : undefined}>
        <Beside on={orientation === "horizontal"}>
          <Fields fields={schema.fields} base="" schemaBase="" ctx={ctx} />
        </Beside>
      </FieldGroup>
      {issueFor("").length ? <FieldError errors={issueFor("")} /> : null}
      {props.submit || props.cancel ? (
        <div className="flex items-center gap-2">
          {props.submit ? (
            <Button type="submit" disabled={disabled || readOnly || submitting} aria-busy={slow || undefined}>
              {slow ? <Spinner /> : null}
              {String(props.submit)}
            </Button>
          ) : null}
          {props.cancel ? (
            <Button type="button" variant="outline" onClick={() => props.on_cancel && emit("cancel")}>
              {String(props.cancel)}
            </Button>
          ) : null}
        </div>
      ) : null}
    </form>
  );
};

interface Ctx {
  node: string;
  draft: Draft;
  update: (pointer: string, value: unknown) => void;
  // As `update`, from what the field holds by then.
  change: (pointer: string, next: (was: unknown) => unknown) => void;
  // Files are on their way into the form, for a submit to wait for.
  sending: (files: Promise<boolean>) => void;
  issueFor: (pointer: string) => Issue[];
  disabled: boolean;
  readOnly: boolean;
  orientation: "vertical" | "horizontal";
  // The form is laid out in columns, which the fields of a row and of a
  // union follow.
  columns: boolean;
}

// The columns of the form, for fields that are not its direct children. The
// counts are variables of the form's own grid, handed down.
const inColumns = "mw-grid grid gap-4";
// The fields of a form with its labels beside them: the labels share one
// column, and what belongs to a field stands under it in the other.
const beside = "mw-beside grid gap-x-4";

// The rows of such a form, inside the group they fill. The group is what
// says how much room there is, and with too little of it the label goes
// above its field.
function Beside({ on, children }: { on: boolean; children: ReactNode }) {
  return on ? <div className={cn(beside, "gap-y-5")}>{children}</div> : <>{children}</>;
}

// Renders a list of fields whose schema pointers start at `schemaBase`, into the
// draft at `base`. Grouped fields become fieldsets in order of first appearance.
function Fields({ fields, base, schemaBase, ctx }: { fields: FieldSpec[]; base: string; schemaBase: string; ctx: Ctx }) {
  const groups: { name: string | null; fields: FieldSpec[] }[] = [];
  // A group is one cell of a form in columns, and too narrow for columns
  // of its own.
  const inGroup = ctx.columns ? { ...ctx, columns: false } : ctx;
  for (const f of fields) {
    const g = f.group ?? null;
    let bucket = groups.find((b) => b.name === g);
    if (!bucket) {
      bucket = { name: g, fields: [] };
      groups.push(bucket);
    }
    bucket.fields.push(f);
  }
  return (
    <>
      {groups.map((g, i) =>
        g.name ? (
          <FieldSet key={g.name}>
            <FieldLegend>{g.name}</FieldLegend>
            <FieldGroup>
              <Beside on={ctx.orientation === "horizontal"}>
                {g.fields.map((f) => (
                  <OneField key={f.pointer} f={f} base={base} schemaBase={schemaBase} ctx={inGroup} />
                ))}
              </Beside>
            </FieldGroup>
          </FieldSet>
        ) : (
          g.fields.map((f) => <OneField key={`${i}:${f.pointer}`} f={f} base={base} schemaBase={schemaBase} ctx={ctx} />)
        ),
      )}
    </>
  );
}

// A name for each row of a list that stays with it when a row above it goes,
// so that what the tab knows of a row, a file on its way to it, goes along.
// `drop` takes a row by its name, and says at which place it was.
function useRowNames(count: number): { names: number[]; drop: (name: number) => number } {
  const names = useRef<number[]>([]);
  const next = useRef(0);
  while (names.current.length < count) names.current.push(next.current++);
  names.current.length = count;
  const drop = (name: number) => {
    const at = names.current.indexOf(name);
    if (at >= 0) names.current.splice(at, 1);
    return at;
  };
  return { names: [...names.current], drop };
}

const listOf = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);

function ListField({ f, pointer, value, ctx }: { f: FieldSpec; pointer: string; value: unknown; ctx: Ctx }) {
  const items = listOf(value);
  const rows = useRowNames(items.length);
  const errors = ctx.issueFor(pointer);
  const Plus = icon("plus");
  const Trash = icon("trash-2");
  return (
    // Rows of fields want the form's whole width, so in a form laid out in
    // columns a list and a union lie across all of them.
    <FieldSet data-field={pointer} className="col-span-full">
      <FieldLegend className={f.tooltip ? "flex items-center gap-1.5" : undefined}>
        <Tipped text={f.tooltip}>{f.label}</Tipped>
        {f.tooltip ? <InfoTip text={f.tooltip} /> : null}
      </FieldLegend>
      {f.help ? <FieldDescription>{f.help}</FieldDescription> : null}
      <div className="flex flex-col gap-(--mw-field-gap)">
        {items.map((_, i) => (
          <div key={rows.names[i]} className="flex items-start gap-2 rounded-lg border p-3">
            <div className={cn("min-w-0 grow", ctx.columns ? inColumns : ctx.orientation === "horizontal" ? cn(beside, "gap-y-3") : "flex flex-col gap-3")}>
              <ItemField item={f.item!} pointer={`${pointer}/${i}`} schemaPointer={f.pointer} ctx={ctx} />
            </div>
            {!ctx.disabled ? (
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label={t("remove")}
                onClick={() => {
                  // By its name, since the list can have changed since it was drawn.
                  const at = rows.drop(rows.names[i]!);
                  if (at >= 0) ctx.change(pointer, (now) => listOf(now).filter((__, j) => j !== at));
                }}
              >
                {Trash ? <Trash /> : "×"}
              </Button>
            ) : null}
          </div>
        ))}
        {!ctx.disabled ? (
          <Button type="button" variant="outline" size="sm" className="self-start" onClick={() => ctx.change(pointer, (now) => [...listOf(now), itemDefault(f.item)])}>
            {Plus ? <Plus /> : null}
            {f.item_label ? t("add_item", { item: f.item_label.toLowerCase(), Item: f.item_label }) : t("add")}
          </Button>
        ) : null}
      </div>
      {errors.length ? <FieldError errors={errors} /> : null}
    </FieldSet>
  );
}

// The widgets that are several controls, or one with its parts. No label can
// point at one of these, so they point at their label.
const SEVERAL = new Set(["radio", "checkboxes", "toggle", "slider"]);

function OneField({ f, base, schemaBase, ctx }: { f: FieldSpec; base: string; schemaBase: string; ctx: Ctx }) {
  const pointer = rebase(base, f.pointer, schemaBase);
  const value = getAt(ctx.draft, pointer);
  const errors = ctx.issueFor(pointer);
  const invalid = errors.length > 0;
  const set = (v: unknown) => ctx.update(pointer, v);
  // The form is part of it: another on the page may have a field of the name.
  const id = `f-${ctx.node}${pointer}`.replace(/[^a-zA-Z0-9-]/g, "_");

  if (f.widget === "hidden") return null;

  if (f.widget === "fieldset") {
    const inside = value === null || value === undefined ? withStart(ctx, pointer, () => defaults(f.fields ?? [])) : ctx;
    return (
      <FieldSet data-field={pointer}>
        <FieldLegend className={f.tooltip ? "flex items-center gap-1.5" : undefined}>
          <Tipped text={f.tooltip}>{f.label}</Tipped>
          {f.tooltip ? <InfoTip text={f.tooltip} /> : null}
        </FieldLegend>
        {f.help ? <FieldDescription>{f.help}</FieldDescription> : null}
        <FieldGroup>
          <Beside on={ctx.orientation === "horizontal"}>
            {/* A model in a model is one cell of a form in columns, as a group is. */}
            <Fields fields={f.fields ?? []} base={pointer} schemaBase={f.pointer} ctx={ctx.columns ? { ...inside, columns: false } : inside} />
          </Beside>
        </FieldGroup>
        {invalid ? <FieldError errors={errors} /> : null}
      </FieldSet>
    );
  }

  if (f.widget === "list") return <ListField f={f} pointer={pointer} value={value} ctx={ctx} />;

  if (f.widget === "union") {
    return (
      <FieldSet data-field={pointer} className="col-span-full">
        <FieldLegend className={f.tooltip ? "flex items-center gap-1.5" : undefined}>
          <Tipped text={f.tooltip}>{f.label}</Tipped>
          {f.tooltip ? <InfoTip text={f.tooltip} /> : null}
        </FieldLegend>
        <FieldGroup className={ctx.columns ? inColumns : undefined}>
          <Beside on={ctx.orientation === "horizontal"}>
            <ItemField item={f} pointer={pointer} schemaPointer={f.pointer} ctx={ctx} />
          </Beside>
        </FieldGroup>
        {invalid ? <FieldError errors={errors} /> : null}
      </FieldSet>
    );
  }

  const control = <Control f={f} id={id} value={value} set={set} ctx={ctx} invalid={invalid} pointer={pointer} />;
  const inline = f.widget === "switch" || f.widget === "checkbox";

  const switched = (
    <>
      {control}
      <div className="flex flex-col gap-0.5">
        <Marked text={f.tooltip}>
          <FieldLabel htmlFor={id}>
            <Tipped text={f.tooltip}>{f.label}</Tipped>
          </FieldLabel>
        </Marked>
        {f.help ? <FieldDescription>{f.help}</FieldDescription> : null}
      </div>
    </>
  );
  const besideLabels = ctx.orientation === "horizontal";

  return (
    <Field
      data-field={pointer}
      orientation={inline ? "horizontal" : ctx.orientation}
      data-invalid={invalid || undefined}
      // Beside its label a field is a row of the form's two columns, the
      // label's text level with the first line of what the field holds.
      className={besideLabels ? "grid grid-cols-subgrid items-baseline gap-x-4 gap-y-1.5" : undefined}
    >
      {inline ? (
        // A switch and a checkbox have their label after them, so in a
        // form with its labels beside its fields both stand in the
        // column of the fields.
        besideLabels ? <div className="flex items-center gap-2">{switched}</div> : switched
      ) : (
        <>
          <Marked text={f.tooltip}>
            <FieldLabel {...(SEVERAL.has(f.widget) ? { id: `${id}-label` } : { htmlFor: id })}>
              <Tipped text={f.tooltip}>{f.label}</Tipped>
              {f.required ? <span className="text-destructive"> *</span> : null}
            </FieldLabel>
          </Marked>
          {control}
          {f.help ? <FieldDescription>{f.help}</FieldDescription> : null}
        </>
      )}
      {invalid ? <FieldError errors={errors} /> : null}
    </Field>
  );
}

// The fields of a model that is not there, which a person can fill in. They
// show what the model has for them, and all of that comes with the first one
// that is changed.
function withStart(ctx: Ctx, pointer: string, start: () => Draft): Ctx {
  const change = (at: string, next: (was: unknown) => unknown) =>
    ctx.change(pointer, (was) => {
      const model = was ?? start();
      const inside = at.slice(pointer.length);
      return setAt(model, inside, next(getAt(model, inside)));
    });
  return { ...ctx, draft: setAt(ctx.draft, pointer, start()) as Draft, change, update: (at, value) => change(at, () => value) };
}

// A list item or a union value: a fieldset's fields, or a variant chosen by its tag.
function ItemField({ item, pointer, schemaPointer, ctx }: { item: FieldSpec; pointer: string; schemaPointer: string; ctx: Ctx }) {
  if (item.widget === "union") {
    const current = getAt(ctx.draft, pointer) as Record<string, unknown> | null;
    const disc = item.discriminator ?? "type";
    // One that may be none has no fields until its type is chosen.
    const known = current ? variantOf(item, current) : undefined;
    const variant = known ?? (current || !item.clearable ? item.variants?.[0] : undefined);
    const tag = known ? String(known.tag) : "";
    return (
      <>
        <Field>
          <FieldLabel>{t("type")}</FieldLabel>
          <Select
            value={tag || null}
            disabled={ctx.disabled}
            items={(item.variants ?? []).map((v) => ({ value: String(v.tag), label: v.label }))}
            onValueChange={(v) => {
              const next = item.variants?.find((x) => String(x.tag) === v);
              if (next) ctx.update(pointer, { ...defaults(next.fields), ...carried(variant, next, current), [disc]: next.tag });
            }}
          >
            <SelectTrigger className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {(item.variants ?? []).map((v) => (
                <SelectItem key={String(v.tag)} value={String(v.tag)}>
                  {v.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>
        {variant ? <Fields fields={variant.fields} base={pointer} schemaBase={schemaPointer} ctx={ctx} /> : null}
      </>
    );
  }
  if (item.widget === "fieldset") {
    return <Fields fields={item.fields ?? []} base={pointer} schemaBase={schemaPointer} ctx={ctx} />;
  }
  const value = getAt(ctx.draft, pointer);
  return <Control f={item} id={`f${pointer.replace(/[^a-zA-Z0-9]/g, "_")}`} value={value} set={(v) => ctx.update(pointer, v)} ctx={ctx} invalid={false} pointer={pointer} />;
}

// The files a field holds, as the upload route answered them.
const isRef = (v: unknown): v is FileRef => typeof v === "object" && v !== null && typeof (v as FileRef).id === "string";
const refsIn = (value: unknown): FileRef[] => (Array.isArray(value) ? (value as unknown[]) : [value]).filter(isRef);

// A file field: uploads go to the form's node, named by the field's pointer, and the
// draft keeps what the upload route answered; the server swaps that for its own record.
function FileControl({ f, id, value, ctx, pointer, multiple }: { f: FieldSpec; id: string; value: unknown; ctx: Ctx; pointer: string; multiple: boolean }) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const Up = icon("upload");
  const Remove = icon("x");
  const files = refsIn(value);
  const most = multiple ? (f.max_files ?? 10) : 1;
  const canAdd = !ctx.disabled && busy === null && files.length < most;
  // Where the field is in the draft, which another place can be by the time
  // a file is in: a row above it may have gone. Null once its own has.
  const at = useRef<string | null>(null);
  useLayoutEffect(() => {
    at.current = pointer;
    return () => {
      at.current = null;
    };
  }, [pointer]);
  const send = async (all: File[]): Promise<boolean> => {
    const taken = all.slice(0, most - files.length);
    const past = all.slice(taken.length);
    setErrors(past.length ? [notTaken(past, most)] : []);
    const done: FileRef[] = [];
    let refused = false;
    const stayed = await uploadAll(
      ctx.node,
      taken,
      {
        sending: (file) => setBusy(file.name),
        stored: (ref) => done.push(ref),
        refused: (file, reason) => {
          refused = true;
          setErrors((said) => [...said, `${file.name}: ${reason}`]);
        },
      },
      pointer,
    );
    setBusy(null);
    if (inputRef.current) inputRef.current.value = "";
    // With the field gone there is no place for them, and nothing to say.
    if (at.current === null) return true;
    if (stayed && done.length) ctx.change(at.current, (now) => (multiple ? [...refsIn(now), ...done] : done[0]));
    return stayed && !refused;
  };
  const take = (list: FileList | null) => {
    if (list?.length && canAdd) ctx.sending(send(Array.from(list)));
  };
  const remove = (ref: FileRef) => ctx.change(pointer, (now) => (multiple ? refsIn(now).filter((x) => x.id !== ref.id) : null));
  return (
    <div className="flex flex-col gap-2">
      {files.map((ref) => (
        <div key={ref.id} className="flex items-center gap-2 rounded-lg border px-2.5 py-1.5 text-sm">
          <span className="truncate">{ref.name}</span>
          <span className="text-xs text-muted-foreground">{formatSize(ref.size)}</span>
          {!ctx.disabled ? (
            <Button type="button" variant="ghost" size="icon-xs" className="ml-auto" aria-label={t("remove")} onClick={() => remove(ref)}>
              {Remove ? <Remove /> : "×"}
            </Button>
          ) : null}
        </div>
      ))}
      {canAdd ? (
        <Button type="button" variant="outline" size="sm" className="self-start" onClick={() => inputRef.current?.click()}>
          {Up ? <Up /> : null}
          {t("choose")}
        </Button>
      ) : null}
      {busy ? <span className="text-xs text-muted-foreground">{busy}…</span> : null}
      {errors.length ? (
        <div className="flex flex-col gap-0.5 text-xs text-destructive">
          {errors.map((line, i) => (
            <span key={i}>{line}</span>
          ))}
        </div>
      ) : null}
      {/* Off when the button is not there: the field's label presses this too. */}
      <input id={id} ref={inputRef} type="file" className="hidden" disabled={!canAdd} accept={f.accept?.join(",") || undefined} multiple={multiple} onChange={(e) => take(e.target.files)} />
    </div>
  );
}

// A field of tags holds what was typed for as long as that says the tags it
// has. A text made from the tags at every key would lose the comma, and with
// it the way to a second one.
export function readTags(text: string, numbers: boolean, exact = false): (string | number)[] {
  // One with a comma in it stands between quotes, a quote in it twice.
  return (text.match(/(?:\s*"(?:[^"]|"")*"\s*(?=,|$))|[^,]+/g) ?? [])
    .map((s) => s.trim())
    .map((s) => (/^"(?:[^"]|"")*"$/.test(s) ? s.slice(1, -1).replaceAll('""', '"').trim() : s))
    .filter(Boolean)
    .map((s) => (numbers ? ((exact ? digitsTyped : numberOf)(s, "en-US") ?? s) : s));
}

export function writeTags(tags: unknown[]): string {
  return tags.map((tag) => (/^"|,/.test(String(tag)) ? `"${String(tag).replaceAll('"', '""')}"` : String(tag))).join(", ");
}

function TagsInput({ value, numbers, exact, onChange, ...props }: { value: unknown[]; numbers: boolean; exact?: boolean; onChange: (tags: unknown[]) => void } & Pick<React.ComponentProps<"input">, "id" | "disabled" | "placeholder" | "aria-invalid">) {
  const [text, setText] = useState("");
  const shown = JSON.stringify(readTags(text, numbers, exact)) === JSON.stringify(value) ? text : writeTags(value);
  return (
    <Input
      {...props}
      value={shown}
      onChange={(e) => {
        setText(e.target.value);
        onChange(readTags(e.target.value, numbers, exact));
      }}
    />
  );
}

function Control({ f, id, value, set, ctx, invalid, pointer }: { f: FieldSpec; id: string; value: unknown; set: (v: unknown) => void; ctx: Ctx; invalid: boolean; pointer: string }) {
  const common = { id, disabled: ctx.disabled, "aria-invalid": invalid || undefined };
  const group = { id, "aria-labelledby": `${id}-label` };
  const str = value === null || value === undefined ? "" : String(value);
  switch (f.widget) {
    case "file":
    case "files":
      return <FileControl f={f} id={id} value={value} ctx={ctx} pointer={pointer} multiple={f.widget === "files"} />;
    case "textarea":
      return counted(f, id, str, <Textarea {...common} {...described(f, id)} value={str} rows={typeof f.rows === "number" ? f.rows : undefined} maxLength={f.max_length} placeholder={f.placeholder ?? undefined} readOnly={ctx.readOnly} onChange={(e) => set(e.target.value || (f.clearable ? null : ""))} />);
    case "password":
      return <PasswordInput {...common} value={str} placeholder={f.placeholder ?? undefined} onChange={(e) => set(e.target.value || (f.clearable ? null : ""))} />;
    case "number":
      return (
        <NumberField
          {...common}
          value={value}
          exact={f.exact}
          min={f.min}
          max={f.max}
          step={f.step}
          placeholder={f.placeholder ?? undefined}
          readOnly={ctx.readOnly}
          onNumber={set}
        />
      );
    case "slider": {
      const min = f.min ?? 0;
      const num = typeof value === "number" ? value : min;
      return (
        <div className="flex items-center gap-3">
          <Slider {...group} value={num} min={min} max={f.max ?? 100} step={f.step ?? 1} disabled={ctx.disabled} onValueChange={(v) => set(Array.isArray(v) ? Number(v[0]) : Number(v))} />
          <span className="w-10 text-right text-sm tabular-nums text-muted-foreground">{written(num, locale())}</span>
        </div>
      );
    }
    case "switch":
      return <Switch id={id} checked={Boolean(value)} disabled={ctx.disabled} onCheckedChange={(c) => set(Boolean(c))} />;
    case "checkbox":
      return <Checkbox id={id} checked={Boolean(value)} disabled={ctx.disabled} onCheckedChange={(c) => set(Boolean(c))} />;
    case "select": {
      // An empty text is nothing chosen, unless it is one of the choices.
      const blank = blankChosen(value, f.options ?? []);
      return (
        <Select<string | number | boolean> value={value === undefined || (value === "" && !blank) ? null : (value as string | number | boolean | null)} disabled={ctx.disabled} items={(f.options ?? []).map((o) => ({ value: o.value, label: optionLabel(o, "size-4", true) }))} onValueChange={(v) => set(v)}>
          <SelectTrigger id={id} className="w-full" aria-invalid={invalid || undefined} {...(blank ? CHOSEN : undefined)}>
            <SelectValue placeholder={blank ? undefined : (f.placeholder ?? t("choose"))} />
          </SelectTrigger>
          <SelectContent>
            {grouped(f.options ?? []).map((bucket, i) => (
              <SelectGroup key={bucket.group ?? i}>
                {bucket.group ? <SelectLabel>{bucket.group}</SelectLabel> : null}
                {bucket.items.map((o) => (
                  <SelectItem key={String(o.value)} value={o.value} disabled={Boolean(o.disabled)}>
                    {optionLabel(o)}
                  </SelectItem>
                ))}
              </SelectGroup>
            ))}
          </SelectContent>
        </Select>
      );
    }
    case "radio":
      return (
        <RadioGroup {...group} value={value as string | null} disabled={ctx.disabled} onValueChange={(v) => set(v)}>
          {(f.options ?? []).map((o) => (
            <div key={String(o.value)} className={cn("flex gap-2", o.description ? "items-start" : "items-center")}>
              <RadioGroupItem id={`${id}-${String(o.value)}`} value={o.value as string} disabled={Boolean(o.disabled)} />
              <div className="grid gap-0.5 leading-none">
                <Label htmlFor={`${id}-${String(o.value)}`}>{optionLabel(o)}</Label>
                {o.description ? <p className="text-xs text-muted-foreground">{o.description}</p> : null}
              </div>
            </div>
          ))}
        </RadioGroup>
      );
    case "toggle": {
      // The group goes by strings, and a field's value may be a number or
      // a boolean, so each item is named by its value as text and a press
      // is turned back into the value the choice stands for.
      const choices = f.options ?? [];
      return (
        <ToggleGroup
          {...group}
          value={value === null || value === undefined ? [] : [String(value)]}
          disabled={ctx.disabled}
          onValueChange={(v) => {
            const pressed = (v as unknown[])[0];
            const chosen = choices.find((o) => String(o.value) === pressed);
            set(chosen ? chosen.value : null);
          }}
        >
          {choices.map((o) => (
            <ToggleGroupItem key={String(o.value)} value={String(o.value)} disabled={Boolean(o.disabled)}>
              {optionLabel(o)}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
      );
    }
    case "multiselect":
      return (
        <MultiSelectControl
          id={id}
          options={(f.options ?? []).map((o) => ({ ...o, value: String(o.value) }))}
          value={Array.isArray(value) ? (value as unknown[]).map(String) : []}
          placeholder={f.placeholder ?? undefined}
          max={f.max_items ?? null}
          sortable={Boolean(f.sortable)}
          disabled={ctx.disabled}
          invalid={invalid}
          // It goes by text, as the group of toggles does.
          onChange={(next) => set(next.map((text) => (f.options ?? []).find((o) => String(o.value) === text)?.value ?? text))}
        />
      );
    case "date":
      return (
        <DatePickerControl
          id={id}
          value={typeof value === "string" ? value : null}
          min={f.min_date ?? null}
          max={f.max_date ?? null}
          clearable={Boolean(f.clearable)}
          placeholder={f.placeholder ?? undefined}
          disabled={ctx.disabled}
          invalid={invalid}
          onChange={(next) => set(typeof next === "string" ? next : null)}
        />
      );
    case "color":
      return (
        <ColorPickerControl
          id={id}
          value={typeof value === "string" ? value : null}
          swatches={f.swatches}
          clearable={Boolean(f.clearable)}
          placeholder={f.placeholder ?? undefined}
          disabled={ctx.disabled}
          invalid={invalid}
          onChange={(next) => set(next)}
        />
      );
    case "checkboxes": {
      const arr = Array.isArray(value) ? (value as unknown[]) : [];
      return (
        <div role="group" {...group} className="flex flex-col gap-2">
          {(f.options ?? []).map((o) => {
            const cid = `${id}-${String(o.value)}`;
            return (
              <div key={cid} className={cn("flex gap-2", o.description ? "items-start" : "items-center")}>
                <Checkbox id={cid} checked={arr.includes(o.value)} disabled={ctx.disabled || Boolean(o.disabled)} onCheckedChange={(c) => set(c ? [...arr.filter((x) => x !== o.value), o.value] : arr.filter((x) => x !== o.value))} />
                <div className="grid gap-0.5 leading-none">
                  <Label htmlFor={cid}>{optionLabel(o)}</Label>
                  {o.description ? <p className="text-xs text-muted-foreground">{o.description}</p> : null}
                </div>
              </div>
            );
          })}
        </div>
      );
    }
    case "tags":
      return <TagsInput {...common} value={Array.isArray(value) ? (value as unknown[]) : []} numbers={f.item?.widget === "number"} exact={f.item?.exact} placeholder={f.placeholder ?? "a, b, c"} onChange={set} />;
    case "datetime":
      return <Moment id={id} value={str} disabled={ctx.disabled} readOnly={ctx.readOnly} invalid={invalid} onChange={set} />;
    default:
      return counted(f, id, str, <Input {...common} {...described(f, id)} value={str} maxLength={f.max_length} placeholder={f.placeholder ?? undefined} readOnly={ctx.readOnly} onChange={(e) => set(e.target.value || (f.clearable ? null : ""))} />);
  }
}

// A date and a time. The date is chosen from the calendar and shown as every
// other date is. The browser has one field for both, which goes by its own
// language: 03/04 is another day in one that is English. The part that is
// filled in stands there on its own until the other one is, and is refused
// when it is sent like that. A zone the value came with goes back with it.
const MOMENT = /^(\d{4}-\d\d-\d\d)?(?:T(\d\d:\d\d)?(?::\d\d(?:\.\d+)?)?(Z|[+-]\d\d:?\d\d)?)?$/i;
function Moment({ id, value, disabled, invalid, readOnly, onChange }: { id: string; value: string; disabled?: boolean; invalid?: boolean; readOnly?: boolean; onChange: (v: string | null) => void }) {
  const [, day = "", time = "", zone = ""] = MOMENT.exec(value) ?? [];
  const kept = useRef("");
  if (zone) kept.current = zone;
  const say = (day: string, time: string) => onChange(day || time ? `${day}T${time}${day && time ? kept.current : ""}` : null);
  return (
    <div className="flex gap-2">
      <div className="min-w-0 grow">
        <DatePickerControl id={id} value={day || null} disabled={disabled || readOnly} invalid={invalid} onChange={(next) => say(typeof next === "string" ? next : "", time)} />
      </div>
      <Input type="time" className="w-32 shrink-0" aria-labelledby={`${id}-label`} aria-invalid={invalid || undefined} disabled={disabled} readOnly={readOnly} value={time} onChange={(e) => say(day, e.target.value)} />
    </div>
  );
}

// Whether a field shows its count: one that was asked to, and holds text.
function counts(f: FieldSpec): boolean {
  return Boolean(f.counter) && (f.widget === "textarea" || f.widget === "input");
}

// A text field that was asked to show its count, with the count under it.
function counted(f: FieldSpec, id: string, text: string, field: ReactElement) {
  if (!counts(f)) return field;
  return (
    <div className="flex w-full min-w-0 flex-col">
      {field}
      <Count id={`${id}-count`} length={text.length} max={limitOf(f.max_length)} />
    </div>
  );
}

function described(f: FieldSpec, id: string) {
  return counts(f) ? { "aria-describedby": `${id}-count` } : {};
}

export function labelFor(f: FieldSpec): ReactNode {
  return f.label;
}
