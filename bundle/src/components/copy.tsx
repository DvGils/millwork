// A copy button for code: the text comes from a function so a block rendered
// from Markdown can read its own DOM, and the icon confirms for a moment.

import { useEffect, useRef, useState } from "react";
import { cn } from "cn";
import { copyText } from "../clipboard";
import { icon } from "../icons";
import { t } from "../theme";
import { Button } from "@/components/ui/button";

export function CopyButton({ text, className }: { text: () => string; className?: string }) {
  const [done, setDone] = useState(false);
  const timer = useRef<number | null>(null);
  useEffect(() => () => { if (timer.current) window.clearTimeout(timer.current); }, []);
  const Icon = icon(done ? "check" : "copy");
  const label = t("copy");
  return (
    <Button
      type="button"
      size="icon-xs"
      variant="ghost"
      aria-label={label}
      title={label}
      className={cn("text-muted-foreground hover:text-foreground", done && "text-success", className)}
      onClick={() => {
        void copyText(text()).then(() => {
          setDone(true);
          if (timer.current) window.clearTimeout(timer.current);
          timer.current = window.setTimeout(() => setDone(false), 1500);
        });
      }}
    >
      {Icon ? <Icon /> : null}
    </Button>
  );
}

// A <pre> with the copy button in its corner. The button sits outside the
// scrolling box so a long line never pushes it away.
export function CodeBlock({ children, className, copyable = true, style }: { children: React.ReactNode; className?: string; copyable?: boolean; style?: React.CSSProperties }) {
  const ref = useRef<HTMLPreElement>(null);
  return (
    <div className="relative min-w-0 max-w-full">
      <pre ref={ref} className={cn("overflow-auto rounded-lg bg-muted p-3 font-mono text-xs", copyable && "pr-10", className)} style={style}>
        {children}
      </pre>
      {/* The corner the button stands in has the block's own color, with a
          soft edge, so a long line goes under it and not through it. */}
      {copyable ? (
        <div className="absolute top-0 right-0 rounded-tr-lg bg-muted pt-1.5 pr-1.5 pb-1 pl-1 shadow-[-6px_0_6px_var(--muted)]">
          <CopyButton text={() => ref.current?.textContent ?? ""} />
        </div>
      ) : null}
    </div>
  );
}
