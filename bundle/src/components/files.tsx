// Files: an upload dropzone over the session's socket, cards, viewers, downloads.
// A session file has no URL: the tab fetches its bytes over the socket by id and
// keeps them as a blob URL.

import { t } from "../theme";
import { useCallback, useEffect, useRef, useState } from "react";
import type { Renderer } from "../render";
import { cn } from "cn";
import { icon } from "../icons";
import { drawnPage, emitHeard, fileType, fileUrl, getSessionId, onStatus, request, runsNothing, saveFile } from "../ws";
import { toast } from "@/components/ui/toast";
import { linkLook, namesAnd, safeUrl } from "../lib";
import { pressable, pressLook } from "../press";
import { Button } from "@/components/ui/button";
import { Progress, ProgressIndicator, ProgressTrack } from "@/components/ui/progress";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

export interface FileRef {
  id: string;
  name: string;
  size: number;
  mime: string;
}

// The blob URL of a session file, once its bytes have arrived; null until then
// or when the fetch failed. A fetch cut by a disconnect is asked again when the
// socket is back, so an image never stays blank for the rest of the session.
export function useFileUrl(id: string | null | undefined): string | null {
  const [url, setUrl] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let alive = true;
    if (!id) {
      setUrl(null);
      return;
    }
    fileUrl(id)
      .then((u) => alive && setUrl(u))
      .catch(() => {
        if (!alive) return;
        setUrl(null);
        const stop = onStatus((s) => {
          if (s === "open") {
            stop();
            if (alive) setAttempt((n) => n + 1);
          }
        });
      });
    return () => {
      alive = false;
    };
  }, [id, attempt]);
  return url;
}

function failedDownload() {
  toast.add({ title: t("download_failed"), type: "error" });
}

interface MenuItem {
  id: string;
  label: string;
  icon?: string | null;
  disabled?: boolean;
  destructive?: boolean;
}

