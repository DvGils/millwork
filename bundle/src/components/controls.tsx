// Catalogue components backed by shadcn: a thin wrapper each, props in, events out.

import { InfoTip, Tipped } from "./info-tip";
import { useId, useRef } from "react";
import type { Renderer } from "../render";
import { Slot } from "../render";
import { cn } from "cn";
import { has, placed } from "../lib";
import { icon } from "../icons";
import { t } from "../theme";
import { useInField } from "./in-field";
import { useSaving } from "../saving";
import { emitAsked } from "../ws";
import { Count, limitOf, PasswordInput, useDebounced, useOwnedText } from "./inputs";
import { Button as UiButton, buttonVariants } from "@/components/ui/button";
import { anchorProps } from "./anchor";
import { Input as UiInput } from "@/components/ui/input";
import {
  Card as UiCard,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Badge as UiBadge } from "@/components/ui/badge";
import { Separator as UiSeparator } from "@/components/ui/separator";
import { Spinner } from "@/components/ui/spinner";
import { pressable, pressLook } from "../press";

const buttonVariant: Record<string, "default" | "secondary" | "outline" | "ghost" | "link" | "destructive"> = {
  primary: "default",
  secondary: "secondary",
  outline: "outline",
  ghost: "ghost",
  link: "link",
  destructive: "destructive",
};

const buttonSize: Record<string, "sm" | "default" | "lg"> = { sm: "sm", md: "default", lg: "lg" };

// As wide as what it says and no wider than where it sits, and as high as
// what it says needs. A column does not stretch it, nor does a grid or a
// row whose other cells are taller. A label too long for the place it has
// wraps: the height is the least a button of its size has.
const buttonFit: Record<string, string> = {
  sm: "h-fit min-h-7 py-0.5",
  md: "h-fit min-h-8 py-1",
  lg: "h-fit min-h-9 py-1",
};
const fits = (size: unknown, cls: unknown) => cn("w-fit max-w-full whitespace-normal", buttonFit[String(size ?? "md")] ?? buttonFit.md, cls as string);

export const Button: Renderer = ({ props, emit }) => {
  const Icon = icon(props.icon);
  const saving = useSaving(props.form ? String(props.form) : null);
  const label = String(props.label ?? "");
  // `confirm` is the server's business: the session asks before running the handler.
  const click = () => {
    if (props.on_click) emit("click");
  };
  const inner = (
    <>
      {props.loading ? <Spinner /> : Icon && props.icon_position !== "end" ? <Icon /> : null}
      {label}
      {!props.loading && Icon && props.icon_position === "end" ? <Icon /> : null}
    </>
  );
  // With an href the button is a link that looks like one: the browser can
  // open it in a new tab, copy it and show where it goes. A disabled one goes
  // nowhere, so it stays a button.
  if (props.href && !props.disabled && !props.loading) {
    return (
      <a
        {...anchorProps(props.href, props.target)}
        data-slot="button"
        title={props.tooltip ? String(props.tooltip) : undefined}
        // Merged like the button's own classes: a variant overrides the base.
        className={cn(
          buttonVariants({
            variant: buttonVariant[String(props.variant ?? "primary")],
            size: buttonSize[String(props.size ?? "md")],
            className: fits(props.size, props.cls),
          }),
        )}
      >
        {inner}
      </a>
    );
  }
  return (
    <UiButton
      variant={buttonVariant[String(props.variant ?? "primary")]}
      size={buttonSize[String(props.size ?? "md")]}
      disabled={Boolean(props.disabled) || Boolean(props.loading) || saving}
      title={props.tooltip ? String(props.tooltip) : undefined}
      onClick={props.on_click ? click : undefined}
      className={fits(props.size, props.cls)}
      type={props.form ? "submit" : "button"}
      form={props.form ? `mw-form-${String(props.form)}` : undefined}
    >
      {inner}
    </UiButton>
  );
};

