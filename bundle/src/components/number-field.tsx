// A field for a number, which is typed the way the theme's locale writes one.
// The browser's own number field goes by the language of the browser instead,
// and leaves out what that language does not know: a comma typed in an
// English browser is gone, and 12,5 is 125.

import { useRef, useState, type ComponentProps } from "react";
import { Input } from "@/components/ui/input";
import { digitsTyped, numberOf, stepped, tidied, written } from "../cell-edit";
import { locale } from "../theme";

// The number pad of an iPhone has no minus, so a field that takes a number
// below zero has the whole keyboard there.
const PHONE = typeof navigator !== "undefined" && /iP(hone|ad|od)/.test(navigator.userAgent);

type Shared = Omit<ComponentProps<"input">, "value" | "onChange" | "type" | "min" | "max" | "step" | "inputMode">;
interface Limits {
  min?: number;
  max?: number;
  step?: number;
}

// The text of it, for a field that says when it is read. Whatever is typed
// stays as it is typed: a letter that was left out would make 15 of 1x5.
export function NumberText({ text, onText, min, max, step, onKeyDown, ...props }: Shared & Limits & { text: string; onText: (text: string) => void }) {
  const now = numberOf(text, locale());
  const number = typeof now === "number" ? now : undefined;
  return (
    <Input
      {...props}
      type="text"
      role="spinbutton"
      aria-valuenow={number}
      aria-valuetext={text || undefined}
      aria-valuemin={min}
      aria-valuemax={max}
      inputMode={PHONE && !(min !== undefined && min >= 0) ? undefined : "decimal"}
      autoComplete="off"
      value={text}
      onChange={(e) => onText(e.target.value)}
      onKeyDown={(e) => {
        const way = e.key === "ArrowUp" ? 1 : e.key === "ArrowDown" ? -1 : 0;
        if (way && !e.altKey && !e.ctrlKey && !e.metaKey && !props.readOnly) {
          e.preventDefault();
          if (now !== undefined && typeof now !== "string") onText(written(stepped(now, way, { min, max, step }), locale()));
        }
        onKeyDown?.(e);
      }}
    />
  );
}

// What is no part of a number that is still being typed.
const STRANGE = /[^\d\s.,'’+\-−–e%\p{Sc}]/iu;

// The number of it: a number, nothing, or the text as it is when it is no
// number or one with more digits than a browser can hold. An `exact` one is
// its digits as text.
export function NumberField({ value, exact, onNumber, onBlur, ...props }: Shared & Limits & { value: unknown; exact?: boolean; onNumber: (value: number | string | null) => void }) {
  // "12,0" is 12 on the way to 12,05, and "-" is nothing yet on the way to
  // -5. So the text stays for as long as it says the number there is, or the
  // value is what was made of that text.
  const [text, setText] = useState(() => written(value, locale()));
  const made = useRef({ text, value });
  if (made.current.text !== text) made.current = { text, value };
  const read = (s: string) => {
    const n = (exact ? digitsTyped : numberOf)(s, locale());
    return n === undefined ? s : n;
  };
  const stays = made.current.value === value || read(text) === (value === undefined || value === "" ? null : value);
  const shown = stays ? text : written(value, locale());
  return (
    <NumberText
      {...props}
      aria-invalid={props["aria-invalid"] || (STRANGE.test(shown) && numberOf(shown, locale()) === undefined) || undefined}
      text={shown}
      onText={(next) => {
        setText(next);
        onNumber(read(next));
      }}
      onBlur={(e) => {
        setText(tidied(shown, locale()));
        onBlur?.(e);
      }}
    />
  );
}