export function formatSize(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function kindOf(mime: string): string {
  const major = mime.split("/")[0];
  if (major === "image" || major === "audio" || major === "video") return major;
  if (mime === "application/pdf") return "pdf";
  if (major === "text" || mime === "application/json") return "text";
  return "file";
}

const kindIcon: Record<string, string> = {
  image: "image",
  pdf: "file-text",
  text: "file-text",
  audio: "volume-2",
  video: "play",
  file: "file",
};

// One request per file, its bytes as frames behind the message; the session
// stores them under the node's spec and answers with the record. It is told
// which page the file was chosen on, and refuses one for a page that was
// left: the page it is on by then can have a component by the same id.
export async function upload(node: string, file: File, onProgress?: (p: number) => void, field?: string, page = drawnPage()): Promise<FileRef> {
  if (folders.has(file)) throw new Error(t("file_folder"));
  if (!file.size)
    // One that was deleted since it was chosen has no size either.
    await file.arrayBuffer().catch(() => {
      throw new Error(t("file_unreadable"));
    });
  const payload: Record<string, unknown> = { name: file.name, mime: file.type || null, page };
  if (field) payload.field = field;
  return (await request(node, "upload", payload, { body: file, onProgress })) as FileRef;
}

// Files sent one after another, each told of as it is stored or refused.
// Once their page is left the rest is not sent, and nobody is told: there is
// no one there to hear it. Answers whether that did not happen.
export async function uploadAll(
  node: string,
  files: File[],
  told: { stored: (ref: FileRef) => void; refused: (file: File, reason: string) => void; sending?: (file: File, i: number, progress: number) => void },
  field?: string,
): Promise<boolean> {
  const page = drawnPage();
  for (const [i, file] of files.entries()) {
    told.sending?.(file, i, 0);
    try {
      told.stored(await upload(node, file, (p) => told.sending?.(file, i, p), field, page));
    } catch (e) {
      if ((e as Error).cause === "left") return false;
      told.refused(file, (e as Error).message);
    }
  }
  return true;
}

// The files let go of over a place that takes them. A folder comes among them
// as a file that cannot be read, and is remembered as what it is.
const folders = new WeakSet<File>();
export function droppedFiles(from: DataTransfer): File[] {
  const files = Array.from(from.files);
  const items = Array.from(from.items).filter((item) => item.kind === "file");
  if (items.length === files.length)
    items.forEach((item, i) => {
      if (item.webkitGetAsEntry?.()?.isDirectory) folders.add(files[i]);
    });
  return files;
}

// Why a file is not taken by a place that takes `most`, said of every file
// past that many, and the one line that names them.
export function tooMany(most: number): string {
  return t(most === 1 ? "file_too_many_one" : "file_too_many", { n: most });
}

export function notTaken(past: File[], most: number): string {
  return `${namesAnd(past.map((f) => f.name))}: ${tooMany(most)}`;
}

export const FileUpload: Renderer = ({ node, props, emit }) => {
  const inputRef = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState<{ name: string; progress: number }[]>([]);
  const [errors, setErrors] = useState<string[]>([]);
  // Whether the zone is on the page.
  const here = useRef(true);
  useEffect(() => {
    here.current = true;
    return () => {
      here.current = false;
    };
  }, []);
  const accept = Array.isArray(props.accept) ? (props.accept as string[]) : null;
  const multiple = Boolean(props.multiple);
  const maxFiles = typeof props.max_files === "number" ? props.max_files : 10;
  const disabled = Boolean(props.disabled) || busy.length > 0;
  const Up = icon("upload");

  const take = useCallback(
    async (all: File[]) => {
      if (!all.length) return;
      const most = multiple ? maxFiles : 1;
      const files = all.slice(0, most);
      const past = all.slice(most);
      setErrors(past.length ? [notTaken(past, most)] : []);
      if (past.length && props.on_reject) {
        // One at a time, the next when the page has heard the one before:
        // a great many files are not a great many events at once. A zone
        // that has left the page, or a page that is another session's by
        // then, is told of no more of them.
        const reason = tooMany(most);
        const session = getSessionId();
        void (async () => {
          for (const file of past) {
            if (!here.current || getSessionId() !== session) return;
            await emitHeard(node.id, "reject", { name: file.name, reason });
          }
        })();
      }
      setBusy(files.map((f) => ({ name: f.name, progress: 0 })));
      const done: FileRef[] = [];
      const stayed = await uploadAll(node.id, files, {
        sending: (_, i, p) => setBusy((b) => b.map((x, j) => (j === i ? { ...x, progress: p } : x))),
        stored: (ref) => done.push(ref),
        refused: (file, reason) => {
          setErrors((said) => [...said, `${file.name}: ${reason}`]);
          if (props.on_reject) emit("reject", { name: file.name, reason });
        },
      });
      setBusy([]);
      if (stayed && done.length && props.on_upload) emit("upload", done);
      if (inputRef.current) inputRef.current.value = "";
    },
    [multiple, maxFiles, node.id, props.on_upload, props.on_reject, emit],
  );

  const zone = props.dropzone !== false;
  return (
    <div className={cn("relative flex flex-col gap-2", props.cls as string)}>
      <input
        ref={inputRef}
        type="file"
        className="hidden"
        accept={accept ? accept.join(",") : undefined}
        multiple={multiple}
        disabled={disabled}
        onChange={(e) => void take(Array.from(e.target.files ?? []))}
      />
      {zone ? (
        <button
          type="button"
          disabled={disabled}
          onClick={() => inputRef.current?.click()}
          onDragOver={(e) => {
            e.preventDefault();
            if (!disabled) setOver(true);
          }}
          onDragLeave={() => setOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setOver(false);
            if (!disabled) void take(droppedFiles(e.dataTransfer));
          }}
          className={cn(
            "flex w-full flex-col items-center justify-center gap-1 rounded-xl border border-dashed px-4 py-6 text-sm transition-colors",
            over ? "border-primary bg-primary/5" : "border-border bg-muted/30 hover:bg-muted/60",
            disabled && "opacity-60",
          )}
        >
          {Up ? <Up className="size-5 text-muted-foreground" /> : null}
          <span className="font-medium">{String(props.label ?? t(multiple ? "drop_files" : "drop_file"))}</span>
          {props.description || accept ? (
            <span className="text-xs text-muted-foreground">{String(props.description ?? accept?.join(", "))}</span>
          ) : null}
        </button>
      ) : (
        <Button type="button" variant="outline" disabled={disabled} onClick={() => inputRef.current?.click()}>
          {Up ? <Up /> : null}
          {String(props.label ?? t("choose_file"))}
        </Button>
      )}
      {busy.map((b, i) => (
        <div key={i} className="flex items-center gap-2 text-xs text-muted-foreground">
          <span className="w-40 truncate">{b.name}</span>
          <Progress value={Math.round(b.progress * 100)} className="grow">
            <ProgressTrack>
              <ProgressIndicator />
            </ProgressTrack>
          </Progress>
        </div>
      ))}
      {errors.length ? (
        <div className="flex flex-col gap-0.5 text-xs text-destructive">
          {errors.map((line, i) => (
            <div key={i}>{line}</div>
          ))}
        </div>
      ) : null}
    </div>
  );
};

