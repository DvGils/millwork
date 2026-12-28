// The Form: a field spec from Python, a draft kept here, issues by JSON pointer.

import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type ReactElement, type ReactNode } from "react";
import type { Renderer } from "../render";
import { cn } from "cn";
import { icon } from "../icons";
import { Count, grouped, limitOf, PasswordInput } from "./inputs";
import { blankChosen, CHOSEN, optionLabel } from "./option-label";
import { InfoTip, Marked, Tipped } from "./info-tip";
import { t } from "../theme";
import { onStatus } from "../ws";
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
  tag: string;
  label: string;
  fields: FieldSpec[];
  unseen?: string[];
}

interface Issue {
  pointer: string;
  message: string;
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
    case "switch":
    case "checkbox":
      return false;
    case "union": {
      const v = f.variants?.[0];
      return v ? { ...(defaults(v.fields)), ...(f.discriminator ? { [f.discriminator]: v.tag } : {}) } : null;
    }
    default:
      return f.clearable ? null : f.required ? "" : null;
  }
}

export function defaults(fields: FieldSpec[]): Draft {
  const out: Draft = {};
  for (const f of fields) out[f.name] = defaultFor(f);
  return out;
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

// Where a row of a list says which row of the form's start it is.
const ROW = "@row";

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

  const start = useMemo(() => ({ ...defaults(schema.fields), ...(initial ?? {}) }), [schema, initial]);
  const [draft, setDraft] = useState<Draft>(start);
  const [dirty, setDirty] = useState(false);
  const [issues, setIssues] = useState<Issue[]>([]);
  const [submitting, setSubmitting] = useState(false);

  // A new `initial` replaces a clean draft, never a dirty one.
  useEffect(() => {
    if (!dirty) setDraft(start);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [start]);

  // A reconnect means the pending submit may never be answered: let the user try again.
  useEffect(() => onStatus((s) => s !== "open" && setSubmitting(false)), []);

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

  useEffect(() => {
    const onIssues = (e: Event) => {
      const d = (e as CustomEvent<{ node: string; issues: Issue[] }>).detail;
      if (d.node !== node.id) return;
      setIssues(d.issues);
      setSubmitting(false);
      if (d.issues.length === 0) setDirty(false);
    };
    // The page did not take the submit: it is not answered, and what was
    // filled in can be sent again.
    const onUnheard = (e: Event) => {
      if ((e as CustomEvent<{ node: string }>).detail.node === node.id) setSubmitting(false);
    };
    window.addEventListener("mw:form-issues", onIssues);
    window.addEventListener("mw:unheard", onUnheard);
    return () => {
      window.removeEventListener("mw:form-issues", onIssues);
      window.removeEventListener("mw:unheard", onUnheard);
    };
  }, [node.id]);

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

  const update = useCallback((pointer: string, value: unknown) => {
    setDraft((d) => setAt(d, pointer, value) as Draft);
    setDirty(true);
    // What was said of the places under this one was said of what it held
    // before: the rows of a list that has lost one, the fields of a variant
    // that was swapped for another.
    setIssues((was) => (was.some((i) => i.pointer.startsWith(`${pointer}/`)) ? was.filter((i) => !i.pointer.startsWith(`${pointer}/`)) : was));
  }, []);

  const submit = () => {
    if (!props.on_submit || submitting || disabled || readOnly) return;
    setSubmitting(true);
    emit("submit", draft);
  };

  const layout = props.layout;
  const orientation = layout === "horizontal" ? "horizontal" : "vertical";
  // A count of columns is for a screen wide enough to hold them. Below
  // that the fields are under each other.
  const gridCols = typeof layout === "number" ? layout : 0;
  const ctx: Ctx = { node: node.id, draft, update, issueFor, disabled: disabled || readOnly, readOnly, orientation, dense: Boolean(props.dense), columns: gridCols > 0 };

  return (
    <form
      ref={formRef}
      id={props.form_id ? `mw-form-${String(props.form_id)}` : undefined}
      className={cn("flex flex-col gap-5", props.cls as string)}
      onSubmit={(e) => {
        e.preventDefault();
        submit();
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
  issueFor: (pointer: string) => Issue[];
  disabled: boolean;
  readOnly: boolean;
  orientation: "vertical" | "horizontal";
  dense: boolean;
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
            <Fields fields={f.fields ?? []} base={pointer} schemaBase={f.pointer} ctx={ctx.columns ? { ...ctx, columns: false } : ctx} />
          </Beside>
        </FieldGroup>
        {invalid ? <FieldError errors={errors} /> : null}
      </FieldSet>
    );
  }

  if (f.widget === "list") {
    const items = Array.isArray(value) ? (value as unknown[]) : [];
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
          {items.map((_, i) => {
            const itemPointer = `${pointer}/${i}`;
            return (
              <div key={i} className="flex items-start gap-2 rounded-lg border p-3">
                <div className={cn("min-w-0 grow", ctx.columns ? inColumns : ctx.orientation === "horizontal" ? cn(beside, "gap-y-3") : "flex flex-col gap-3")}>
                  <ItemField item={f.item!} pointer={itemPointer} schemaPointer={f.pointer} ctx={ctx} />
                </div>
                {!ctx.disabled ? (
                  <Button type="button" variant="ghost" size="icon-sm" aria-label={t("remove")} onClick={() => set(items.filter((__, j) => j !== i))}>
                    {Trash ? <Trash /> : "×"}
                  </Button>
                ) : null}
              </div>
            );
          })}
          {!ctx.disabled ? (
            <Button type="button" variant="outline" size="sm" className="self-start" onClick={() => set([...items, itemDefault(f.item)])}>
              {Plus ? <Plus /> : null}
              {f.item_label ? t("add_item", { item: f.item_label.toLowerCase(), Item: f.item_label }) : t("add")}
            </Button>
          ) : null}
        </div>
        {invalid ? <FieldError errors={errors} /> : null}
      </FieldSet>
    );
  }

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
            <FieldLabel htmlFor={id}>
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

// A list item or a union value: a fieldset's fields, or a variant chosen by its tag.
function ItemField({ item, pointer, schemaPointer, ctx }: { item: FieldSpec; pointer: string; schemaPointer: string; ctx: Ctx }) {
  if (item.widget === "union") {
    const current = getAt(ctx.draft, pointer) as Record<string, unknown> | null;
    const disc = item.discriminator ?? "type";
    const tag = current ? String(current[disc] ?? "") : "";
    const variant = item.variants?.find((v) => v.tag === tag) ?? item.variants?.[0];
    return (
      <>
        <Field>
          <FieldLabel>{t("type")}</FieldLabel>
          <Select
            value={tag || null}
            disabled={ctx.disabled}
            items={(item.variants ?? []).map((v) => ({ value: v.tag, label: v.label }))}
            onValueChange={(v) => {
              const next = item.variants?.find((x) => x.tag === v);
              if (next) ctx.update(pointer, { ...defaults(next.fields), ...carried(variant, next, current), [disc]: next.tag });
            }}
          >
            <SelectTrigger className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {(item.variants ?? []).map((v) => (
                <SelectItem key={v.tag} value={v.tag}>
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

// A file field: uploads go to the form's node, named by the field's pointer, and the
// draft keeps what the upload route answered; the server swaps that for its own record.
function FileControl({ f, id, value, set, ctx, pointer, multiple }: { f: FieldSpec; id: string; value: unknown; set: (v: unknown) => void; ctx: Ctx; pointer: string; multiple: boolean }) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const Up = icon("upload");
  const Remove = icon("x");
  const isRef = (v: unknown): v is FileRef => typeof v === "object" && v !== null && typeof (v as FileRef).id === "string";
  const files: FileRef[] = multiple ? (Array.isArray(value) ? (value as unknown[]).filter(isRef) : []) : isRef(value) ? [value] : [];
  const take = async (list: FileList | null) => {
    if (!list?.length) return;
    const most = multiple ? (f.max_files ?? 10) : 1;
    const limit = multiple ? Math.max(0, most - files.length) : 1;
    const all = Array.from(list);
    const past = all.slice(limit);
    setErrors(past.length ? [notTaken(past, most)] : []);
    const done: FileRef[] = [];
    const stayed = await uploadAll(
      ctx.node,
      all.slice(0, limit),
      {
        sending: (file) => setBusy(file.name),
        stored: (ref) => done.push(ref),
        refused: (file, reason) => setErrors((said) => [...said, `${file.name}: ${reason}`]),
      },
      pointer,
    );
    setBusy(null);
    if (inputRef.current) inputRef.current.value = "";
    if (stayed && done.length) set(multiple ? [...files, ...done] : done[0]);
  };
  const remove = (ref: FileRef) => set(multiple ? files.filter((x) => x.id !== ref.id) : null);
  const canAdd = !ctx.disabled && busy === null && (multiple ? files.length < (f.max_files ?? 10) : files.length === 0);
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
      <input id={id} ref={inputRef} type="file" className="hidden" accept={f.accept?.join(",") || undefined} multiple={multiple} onChange={(e) => void take(e.target.files)} />
    </div>
  );
}

function Control({ f, id, value, set, ctx, invalid, pointer }: { f: FieldSpec; id: string; value: unknown; set: (v: unknown) => void; ctx: Ctx; invalid: boolean; pointer: string }) {
  const common = { id, disabled: ctx.disabled, "aria-invalid": invalid || undefined };
  const str = value === null || value === undefined ? "" : String(value);
  switch (f.widget) {
    case "file":
    case "files":
      return <FileControl f={f} id={id} value={value} set={set} ctx={ctx} pointer={pointer} multiple={f.widget === "files"} />;
    case "textarea":
      return counted(f, id, str, <Textarea {...common} {...described(f, id)} value={str} rows={typeof f.rows === "number" ? f.rows : undefined} maxLength={f.max_length} placeholder={f.placeholder ?? undefined} readOnly={ctx.readOnly} onChange={(e) => set(e.target.value || (f.clearable ? null : ""))} />);
    case "password":
      return <PasswordInput {...common} value={str} placeholder={f.placeholder ?? undefined} onChange={(e) => set(e.target.value || null)} />;
    case "number":
      return (
        <Input
          {...common}
          type="number"
          value={str}
          min={f.min}
          max={f.max}
          step={f.step ?? (f.integer ? 1 : "any")}
          placeholder={f.placeholder ?? undefined}
          onChange={(e) => set(e.target.value === "" ? null : Number(e.target.value))}
        />
      );
    case "slider": {
      const min = f.min ?? 0;
      const num = typeof value === "number" ? value : min;
      return (
        <div className="flex items-center gap-3">
          <Slider id={id} value={num} min={min} max={f.max ?? 100} step={f.step ?? 1} disabled={ctx.disabled} onValueChange={(v) => set(Array.isArray(v) ? Number(v[0]) : Number(v))} />
          <span className="w-10 text-right text-sm tabular-nums text-muted-foreground">{num}</span>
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
        <RadioGroup value={value as string | null} disabled={ctx.disabled} onValueChange={(v) => set(v)}>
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
          onChange={(next) => set(next)}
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
        <div className="flex flex-col gap-2">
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
      return (
        <Input
          {...common}
          value={Array.isArray(value) ? (value as unknown[]).join(", ") : str}
          placeholder={f.placeholder ?? "a, b, c"}
          onChange={(e) =>
            set(
              e.target.value
                .split(",")
                .map((s) => s.trim())
                .filter(Boolean)
                .map((s) => (f.item?.widget === "number" ? Number(s) : s)),
            )
          }
        />
      );
    case "datetime":
      return <Input {...common} type="datetime-local" value={str.slice(0, 16)} onChange={(e) => set(e.target.value || null)} />;
    default:
      return counted(f, id, str, <Input {...common} {...described(f, id)} value={str} maxLength={f.max_length} placeholder={f.placeholder ?? undefined} readOnly={ctx.readOnly} onChange={(e) => set(e.target.value || (f.clearable ? null : ""))} />);
  }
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
