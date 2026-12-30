// The session socket: hello, resume, events, and the server's messages.
//
// Messages sent while the socket is not open are queued and flushed right
// after the next hello, so a click during a reconnect is delayed, not lost.

import { useEffect, useState } from "react";
import { applyTheme, t, theme, type ThemeBoot } from "./theme";
import { store, type Node, type PatchOp } from "./store";
import { copyText } from "./clipboard";
import { base, isSigningOut, leaveField, samePath, safeUrl, signOut, toApp, toBrowser } from "./lib";
import { toast } from "@/components/ui/toast";
import { invalidate, syncVersions } from "./custom";
import { ensureTailwindRuntime, needsRuntime, runtimeLoaded } from "./tailwind-runtime";
import { markdownLoaded, needsMarkdown, preloadMarkdown } from "./components/markdown";
import { keepScrollInHistory, restoreScroll, scrollFromHistory, watchScroll } from "./scroll";
import { dropFocus, focusOnceDrawn } from "./pointing";
import { marks, parseMarks } from "./marks";
import { feed, forgetReplies } from "./replies";
import type { Chunk } from "./stream";

interface Boot {
  path: string;
  protocol: number;
  // The bundle this page loaded, as the server named it.
  bundle?: string;
  ws: string;
  keep_alive?: boolean;
  // Who it was drawn for, when they are signed in.
  user?: { id: string } | null;
}

type ServerMessage =
  | { type: "mount"; root: string; nodes: Record<string, Node>; title: string | null; path?: string | null; visit?: number; since?: number; marks?: unknown }
  | { type: "patch"; ops: PatchOp[] }
  | { type: "stream"; node: string; chunk: Record<string, unknown> }
  | { type: "command"; name: string; args: Record<string, unknown> }
  | { type: "session"; id: string; resume: string; protocol: number; components?: Record<string, string>; heard?: number | null }
  | { type: "ask"; request: string; node: string; timeout: number | null }
  | { type: "error"; message: string; fatal: boolean }
  | { type: "head"; request: string; payload: unknown }
  | { type: "reply"; request: string; payload: unknown; error: string | null };

type Envelope<T> = { seq: number; msg: T };

export type Status = "connecting" | "open" | "reconnecting" | "closed";

const listeners = new Set<(s: Status) => void>();

let socket: WebSocket | null = null;
let status: Status = "connecting";
// Why the session is over, once it is: shown with the reload offer.
let endReason: string | null = null;
let sessionId: string | null = null;
let resumeToken: string | null = null;
let lastSeq = 0;
let outSeq = 0;
let retry = 0;
let closedForGood = false;
// The bundle the page was last loaded again for, until a session opens.
const RELOADED_FOR = "mw:reloaded-for";
const queue: Record<string, unknown>[] = [];

// Outside a browser (the unit tests import this module) there is no boot object.
const boot: Boot =
  typeof window !== "undefined" && (window as unknown as { __mw?: Boot }).__mw
    ? (window as unknown as { __mw: Boot }).__mw
    : { path: "/", protocol: 1, ws: "/_mw/ws" };

// Keep-alive: a host that scales to zero on idle HTTP does not count the
// websocket, so the tab touches the health route every 30 s while the session
// has work running (the server says so) or, with App(keep_alive=True), always.
let busy = false;
const KEEP_ALIVE_MS = 30_000;
if (typeof window !== "undefined") {
  setInterval(() => {
    if (!(boot.keep_alive || busy)) return;
    if (!socket || socket.readyState !== WebSocket.OPEN) return;
    const health = boot.ws.replace(/\/ws$/, "/health");
    void fetch(health, { cache: "no-store", credentials: "same-origin" }).catch(() => undefined);
  }, KEEP_ALIVE_MS);
}

function setStatus(s: Status) {
  status = s;
  // What one component makes of it is not to keep the session from going on.
  for (const l of Array.from(listeners)) {
    try {
      l(s);
    } catch (e) {
      console.error("millwork: a component failed on the connection", e);
    }
  }
}

export function closedReason(): string | null {
  return endReason;
}

// The connection status as React state; overlays close themselves once the
// session has ended, since nothing behind them can answer any more.
export function useStatus(): Status {
  const [s, setS] = useState<Status>(status);
  useEffect(() => onStatus(setS), []);
  return s;
}

export function onStatus(l: (s: Status) => void): () => void {
  listeners.add(l);
  l(status);
  return () => {
    listeners.delete(l);
  };
}

export function getSessionId(): string | null {
  return sessionId;
}

export function getResumeToken(): string | null {
  return resumeToken;
}

function sendNow(msg: Record<string, unknown>, keep = false) {
  outSeq += 1;
  const text = JSON.stringify({ seq: outSeq, msg });
  if (keep) keepSent(outSeq, text, msg);
  socket!.send(text);
}

// What was sent last, for as long as it can have been sent for nothing. A
// connection is often gone well before the browser says so, a phone's most of
// all, and what was sent in between reaches nobody. When the tab is back the
// session says the number of the last message it heard, and what came after
// that is sent again.
const KEPT = 50;
const KEPT_CHARS = 1_000_000;
const sent: { seq: number; text: string; msg: Record<string, unknown> }[] = [];
let sentChars = 0;
// When the connection went.
let cutAt = 0;
// What the tab calls itself, for the session to tell its numbers from those
// of the page that was loaded before it.
let lineName = "";