export const FileCard: Renderer = ({ props, emit }) => {
  const file = (props.file ?? null) as FileRef | null;
  const name = String(props.name ?? file?.name ?? "");
  const size = typeof props.size === "number" ? props.size : file?.size;
  const kind = String(props.kind ?? (file ? kindOf(file.mime) : "file"));
  const url = typeof props.url === "string" ? safeUrl(props.url) : null;
  const status = String(props.status ?? "ready");
  // A session file opens in a new tab from its bytes; an outside URL as a link.
  // The tab is opened while the click still counts as the user's, then pointed
  // at the bytes once they are here; a blocked popup falls back to saving.
  // The new tab is cut off from this one by hand: asked for with "noopener"
  // the browser hands nothing back, and there would be no tab to point.
  // Bytes shown in a tab are a page of this app, so only what a browser
  // shows without running anything is opened, and the rest is saved. The
  // type that came with the bytes has the last word.
  const open = (e: React.MouseEvent) => {
    if (!file) return;
    e.preventDefault();
    if (!runsNothing(file.mime)) {
      saveFile(file.id, file.name).catch(failedDownload);
      return;
    }
    const win = window.open("", "_blank");
    if (win) win.opener = null;
    fileUrl(file.id)
      .then((u) => {
        if (win && runsNothing(fileType(file.id))) {
          win.location.href = u;
          return;
        }
        win?.close();
        return saveFile(file.id, file.name);
      })
      .catch(() => {
        win?.close();
        failedDownload();
      });
  };
  const actions = Array.isArray(props.actions) ? (props.actions as MenuItem[]) : [];
  const Icon = icon(kindIcon[kind] ?? "file");
  const More = icon("more-horizontal");
  const Spin = icon("loader-2");
  return (
    <div
      className={cn(
        "flex items-center gap-3 rounded-lg border bg-card px-3 py-2 text-sm",
        props.on_click ? pressLook : undefined,
        props.on_click ? "hover:bg-accent/50" : undefined,
        status === "error" && "border-destructive/50",
        props.cls as string,
      )}
      {...(props.on_click ? pressable(() => emit("click")) : undefined)}
    >
      <span className="flex size-8 shrink-0 items-center justify-center rounded-md bg-muted text-muted-foreground">
        {status === "loading" && Spin ? <Spin className="size-4 animate-spin" /> : Icon ? <Icon className="size-4" /> : null}
      </span>
      <div className="min-w-0 grow">
        <div className="truncate font-medium">{name}</div>
        <div className="truncate text-xs text-muted-foreground">
          {[size !== undefined ? formatSize(size) : null, props.meta ? String(props.meta) : null].filter(Boolean).join(" · ")}
        </div>
      </div>
      {url || file ? (
        <a href={url ?? "#"} target="_blank" rel="noreferrer" className={cn("text-xs text-primary", linkLook)} onClick={file ? open : undefined}>
          {t("open")}
        </a>
      ) : null}
      {actions.length ? (
        <DropdownMenu>
          <DropdownMenuTrigger render={<Button variant="ghost" size="icon-xs" aria-label={t("actions")} />}>
            {More ? <More /> : "…"}
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {actions.map((a) => {
              const AIcon = icon(a.icon);
              return (
                <DropdownMenuItem key={a.id} disabled={Boolean(a.disabled)} variant={a.destructive ? "destructive" : "default"} onClick={() => emit("action", a.id)}>
                  {AIcon ? <AIcon /> : null}
                  {a.label}
                </DropdownMenuItem>
              );
            })}
          </DropdownMenuContent>
        </DropdownMenu>
      ) : null}
    </div>
  );
};