// Input: on the wire `value` means server-owned (shown as is); `default` keeps a draft here.
export const Input: Renderer = ({ node, props }) => {
  const controlled = has(props, "value");
  const { current, own, type, say, onFocus, onBlur } = useOwnedText(node.id, controlled, String(props.value ?? ""), String(props.default ?? ""), Boolean(props.on_change));
  const later = useDebounced(typeof props.debounce_ms === "number" ? props.debounce_ms : 250);
  const Prefix = icon(props.prefix_icon);
  const Clear = icon("x");
  const secret = props.kind === "password";
  const Field = secret ? PasswordInput : UiInput;
  // A password is wrapped as well: its eye sits at the field's end, and the
  // app's classes go on the box around both.
  const wrapped = Boolean(Prefix || props.suffix || props.clearable || secret);
  const max = limitOf(props.max_length);
  const countId = useId();
  const counted = Boolean(props.counter);
  const said = useInField({ about: counted ? countId : undefined });
  // The app's classes go on the field, or on the box around the field and
  // what decorates it. A count under it puts one more box around that,
  // which takes over the classes that place the field among its
  // neighbours, so a class does with a count what it does without one.
  const cls = props.cls as string;
  const { box, rest } = placed(counted ? cls : "");
  const mine = counted ? rest : cls;
  const clearable = Boolean(props.clearable) && current !== "" && !props.disabled && !props.read_only;
  const fieldRef = useRef<HTMLInputElement>(null);
  const change = (next: string) => {
    type(next);
    if (props.on_change) say(next);
  };
  const clear = () => {
    change("");
    // The button goes away with the text, and the focus would go with it.
    fieldRef.current?.focus();
  };
  const field = (
    <Field
      ref={fieldRef}
      type={secret ? undefined : String(props.kind ?? "text")}
      value={current}
      placeholder={props.placeholder ? String(props.placeholder) : undefined}
      maxLength={max}
      spellCheck={typeof props.spellcheck === "boolean" ? props.spellcheck : undefined}
      disabled={Boolean(props.disabled)}
      readOnly={Boolean(props.read_only)}
      // The keyboard is in it whenever it is put on the page: at the first
      // drawing, after a reload, in a dialog as it opens.
      autoFocus={Boolean(props.autofocus)}
      {...said}
      onFocus={onFocus}
      onBlur={onBlur}
      onChange={(e) => {
        const next = e.target.value;
        type(next, Boolean(props.on_change));
        if (props.on_change) later(() => say(next));
      }}
      onKeyDown={(e) => {
        // An Enter that takes a word from an input method is not the
        // person's Enter: the text is not what they mean yet.
        if (e.nativeEvent.isComposing || e.keyCode === 229) return;
        if (e.key === "Enter" && props.on_submit && !props.read_only) {
          later.flush();
          // Answered, so that one that was heard is known from one that was not.
          void emitAsked(node.id, "submit", current, secret ? null : current);
          own.sent(true);
          // Emptied here and now, for the next entry: a handler that cleared
          // the value would do it a round trip later, on top of what was
          // typed meanwhile.
          if (props.clear_on_submit) clear();
        }
      }}
      // A search field gets a clear button from the browser. With the one
      // here it would be the second, so the browser's steps aside.
      className={cn(
        Prefix && "pl-8",
        props.clearable ? (secret ? "pr-14" : "pr-8") : undefined,
        props.clearable ? "[&::-webkit-search-cancel-button]:appearance-none" : undefined,
        !wrapped && mine,
      )}
    />
  );
  const count = counted ? <Count id={countId} length={current.length} max={max} /> : null;
  if (!wrapped) {
    if (!counted) return field;
    // As wide as the field alone would be, and as ready to give way.
    return (
      <div className={cn("flex w-full min-w-0 flex-col", box)}>
        {field}
        {count}
      </div>
    );
  }
  // The clear button sits left of the suffix and of a password's eye.
  const clearAt = props.suffix ? (secret ? "right-20" : "right-14") : secret ? "right-8" : "right-2";
  // The icon and the clear button stay centred on the input itself, in a row
  // of their own.
  const row = (
    <div className={cn("relative flex items-center gap-2", mine)} data-press="">
      {Prefix ? <Prefix className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" /> : null}
      {field}
      {clearable && Clear ? (
        <button
          type="button"
          aria-label={t("clear")}
          onClick={clear}
          className={cn("absolute top-1/2 -translate-y-1/2 rounded-sm text-muted-foreground hover:text-foreground", clearAt)}
        >
          <Clear className="size-4" />
        </button>
      ) : null}
      {props.suffix ? <span className="text-sm text-muted-foreground">{String(props.suffix)}</span> : null}
    </div>
  );
  if (!counted) return row;
  return (
    <div className={cn("flex flex-col", box)}>
      {row}
      {count}
    </div>
  );
};

// A card is edged by a ring and has no border, so a tone colors the ring.
const cardTone: Record<string, string> = {
  muted: "bg-muted/40",
  primary: "ring-primary/40",
  accent: "bg-accent",
  success: "ring-success/40",
  warning: "ring-warning/40",
  destructive: "ring-destructive/40",
};

// A card without padding has none of its own either, so what it holds
// reaches its edges. Above a title the padding stays, which is the title's.
const flush = (titled: boolean) => (titled ? "pb-0" : "py-0");

export const Card: Renderer = ({ props, children, emit }) => (
  <UiCard
    className={cn(
      props.tone ? cardTone[String(props.tone)] : undefined,
      props.on_click ? pressLook : undefined,
      props.padding === false ? flush(Boolean(props.title || props.description)) : undefined,
      props.cls as string,
    )}
    {...(props.on_click ? pressable(() => emit("click")) : undefined)}
  >
    {props.title || props.description ? (
      <CardHeader>
        {props.title ? (
          <CardTitle className={props.tooltip ? "flex items-center gap-1.5" : undefined}>
            <Tipped text={props.tooltip ? String(props.tooltip) : null}>{String(props.title)}</Tipped>
            {props.tooltip ? <InfoTip text={String(props.tooltip)} /> : null}
          </CardTitle>
        ) : null}
        {props.description ? <CardDescription>{String(props.description)}</CardDescription> : null}
      </CardHeader>
    ) : null}
    {/* The content takes the height a taller neighbor gives the card, so the
        footer sits at the bottom of every card in a row. */}
    <CardContent className={cn("flex grow flex-col gap-4", props.padding === false && "p-0")}>{children}</CardContent>
    {props.footer ? (
      // A row, a stack or a grid in the footer is as wide as the footer, so
      // its own justify has room to work in. Anything else keeps its size.
      <CardFooter className="[&>[data-node]>[data-box]]:min-w-0 [&>[data-node]>[data-box]]:grow">
        <Slot value={props.footer} />
      </CardFooter>
    ) : null}
  </UiCard>
);

const badgeVariant: Record<string, "default" | "secondary" | "outline" | "destructive"> = {
  default: "default",
  muted: "secondary",
  primary: "default",
  accent: "secondary",
  success: "outline",
  warning: "outline",
  destructive: "destructive",
};

const badgeTone: Record<string, string> = {
  success: "border-success text-success",
  warning: "border-warning text-warning",
};

export const Badge: Renderer = ({ props }) => {
  const Icon = icon(props.icon);
  return (
    <UiBadge variant={badgeVariant[String(props.tone ?? "default")]} className={cn(badgeTone[String(props.tone)], props.cls as string)}>
      {Icon ? <Icon /> : null}
      {String(props.label ?? "")}
    </UiBadge>
  );
};

export const Separator: Renderer = ({ props }) => {
  if (props.label) {
    return (
      <div className={cn("flex items-center gap-3 text-xs text-muted-foreground", props.cls as string)}>
        <UiSeparator className="flex-1" />
        {String(props.label)}
        <UiSeparator className="flex-1" />
      </div>
    );
  }
  return <UiSeparator orientation={props.orientation === "vertical" ? "vertical" : "horizontal"} className={props.cls as string} />;
};