function keepSent(seq: number, text: string, msg: Record<string, unknown>) {
  sent.push({ seq, text, msg });
  sentChars += text.length;
  // What someone typed is never left out, whatever a component says after it.
  while (sent.length > KEPT || sentChars > KEPT_CHARS) {
    const at = sent.findIndex((s) => !typedIn(s.msg));
    if (at < 0) break;
    dropSent(at);
  }
}

const typedIn = (msg: Record<string, unknown>) => (waiting.get(String(msg.tag)) ?? { text: "" }).text !== "";

function dropSent(at = 0) {
  if (at >= 0) sentChars -= sent.splice(at, 1)[0].text.length;
}

function sendAgain(heard: number) {
  while (sent.length && sent[0].seq <= heard) dropSent();
  sent.forEach(({ text, msg }, i) => {
    if (overtaken(msg, sent[i + 1]?.msg)) passOver(msg);
    else socket?.send(text);
  });
}

// Whether the message behind another one says all that is still to be said:
// what a field holds now, right behind what it held before. A text that is
// typed without a connection is one message then, and not one for each pause.
// For the fields that say a value over and over. What an event of the app's
// own component by that name means is not known here.
const OVER_AND_OVER = new Set(["Input", "Textarea", "Slider", "ColorPicker"]);
function overtaken(msg: Record<string, unknown>, next: Record<string, unknown> | undefined): boolean {
  if (next?.name !== "change" || msg.name !== "change") return false;
  if (msg.node !== next.node || msg.visit !== next.visit) return false;
  return OVER_AND_OVER.has(store.get(String(msg.node))?.type ?? "");
}

// What a field has yet to say: a change it is holding for a moment, so that
// typing is not a message per key. Whatever the tab sends next goes after
// it, never before, or a click right after a paste would reach Python
// ahead of the text and its handler would read what was there before.
const unsaid = new Set<() => void>();

// Hold a change back, by the function that sends it. The answer takes it
// off the list again, for a field that sent it on its own time.
export function holdBack(say: () => void): () => void {
  unsaid.add(say);
  return () => {
    unsaid.delete(say);
  };
}

// ------------------------------------------------------- what is not answered
//
// The session answers each event: it is done with it, or it did not take it.
// Until then the tab keeps what was said. So a text that someone typed is in
// one of three places. The session has it, its field has it, or the person is
// shown it, to be copied: when the page did not take it, when its field went
// while it was typed in, and when the session ended before it answered.
//
// What was typed, as the person would read it, one text or some. It is empty
// for a press, and null for a text that is not to be shown.
export type Typed = string | string[] | null;
interface Waiting {
  msg: Record<string, unknown>;
  text: Typed;
  // The text of a field that goes on by what is typed next has one name, by
  // which the last stands for all of it.
  run?: string;
  at: number;
  done?: (through: boolean | null) => void;
}
const waiting = new Map<string, Waiting>();
let tagged = 0;

// `back` is set by a component that has put the text of it in its field, or
// has it there still.
export interface Lost {
  node: string;
  name: string;
  payload: unknown;
  ended: boolean;
  text: Typed;
  run?: string;
  back?: boolean;
}

const lostOf = ({ msg, text, run }: Waiting, ended: boolean): Lost => ({ node: String(msg.node), name: String(msg.name), payload: msg.payload, ended, text, run });
const tell = (detail: Lost) => window.dispatchEvent(new CustomEvent("mw:unheard", { detail }));
// A field says its text over and over, so the last one is all of it.
const shownAs = (e: Lost): Shown[] => [e.text].flat().map((text) => ({ text, run: e.run, field: Array.isArray(e.text) ? e.node : undefined }));

// Another message says all that this one did, which is not sent.
function passOver(msg: Record<string, unknown>) {
  const one = waiting.get(String(msg.tag));
  waiting.delete(String(msg.tag));
  one?.done?.(null);
}

function hearAnswer(args: Record<string, unknown>) {
  const one = waiting.get(String(args.tag));
  if (!one) return;
  waiting.delete(String(args.tag));
  dropSent(sent.findIndex((s) => s.msg === one.msg));
  if (args.taken === false) {
    const said = lostOf(one, false);
    // On another page a component of the same name is another one.
    if (!args.left && !goingTo && one.msg.visit === onVisit) tell(said);
    if (!said.back) show(t("not_sent"), shownAs(said));
  }
  one.done?.(args.through !== false);
}

// A session that has ended answers nothing any more. A press that was meant
// for the page as it was is not made on the one that comes: the person is
// told, once that page is there. Another page that was asked for is gone to
// all the same.
const JUST_BEFORE = 30_000;
const OWN = new Set(["@show", "@mark"]);
let lost: { path: string; events: Lost[]; forms: { node: string; texts: string[] }[]; texts: Shown[] } | null = null;
let telling = 0;
// What holds a text that Python is not told of until it is sent, a form say,
// and what was typed there, to read.
export const unsaved = new Map<string, () => string[]>();

// A component can say something by itself, a map or a player of the app's own
// on a screen that nobody touches. That is not told as something a person did.
const BY_HAND = 5000;
let touchedAt = -Infinity;
const byItself = new WeakSet<Record<string, unknown>>();
if (typeof window !== "undefined") {
  for (const kind of ["pointerdown", "keydown", "click", "input", "drop"])
    window.addEventListener(kind, () => (touchedAt = performance.now()), { capture: true, passive: true });
}