const imageSize: Record<string, string> = { sm: "max-h-32", md: "max-h-64", lg: "max-h-[32rem]", full: "w-full" };

export const Image: Renderer = ({ props, emit }) => {
  const ref = typeof props.src === "object" && props.src ? (props.src as FileRef) : null;
  const blob = useFileUrl(ref?.id);
  const src = ref ? (blob ?? undefined) : safeUrl(typeof props.src === "string" ? props.src : undefined, { image: true });
  return (
    <img
      src={src}
      alt={String(props.alt ?? "")}
      className={cn("rounded-lg", imageSize[String(props.size ?? "md")], props.fit === "cover" ? "object-cover" : "object-contain", props.on_click ? [pressLook, "cursor-zoom-in"] : undefined, props.cls as string)}
      {...(props.on_click ? pressable(() => emit("click")) : undefined)}
    />
  );
};

export const Pdf: Renderer = ({ props }) => {
  const ref = typeof props.src === "object" && props.src ? (props.src as FileRef) : null;
  const blob = useFileUrl(ref?.id);
  // A frame is a page of this app as well, so a file that is no PDF stays out of it.
  const pdf = ref && blob && fileType(ref.id) === "application/pdf" ? blob : null;
  const base = ref ? pdf : safeUrl(typeof props.src === "string" ? props.src : undefined);
  const src = base ? (typeof props.page === "number" ? `${base}#page=${props.page}` : base) : undefined;
  return (
    <iframe
      src={src}
      title="PDF"
      className={cn("w-full rounded-lg border", props.cls as string)}
      style={{ height: String(props.height ?? "70vh") }}
    />
  );
};

const downloadSize: Record<string, "sm" | "default" | "lg"> = { sm: "sm", md: "default", lg: "lg" };

export const Download: Renderer = ({ props, emit }) => {
  const Icon = icon(props.icon);
  const variant = String(props.variant ?? "outline") as "default" | "secondary" | "outline" | "ghost" | "link";
  // A session file names itself: the tab fetches it without a round trip through
  // the handler. Anything else is made on click and arrives as a download command.
  const fileId = typeof props.file_id === "string" ? props.file_id : null;
  const click = () => {
    if (!fileId) {
      emit("download");
      return;
    }
    saveFile(fileId, String(props.filename ?? "")).catch(failedDownload);
  };
  return (
    <Button
      type="button"
      variant={variant === ("primary" as string) ? "default" : variant}
      size={downloadSize[String(props.size ?? "md")]}
      disabled={Boolean(props.disabled)}
      onClick={click}
    >
      {Icon ? <Icon /> : null}
      {String(props.label ?? t("download"))}
    </Button>
  );
};