function noteLost(): Record<string, unknown> | undefined {
  // A session can end before its page is there. What was lost before it is
  // still to be told then.
  const gone = lost?.events ?? [];
  for (const w of waiting.values()) if (!byItself.has(w.msg) && (w.text !== "" || cutAt - w.at < JUST_BEFORE)) gone.push(lostOf(w, true));
  const events = gone.filter((e, i) => e.name !== "change" || !gone.some((o, k) => k > i && o.name === "change" && o.node === e.node && o.run === e.run));
  const forms = [...unsaved].map(([node, texts]) => ({ node, texts: texts() })).filter((f) => f.texts.length);
  lost = { path: lost?.path ?? bare(boot.path), events, forms, texts: lost?.texts ?? [] };
  for (const [tag, one] of Array.from(waiting)) {
    waiting.delete(tag);
    one.done?.(null);
  }
  return goingTo && cutAt - goingTo.at < JUST_BEFORE ? goingTo.msg : undefined;
}

// There is no other session after this one, and the page takes nothing any
// more. So everything that was typed and not stored is told of.
function endForGood(why: string) {
  leaveField();
  sayFirst();
  closedForGood = true;
  endReason = why;
  setStatus("closed");
  noteLost();
  tellSoon();
}

// What a field said last that was not heard, while the new page is drawn.
export function lostChange(node: string): Lost | undefined {
  return lost?.events.findLast((e) => e.node === node && e.name === "change");
}

// A text that was typed is not in its field any more.
export function noteGone(field: string | undefined, text: Typed, title = t("not_sent"), run?: string) {
  const gone = [text].flat().map((text) => ({ text, field, run }));
  if (lost) lost.texts.push(...gone);
  else show(title, gone);
}

// Once the components are there to hear of it.
function tellSoon() {
  telling ||= window.setTimeout(() => {
    telling = 0;
    tellLost();
  });
}

function tellLost() {
  if (!lost) return;
  const { path, events, forms, texts } = lost;
  lost = null;
  // With another page asked for, or no session any more, nothing is put back.
  const here = samePath(path, bare(boot.path)) && !goingTo && !closedForGood;
  // A window that is closing is on the screen for a moment still.
  const stays = (id: string) => {
    const el = here ? document.querySelector(`[data-node="${CSS.escape(id)}"]`) : null;
    return el !== null && !el.closest("[data-closed]");
  };
  for (const e of events) if (stays(e.node)) tell(e);
  const left = events.filter((e) => !(e.back && stays(e.node)));
  const shut = forms.filter((f) => !stays(f.node));
  // What is back in its place was sent all the same, and nobody knows whether
  // it was handled. A field goes on from what it said, and says it again.
  const again = events.some((e) => e.name !== "change");
  if (left.length || texts.length || shut.length || again)
    show(t("not_through"), [...left.flatMap(shownAs), ...texts, ...shut.flatMap((f) => f.texts.map((text) => ({ text, field: f.node })))]);
}

// ------------------------------------------------------- the notice of it
//
// One for all of it, which stays until it is closed.
interface Shown {
  text: string | null;
  field?: string;
  run?: string;
}
interface Notice {
  id: string;
  title: string;
  texts: (Shown & { text: string })[];
}
let notice: Notice | null = null;

function show(title: string, more: Shown[]) {
  // A press that came to nothing did nothing, which can be seen.
  if (title !== t("not_through") && more.every((m) => m.text === "")) return;
  const texts = notice?.texts ?? [];
  for (const { text, field, run } of more) {
    if (!text) continue;
    // What was typed on in the same field stands for what it was before.
    const at = texts.findIndex((had) => (run !== undefined ? had.run === run : field !== undefined && had.field === field && (text.startsWith(had.text) || had.text.startsWith(text))));
    if (at < 0) texts.push({ text, field, run });
    else if (run !== undefined || text.length > texts[at].text.length) texts[at] = { text, field, run };
  }
  if (notice?.title === t("not_through")) title = notice.title;
  const all = texts.map((one) => one.text).join("\n");
  const about = (copy: string) => ({
    title,
    description: all || undefined,
    type: "warning",
    timeout: 0,
    actionProps: all ? { children: copy, onClick: () => void copyText(all).then(() => notice && toast.update(notice.id, about(t("copied")))) } : undefined,
  });
  if (notice) {
    notice.title = title;
    toast.update(notice.id, about(t("copy")));
    return;
  }
  const made: Notice = { id: "", title, texts };
  notice = made;
  made.id = toast.add({
    ...about(t("copy")),
    onClose: () => {
      if (notice === made) notice = null;
    },
  });
}

export const isSecret = (node: string) => store.get(node)?.props.kind === "password";

function sayFirst() {
  if (unsaid.size === 0) return;
  const due = [...unsaid];
  // Emptied before any of it is said, since saying it sends, and sending
  // comes back here.
  unsaid.clear();
  for (const say of due) say();
}

function send(msg: Record<string, unknown>) {
  if (performance.now() - touchedAt > BY_HAND) byItself.add(msg);
  sayFirst();
  if (socket && socket.readyState === WebSocket.OPEN && status === "open") sendNow(msg, true);
  else if (!closedForGood) {
    if (queue.length && overtaken(queue[queue.length - 1], msg)) passOver(queue.pop()!);
    queue.push(msg);
  }
}

export function emit(node: string, name: string, payload: unknown = null) {
  if (OWN.has(name)) send({ type: "event", node, name, payload, visit: spokenOn() });
  else say(node, name, payload, "");
}

function say(node: string, name: string, payload: unknown, text: Typed, done?: Waiting["done"], run?: string) {
  const msg = { type: "event", node, name, payload, tag: String(++tagged), visit: spokenOn() };
  if (closedForGood) return done?.(null);
  waiting.set(msg.tag, { msg, text, run, at: performance.now(), done });
  send(msg);
}
if (typeof window !== "undefined") (window as unknown as { __mwEmit?: typeof emit }).__mwEmit = emit;

export function answer(request: string, payload: unknown) {
  send({ type: "answer", request, payload });
}

// ------------------------------------------------------------ events heard
//
// A component may wait to hear that the session is done with an event it
// sent: the handler has run, or there was none, and the page is drawn.
// A session that says nothing is not waited for longer than this. It is
// long, so that a handler that takes its time is waited for.
const HEARD_WITHIN = 30000;

export async function emitHeard(node: string, name: string, payload: unknown = null): Promise<void> {
  await emitAsked(node, name, payload);
}

// The same, and whether the page as it is now is the last word on it. It is
// not when the handler raised, when it left work behind that may still
// store something. With no answer at all it is null: the session is gone, or
// not waited for any longer. `text` is what was typed, for an event that takes
// it along.
export function emitAsked(node: string, name: string, payload: unknown = null, text: Typed = "", run?: string): Promise<boolean | null> {
  return new Promise((resolve) => {
    const timer = globalThis.setTimeout(() => resolve(null), HEARD_WITHIN);
    const done = (through: boolean | null) => {
      globalThis.clearTimeout(timer);
      resolve(through);
    };
    say(node, name, payload, text, done, run);
  });
}

// ---------------------------------------------------------------- requests
//
// A request is something the session answers over the socket without a render:
// a handler's return value (a Combobox search), one of the session's files, or
// an upload. Bytes travel as binary frames tagged with the request id. A request
// lives within one socket connection: when the socket goes, every pending
// request rejects, and the component asks again if it still wants to.

const CHUNK = 256 * 1024;
const BUFFER_HIGH = 1024 * 1024;

interface Pending {
  resolve: (v: unknown) => void;
  reject: (e: Error) => void;
  onHead?: (meta: unknown) => void;
  onChunk?: (data: Uint8Array) => void;
}
const pending = new Map<string, Pending>();

export interface RequestOptions {
  /** Bytes to send after the message; `size` is announced so the server can refuse early. */
  body?: Blob;
  onProgress?: (fraction: number) => void;
  onHead?: (meta: unknown) => void;
  onChunk?: (data: Uint8Array) => void;
}

export interface Ongoing<T> extends Promise<T> {
  cancel: () => void;
}

function packFrame(request: string, data: Uint8Array): Uint8Array<ArrayBuffer> {
  const id = new TextEncoder().encode(request);
  const out = new Uint8Array(1 + id.length + data.length);
  out[0] = id.length;
  out.set(id, 1);
  out.set(data, 1 + id.length);
  return out;
}

function unpackFrame(buffer: ArrayBuffer): [string, Uint8Array] | null {
  const bytes = new Uint8Array(buffer);
  if (!bytes.length) return null;
  const n = bytes[0];
  if (n === 0 || n > 32 || bytes.length < 1 + n) return null;
  return [new TextDecoder().decode(bytes.subarray(1, 1 + n)), bytes.subarray(1 + n)];
}

// The browser's time zone by its name, such as Europe/Amsterdam, or null
// from one that does not say.
function timeZone(): string | null {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || null;
  } catch {
    return null;
  }
}

function requestId(): string {
  const bytes = new Uint8Array(8);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export function request(node: string, name: string, payload: unknown = null, opts: RequestOptions = {}): Ongoing<unknown> {
  const id = requestId();
  let settled = false;
  const promise = new Promise<unknown>((resolve, reject) => {
    pending.set(id, {
      resolve: (v) => {
        settled = true;
        resolve(v);
      },
      reject: (e) => {
        settled = true;
        reject(e);
      },
      onHead: opts.onHead,
      onChunk: opts.onChunk,
    });
    const msg: Record<string, unknown> = { type: "request", node, name, request: id, payload };
    if (opts.body) msg.size = opts.body.size;
    if (!socket || socket.readyState !== WebSocket.OPEN || status !== "open") {
      pending.delete(id);
      reject(new Error(t("disconnected")));
      return;
    }
    sayFirst();
    sendNow(msg);
    // The browser cannot read every file it hands over: a folder, one this
    // person may not open, one that was moved or changed after it was chosen.
    if (opts.body) stream(id, opts.body, opts.onProgress, () => settled).catch(() => giveUp(id, t("file_unreadable")));
  }) as Ongoing<unknown>;
  promise.cancel = () => giveUp(id, "cancelled");
  return promise;
}

// Stop waiting for an answer, and tell the session to stop working on it.
function giveUp(id: string, why: string) {
  const p = pending.get(id);
  if (!p) return;
  pending.delete(id);
  if (socket && socket.readyState === WebSocket.OPEN) sendNow({ type: "cancel", request: id });
  p.reject(new Error(why));
}

// The body in frames, holding back while the socket's buffer is full so a big
// file never sits in memory twice.
async function stream(id: string, body: Blob, onProgress: ((f: number) => void) | undefined, done: () => boolean) {
  const total = body.size;
  let sent = 0;
  while (sent < total && !done()) {
    const s = socket;
    if (!s || s.readyState !== WebSocket.OPEN) return;
    if (s.bufferedAmount > BUFFER_HIGH) {
      await new Promise((r) => setTimeout(r, 20));
      continue;
    }
    const slice = body.slice(sent, Math.min(total, sent + CHUNK));
    const bytes = new Uint8Array(await slice.arrayBuffer());
    const again = socket;
    if (!again || again !== s || again.readyState !== WebSocket.OPEN) return;
    again.send(packFrame(id, bytes));
    sent += bytes.length;
    // One that was answered meanwhile, refused say, is on its way no more.
    if (!done()) onProgress?.(sent / total);
  }
}

function rejectPending(why: string) {
  const all = Array.from(pending.values());
  pending.clear();
  for (const p of all) p.reject(new Error(why));
}

// What a browser shows without running anything in it: a PDF, a picture that
// is no drawing with scripts in it, plain text, Markdown, sound and film. To a tab or a
// frame that is pointed at them, the bytes of a session file are a page of
// this app, so only these are opened and any other file is saved.
const RUNS_NOTHING = /^(application\/pdf|text\/(plain|markdown)|image\/(png|jpeg|gif|webp|avif|bmp)|audio\/[\w.-]+|video\/[\w.-]+)$/;
const bareType = (mime: string) => mime.split(";")[0].trim().toLowerCase();
export function runsNothing(mime: string | undefined): boolean {
  return RUNS_NOTHING.test(bareType(mime ?? ""));
}

// The type the server gave with the bytes of a file, once they are here. It
// is the one to go by, where a message or a prop only says what a file is.
const fileTypes = new Map<string, string>();
export function fileType(id: string): string | undefined {
  return fileTypes.get(id);
}

// Bytes as an address that holds them. A page at such an address has an
// origin of its own, so it reaches nothing of this app.
function dataUrl(parts: Uint8Array[], type: string): string {
  let text = "";
  for (const part of parts) {
    for (let i = 0; i < part.length; i += 0x8000) text += String.fromCharCode(...part.subarray(i, i + 0x8000));
  }
  return `data:${type};base64,${btoa(text)}`;
}

// One of the session's files, as a URL the tab keeps for the session.
const fileUrls = new Map<string, Promise<string>>();
export function fileUrl(id: string): Promise<string> {
  let p = fileUrls.get(id);
  if (p) return p;
  const parts: Uint8Array[] = [];
  let mime = "application/octet-stream";
  p = request("", "file", { id }, {
    onHead: (meta) => {
      mime = String((meta as { mime?: string })?.mime ?? mime);
    },
    onChunk: (data) => parts.push(data.slice()),
  }).then(() => {
    const type = bareType(mime);
    fileTypes.set(id, type);
    // The address is a page of this app to whoever opens it, by a link or
    // by hand. So the bytes keep their type only when nothing in them runs,
    // and any other file is plain bytes at its address. A drawing is the
    // picture it is on a page, and a page of nobody's opened by hand.
    if (type === "image/svg+xml") return dataUrl(parts, type);
    // The type that was tested and nothing more of what was sent, since a
    // browser reads the rest of such a line in ways of its own. Text keeps
    // the encoding it was said to be in.
    const charset = /;\s*charset=([\w.:-]+)\s*(?:;|$)/i.exec(mime)?.[1];
    const kept = runsNothing(type) ? (charset ? `${type}; charset=${charset}` : type) : "application/octet-stream";
    return URL.createObjectURL(new Blob(parts as BlobPart[], { type: kept }));
  });
  p.catch(() => fileUrls.delete(id));
  fileUrls.set(id, p);
  return p;
}

export function saveFile(id: string, filename: string): Promise<void> {
  return fileUrl(id).then((url) => {
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.rel = "noopener";
    document.body.appendChild(a);
    a.click();
    a.remove();
  });
}

function forgetFiles() {
  for (const p of fileUrls.values()) void p.then((url) => URL.revokeObjectURL(url)).catch(() => undefined);
  fileUrls.clear();
  fileTypes.clear();
}

// A hash names a heading on the page being opened: the server never sees it,
// the tab scrolls there once the page has mounted. Without one, the page
// opens at the top, or where the reader left it when the history brings it back.
let pendingHash: string | null = null;
// Whether the page that is put here next is another one than the tab is
// on, as the navigation before it said.
let anotherPage = false;
// Whether it is the first page of another session than the one before it.
let anew = false;
// The page that is on the screen, by its address without the query. The
// session can be on the next one already, and so can `boot.path`.
let drawn = "";
export function drawnPage(): string {
  return drawn;
}
// The visit of a page that is on the screen, as the session counts them. Every
// event says it, for the session to tell a press on the page that is left
// from one on the page that has taken its place. Something that was held back
// is of the visit it was done on. Another session counts anew.
interface Spot {
  session: string | null;
  visit: number | null;
}
let onVisit: number | null = null;
let heldOn: Spot | null = null;
export function spot(): Spot {
  return { session: sessionId, visit: onVisit };
}
function spokenOn(): number | null {
  return heldOn && heldOn.session === sessionId ? heldOn.visit : onVisit;
}
export function asOf(at: Spot, say: () => void) {
  const was = heldOn;
  heldOn = at;
  try {
    say();
  } finally {
    heldOn = was;
  }
}
const bare = (path: string) => path.split(/[?#]/, 1)[0];
let pendingScroll: number | null = null;
let poppedScroll: number | null = null;
// Each navigation has a number, which the page that comes of it says back. One
// by the browser's own buttons has its address in the bar already, and until
// the last of those is answered the address is not this tab's to change.
let asked = 0;
let popping: number | null = null;
// The last one, until the session has said where the tab is.
let goingTo: { msg: Record<string, unknown>; at: number } | null = null;
export function navigate(path: string, byButton = false) {
  asked += 1;
  popping = byButton ? asked : null;
  if (byButton) window.dispatchEvent(new CustomEvent("mw:popped"));
  const [bare, hash] = path.split("#", 2);
  pendingHash = hash || null;
  const msg = { type: "navigate", path: bare, asked };
  goingTo = { msg, at: performance.now() };
  send(msg);
}

// What a word of the session's on where the tab is comes to: whether the
// browser's own buttons are further on, and whether it answers the last of
// them.
function answered(args: Record<string, unknown>): { further: boolean; back: boolean } {
  const back = popping !== null && args.asked === popping;
  if (back) popping = null;
  if (args.asked === undefined || args.asked === goingTo?.msg.asked) goingTo = null;
  return { further: popping !== null, back };
}

// Settles when the promise does, or after the wait, whichever comes first,
// and says which it was.
function within(p: Promise<unknown>, ms: number): Promise<boolean> {
  return new Promise((resolve) => {
    const timer = window.setTimeout(() => resolve(false), ms);
    const done = () => {
      window.clearTimeout(timer);
      resolve(true);
    };
    p.then(done, done);
  });
}

function scrollToHash(hash: string, tries = 20) {
  const el = document.getElementById(hash);
  if (el) {
    el.scrollIntoView({ block: "start" });
    return;
  }
  // The heading may be inside a lazy chunk still loading.
  if (tries > 0) window.setTimeout(() => scrollToHash(hash, tries - 1), 100);
}

// Another app on the domain, under a prefix of its own, has a session of its
// own in the same tab.
const kept = () => `mw:session${base()}`;

function storeSession() {
  try {
    sessionStorage.setItem(kept(), JSON.stringify({ id: sessionId, resume: resumeToken, path: boot.path }));
  } catch {
    // storage may be unavailable; a reload then starts a fresh session
  }
}

// Two things a page may need that arrive after the bundle: the runtime
// compiler for a class the precompiled stylesheet lacks, and the Markdown
// renderer's chunk. Drawn before they have loaded, the page would paint
// without them and then jump, so the first page that needs one waits, parked
// with everything about the page that follows it, while the page before stays
// on screen. The wait is bounded, and after a wait that ran out the page is
// drawn as it is from then on.
let parked: ServerMessage[] | null = null;
let gaveUp = false;

function stillLoading(nodes: Record<string, Node>): Promise<unknown> | null {
  const waits: Promise<unknown>[] = [];
  if (!runtimeLoaded() && needsRuntime(nodes)) waits.push(ensureTailwindRuntime());
  if (!markdownLoaded() && needsMarkdown(nodes)) waits.push(preloadMarkdown());
  return waits.length ? Promise.all(waits) : null;
}

function park(m: ServerMessage): boolean {
  if (parked === null) return false;
  if (m.type === "mount" || m.type === "patch" || m.type === "stream" || m.type === "command") {
    parked.push(m);
    return true;
  }
  return false;
}

function handle(env: Envelope<ServerMessage>) {
  const m = env.msg;
  if (m.type !== "session") {
    // Numbered messages arrive once, in order: a duplicate from a replay that
    // overlapped a live send is dropped. Seq 0 is unnumbered (a reply, a head,
    // a message before any session) and leaves the counter alone.
    if (env.seq > 0) {
      if (env.seq <= lastSeq) return;
      lastSeq = env.seq;
    }
  }
  if (park(m)) return;
  apply(m);
}

function apply(m: ServerMessage) {
  switch (m.type) {
    case "session": {
      // The same session: what was queued while disconnected goes now, in order.
      // A new one: the old session's clicks and queries would land on fresh
      // state, so they are dropped, as are the files the old session held.
      const same = m.id === sessionId;
      if (!same) {
        const going = sessionId === null ? undefined : noteLost();
        anew = sessionId !== null;
        lastSeq = 0;
        onVisit = null;
        if (!going) popping = null;
        queue.length = 0;
        if (going) queue.push(going);
        while (sent.length) dropSent();
        if (sessionId !== null) {
          forgetFiles();
          window.dispatchEvent(new CustomEvent("mw:files-gone"));
        }
        forgetReplies();
        // The marks were the other session's.
        marks.set([]);
      }
      sessionId = m.id;
      resumeToken = m.resume;
      storeSession();
      try {
        sessionStorage.removeItem(RELOADED_FOR);
      } catch {
        // storage may be unavailable
      }
      if (m.components) syncVersions(m.components);
      setStatus("open");
      if (same && typeof m.heard === "number") sendAgain(m.heard);
      while (queue.length && socket && socket.readyState === WebSocket.OPEN) sendNow(queue.shift()!, true);
      break;
    }
    case "mount": {
      // Another page than the tab knew of: the session went on to it while
      // the tab was away, or was on its way there as the tab was loaded.
      // The same page with another query is no step of its own in the history.
      if (m.path && !samePath(m.path, boot.path)) command("navigate", { path: m.path, replace: samePath(bare(m.path), bare(boot.path)) });
      const loading = gaveUp ? null : stillLoading(m.nodes);
      if (loading) {
        parked = [m];
        void within(loading, 2000).then((inTime) => {
          gaveUp = !inTime;
          const queued = parked ?? [];
          parked = null;
          for (const q of queued) apply(q);
        });
        break;
      }
      // The keyboard may still wait for something on the page that goes.
      // Where this page wants it is said behind the page itself.
      dropFocus();
      // The session says which page it is. The first one of a session is
      // told by its address: a tab whose session was lost goes on where it was.
      store.mount(m.root, m.nodes, m.title, onVisit === null ? anotherPage : (m.since ?? 0) > onVisit);
      if (anew) store.startAnew();
      anew = false;
      anotherPage = false;
      onVisit = m.visit ?? null;
      // A heading in the address is gone to when the tab opens on it, and not
      // when the page is put here anew for a session that was lost.
      const opens = drawn === "";
      drawn = bare(boot.path);
      // A page brings its marks. The ones there were are the last page's.
      marks.set(parseMarks(m.marks));
      const hash = pendingHash ?? (opens && window.location.hash ? window.location.hash.slice(1) : null);
      pendingHash = null;
      if (hash) window.setTimeout(() => scrollToHash(hash), 50);
      else if (pendingScroll !== null) restoreScroll(pendingScroll);
      pendingScroll = null;
      if (lost) tellSoon();
      break;
    }
    case "patch":
      store.patch(m.ops);
      break;
    case "stream":
      feed(m.node, m.chunk as Chunk);
      break;
    case "command":
      command(m.name, m.args);
      break;
    case "error":
      if (m.fatal) {
        endForGood(m.message);
      } else {
        toast.add({ title: m.message, type: "error" });
      }
      break;
    case "ask":
      window.dispatchEvent(new CustomEvent("mw:ask", { detail: m }));
      break;
    case "head": {
      pending.get(m.request)?.onHead?.(m.payload);
      break;
    }
    case "reply": {
      const p = pending.get(m.request);
      if (!p) break;
      pending.delete(m.request);
      if (m.error) p.reject(new Error(m.error, { cause: m.payload }));
      else p.resolve(m.payload);
      break;
    }
  }
}

function command(name: string, args: Record<string, unknown>) {
  switch (name) {
    case "toast": {
      const tone = String(args.tone ?? "default");
      const type = tone === "destructive" ? "error" : tone === "success" || tone === "warning" ? tone : tone === "primary" || tone === "accent" ? "info" : undefined;
      const message = String(args.message ?? "");
      const action = args.action as { id: string; label: string } | undefined;
      // The action runs once, so the toast goes with the press: left
      // there, its button would take a second press that does nothing.
      let shown = "";
      const actionProps = action
        ? {
            children: action.label,
            onClick: () => {
              emit(`toast:${action.id}`, "action");
              toast.close(shown);
            },
          }
        : undefined;
      shown = toast.add(args.title ? { title: String(args.title), description: message, type, actionProps } : { title: message, type, actionProps });
      break;
    }
    case "navigate": {
      // The server already switched the session's page; the tab follows without a reload.
      const path = String(args.path);
      // Another page, and not the one it is on with another query: what
      // the browser keeps of the page body ends with the page.
      anotherPage = !samePath(bare(boot.path), bare(path));
      boot.path = path;
      storeSession();
      if (args.hash) pendingHash = String(args.hash);
      const browserPath = toBrowser(path);
      const target = pendingHash ? `${browserPath}#${pendingHash}` : browserPath;
      // Compared as app paths: the prefix with and without its slash is one page,
      // so a popped history entry is never pushed over. The query is part
      // of where the tab is.
      const { further, back } = answered(args);
      if (further) {
        // The address is of a page that is still to come.
      } else if (back) {
        // The page it went back to can have sent the session on.
        if (!samePath(here(), path)) window.history.replaceState({ mw: true }, "", target);
      } else if (!samePath(here(), path) || window.location.hash !== (pendingHash ? `#${pendingHash}` : "")) {
        // A page that sent the session on before it was drawn leaves no
        // entry behind: the back button would only be sent on again.
        if (args.replace) window.history.replaceState({ mw: true }, "", target);
        else {
          keepScrollInHistory();
          window.history.pushState({ mw: true }, "", target);
        }
      }
      if (args.title) document.title = String(args.title);
      // The mount that follows opens the page at the top, or where it was
      // left when the back or forward button brought it back.
      pendingScroll = (further ? null : poppedScroll) ?? 0;
      if (!further) poppedScroll = null;
      break;
    }
    case "stay": {
      // The page that was asked for did not come. The address goes back to the
      // one that is there.
      const at = String(args.path ?? boot.path);
      if (!answered(args).further && !samePath(here(), at)) window.history.pushState({ mw: true }, "", toBrowser(at));
      break;
    }
    case "title":
      document.title = String(args.title ?? "");
      break;
    case "clipboard": {
      // A page that is not served over HTTPS or from localhost has no
      // clipboard, and a browser may refuse the write.
      const written = navigator.clipboard ? navigator.clipboard.writeText(String(args.text ?? "")) : Promise.reject(new Error("no clipboard"));
      written.then(
        () => toast.add({ title: t("copied"), type: "success", timeout: 1500 }),
        () => toast.add({ title: t("copy_failed"), type: "error" }),
      );
      break;
    }
    case "print":
      // After two frames: the patch that came just before has been drawn by then.
      requestAnimationFrame(() => requestAnimationFrame(() => window.print()));
      break;
    case "reload": {
      // The server has another bundle than this page runs. The page loads
      // again, once: if what comes back is sent for again, for the same
      // bundle, something on the way keeps handing out an old page, and
      // loading it over and over would get nowhere. It then stays as it is
      // and says so, with the reload a person can ask for.
      closedForGood = true;
      const wanted = String(args.bundle ?? "");
      let again = true;
      try {
        again = sessionStorage.getItem(RELOADED_FOR) === wanted;
        sessionStorage.setItem(RELOADED_FOR, wanted);
      } catch {
        // Without storage there is no telling, and no loop either.
      }
      if (again) {
        endReason = t("page_out_of_date");
        setStatus("closed");
      } else {
        window.location.reload();
      }
      break;
    }
    case "theme":
      applyTheme(args as { css?: string; boot?: ThemeBoot });
      break;
    case "logout":
      closedForGood = true;
      void signOut();
      break;
    case "load": {
      // One of the app's routes or mounts, which is no page. The browser
      // asks for it as it does for an address that is typed. What comes
      // back may be a file to save, and the page then stays as it is.
      answered(args);
      const hash = args.hash ? String(args.hash) : pendingHash;
      pendingHash = null;
      const to = safeUrl(String(args.path ?? ""));
      if (to !== "about:blank") window.location.assign(hash ? `${to}#${hash}` : to);
      break;
    }
    case "leave":
      // The sign-in behind this session is over: the page goes, not only its input.
      closedForGood = true;
      if (!isSigningOut()) window.location.assign(safeUrl(String(args.to ?? "/")));
      break;
    case "reload_component":
      invalidate(args.name ? String(args.name) : undefined, args.version ? String(args.version) : undefined);
      window.dispatchEvent(new CustomEvent("mw:reload-component", { detail: { name: args.name } }));
      break;
    case "download": {
      void saveFile(String(args.id), String(args.filename ?? "")).catch(() => {
        toast.add({ title: t("download_failed"), type: "error" });
      });
      break;
    }
    case "activity":
      busy = Boolean(args.busy);
      break;
    case "form_issues":
      window.dispatchEvent(new CustomEvent("mw:form-issues", { detail: { node: String(args.node), issues: args.issues ?? [] } }));
      break;
    case "moved":
      window.dispatchEvent(new CustomEvent("mw:moved", { detail: { node: String(args.node) } }));
      break;
    case "heard":
      hearAnswer(args);
      break;
    case "reset":
      store.reset(Array.isArray(args.ids) ? args.ids.map(String) : []);
      break;
    case "marks":
      marks.set(parseMarks(args.list));
      break;
    case "focus":
      focusOnceDrawn(String(args.id), typeof args.field === "string" ? args.field : undefined);
      break;
    default:
      console.warn("millwork: unknown command", name, args);
  }
}

// Where the address bar is, as the app spells it: the path and its query.
function here(): string {
  return toApp(window.location.pathname) + window.location.search;
}

if (typeof window !== "undefined") {
  // A phone ends a page that is out of sight without a word.
  window.addEventListener("pagehide", sayFirst);
  // An entry that waits for the line is on no server yet, and its field is
  // empty. Loading the page again is what people do when it says that it is
  // reconnecting.
  window.addEventListener("beforeunload", (e) => {
    if (status !== "open" && !closedForGood && Array.from(waiting.values()).some((w) => w.text !== "")) e.preventDefault();
  });
  document.addEventListener("visibilitychange", () => document.visibilityState === "hidden" && sayFirst());
  window.addEventListener("popstate", () => {
    const path = here();
    if (!samePath(path, boot.path) || popping !== null) {
      poppedScroll = scrollFromHistory();
      navigate(path + window.location.hash, true);
    }
  });
  watchScroll();
}

export function connect() {
  if (closedForGood) return;
  const url = new URL(boot.ws, window.location.href);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  setStatus(sessionId ? "reconnecting" : "connecting");
  socket = new WebSocket(url.toString());
  socket.binaryType = "arraybuffer";

  socket.onopen = () => {
    retry = 0;
    let stored: { id: string; resume: string; path: string } | null = null;
    try {
      const raw = sessionStorage.getItem(kept());
      stored = raw ? JSON.parse(raw) : null;
    } catch {
      stored = null;
    }
    const resumable = stored && samePath(stored.path, boot.path) ? stored : null;
    sendNow({
      type: "hello",
      path: boot.path,
      session: sessionId ?? resumable?.id ?? null,
      resume: resumeToken ?? resumable?.resume ?? null,
      seq: sessionId ? lastSeq : 0,
      protocol: boot.protocol,
      bundle: boot.bundle ?? null,
      timezone: timeZone(),
      theme: theme().stamp ?? null,
      line: (lineName ||= requestId()),
      user: boot.user?.id ?? null,
    });
    // "open" comes with the session message: nothing else is sent before the
    // server has said which session this socket speaks for.
  };

  socket.onmessage = (ev) => {
    if (ev.data instanceof ArrayBuffer) {
      const frame = unpackFrame(ev.data);
      if (frame) pending.get(frame[0])?.onChunk?.(frame[1]);
      return;
    }
    try {
      handle(JSON.parse(ev.data as string) as Envelope<ServerMessage>);
    } catch (e) {
      console.error("millwork: bad message", e);
    }
  };

  socket.onclose = (ev) => {
    if (status === "open") cutAt = performance.now();
    socket = null;
    rejectPending(t("disconnected"));
    if (closedForGood || ev.code === 4426) return;
    if (ev.code === 4409) {
      // Another tab took this session over. A duplicate begins with what this
      // one had stored, so this one goes on with a session of its own, or
      // each would take it from the other in turn.
      try {
        sessionStorage.removeItem(kept());
      } catch {
        // storage may be unavailable
      }
      endForGood(t("other_tab"));
      return;
    }
    setStatus("reconnecting");
    const delay = Math.min(10000, 500 * 2 ** retry);
    retry += 1;
    window.setTimeout(connect, delay);
  };
}
