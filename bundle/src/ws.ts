// The session socket: hello, resume, events, and the server's messages.
//
// Messages sent while the socket is not open are queued and flushed right
// after the next hello, so a click during a reconnect is delayed, not lost.

import { useEffect, useState } from "react";
import { applyTheme, t, theme, type ThemeBoot } from "./theme";
import { store, type Node, type PatchOp } from "./store";
import { base, samePath, safeUrl, signOut, toApp, toBrowser } from "./lib";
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
  for (const l of listeners) l(s);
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
const sent: { seq: number; text: string; msg: Record<string, unknown>; at: number }[] = [];
let sentChars = 0;
// When the session was last heard, and when its connection went.
let heardAt = 0;
let cutAt = 0;
// What the tab calls itself, for the session to tell its numbers from those
// of the page that was loaded before it.
let lineName = "";

function keepSent(seq: number, text: string, msg: Record<string, unknown>) {
  sent.push({ seq, text, msg, at: performance.now() });
  sentChars += text.length;
  while (sent.length > KEPT || sentChars > KEPT_CHARS) dropSent();
}

function dropSent() {
  sentChars -= sent.shift()!.text.length;
}

function sendAgain(heard: number) {
  while (sent.length && sent[0].seq <= heard) dropSent();
  sent.forEach(({ text, msg }, i) => {
    if (!overtaken(msg, sent[i + 1]?.msg)) socket?.send(text);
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

// What a person did that no session heard, since the one it was for has
// ended meanwhile. The new one begins its page anew, and a press that was
// meant for the page as it was is not made on this one. It is told of once
// the page is there: to the components it came from, which put a text back,
// and to the person. What was sent shortly before the connection went, with
// no word from the session since, may not have arrived either. Another page
// that was asked for is gone to all the same.
const JUST_BEFORE = 30_000;
const OWN = new Set(["@show", "@mark"]);
let lost: { path: string; events: Lost[]; forms: string[]; texts: string[] } | null = null;
let telling = 0;
// The forms with something in them that was not saved.
export const unsaved = new Set<string>();
let lostToast: string | null = null;

// `back` is set by a component that has put the text of it in its field.
export interface Lost {
  node: string;
  name: string;
  payload: unknown;
  ended: boolean;
  // What was typed, to be shown when there is no field to put it back in.
  text: string;
  back?: boolean;
}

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
  const unsure = sent.filter((s) => s.at > heardAt && cutAt - s.at < JUST_BEFORE);
  const all = [...unsure.map((s) => s.msg), ...queue];
  const said = all.filter((m) => m.type === "event" && !OWN.has(String(m.name)) && !byItself.has(m));
  // Of what a field said over and over, the last is what it says.
  const gone = said.filter((m, i) => m.name !== "change" || !said.some((o, k) => k > i && o.node === m.node && o.name === "change"));
  if (gone.length || unsaved.size) lost = { path: bare(boot.path), texts: [], forms: [...unsaved], events: gone.map((m) => ({ node: String(m.node), name: String(m.name), payload: m.payload, ended: true, text: textOf(m) })) };
  return all.filter((m) => m.type === "navigate").at(-1);
}

// What a field said last that was not heard, while the new page is drawn.
export function lostChange(node: string): Lost | undefined {
  return lost?.events.find((e) => e.node === node && e.name === "change");
}

// A text that was typed is not in its field any more.
export function noteGone(node: string, text: string) {
  lost ??= { path: bare(boot.path), events: [], forms: [], texts: [] };
  lost.texts.push(isSecret(node) ? "" : text);
  tellSoon();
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
  const here = samePath(path, bare(boot.path));
  // A window that is closing is on the screen for a moment still.
  const stays = (id: string) => {
    const el = here ? document.querySelector(`[data-node="${CSS.escape(id)}"]`) : null;
    return el !== null && !el.closest("[data-closed]");
  };
  for (const detail of events) if (stays(detail.node)) window.dispatchEvent(new CustomEvent("mw:unheard", { detail }));
  const left = events.filter((e) => !(e.back && stays(e.node)));
  // A form in a window that is not open any more took its text with it.
  if (left.length || texts.length || !forms.every(stays)) sayLost([...left.map((e) => e.text), ...texts]);
}

function sayLost(texts: string[]) {
  if (lostToast) toast.close(lostToast);
  lostToast = toast.add({ title: t("not_through"), description: [...new Set(texts.filter(Boolean))].join("\n") || undefined, type: "warning", timeout: 0 });
}

const isSecret = (node: string) => store.get(node)?.props.kind === "password";

// The text of an event, when it is one that was typed for all to see.
function textOf({ node, payload }: Record<string, unknown>): string {
  const from = store.get(String(node));
  if (from?.type === "Chat") return String((payload as { text?: unknown } | null)?.text ?? "");
  const plain = (from?.type === "Textarea" || from?.type === "Input") && !isSecret(String(node));
  return plain && typeof payload === "string" ? payload : "";
}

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
    if (queue.length && overtaken(queue[queue.length - 1], msg)) queue.pop();
    queue.push(msg);
  }
}

export function emit(node: string, name: string, payload: unknown = null) {
  send({ type: "event", node, name, payload, visit: spokenOn() });
}
if (typeof window !== "undefined") (window as unknown as { __mwEmit?: typeof emit }).__mwEmit = emit;

export function answer(request: string, payload: unknown) {
  send({ type: "answer", request, payload });
}

// ------------------------------------------------------------ events heard
//
// A component may wait to hear that the session is done with an event it
// sent: the handler has run, or there was none, and the page is drawn.
// Such an event goes with a tag, and the session says the tag back. A
// session that says nothing, its connection gone or the page the event was
// for left behind, is not waited for longer than this. It is long, so that
// a handler that takes its time is waited for.
const HEARD_WITHIN = 30000;
const unheard = new Map<string, (through: boolean) => void>();
let tagged = 0;

export async function emitHeard(node: string, name: string, payload: unknown = null): Promise<void> {
  await emitAsked(node, name, payload);
}

// The same, and whether the page as it is now is the last word on it. It is
// not when the handler raised, when it left work behind that may still
// store something, or when the session is not waited for any longer.
export function emitAsked(node: string, name: string, payload: unknown = null): Promise<boolean> {
  const tag = String(++tagged);
  send({ type: "event", node, name, payload, tag, visit: spokenOn() });
  return new Promise((resolve) => {
    const done = (through: boolean) => {
      if (!unheard.delete(tag)) return;
      globalThis.clearTimeout(timer);
      resolve(through);
    };
    const timer = globalThis.setTimeout(() => done(false), HEARD_WITHIN);
    unheard.set(tag, done);
  });
}

// Another session: what was sent to the one before is heard by nobody.
function forgetHeard() {
  for (const done of Array.from(unheard.values())) done(false);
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
export function navigate(path: string, byButton = false) {
  asked += 1;
  popping = byButton ? asked : null;
  if (byButton) window.dispatchEvent(new CustomEvent("mw:popped"));
  const [bare, hash] = path.split("#", 2);
  pendingHash = hash || null;
  send({ type: "navigate", path: bare, asked });
}

// What a word of the session's on where the tab is comes to: whether the
// browser's own buttons are further on, and whether it answers the last of
// them.
function answered(args: Record<string, unknown>): { further: boolean; back: boolean } {
  const back = popping !== null && args.asked === popping;
  if (back) popping = null;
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
        forgetHeard();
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
        closedForGood = true;
        endReason = m.message;
        setStatus("closed");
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
      window.location.assign(safeUrl(String(args.to ?? "/")));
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
    case "unheard": {
      const said: Lost = { node: String(args.node), name: String(args.event), payload: args.payload, ended: false, text: textOf(args) };
      window.dispatchEvent(new CustomEvent("mw:unheard", { detail: said }));
      if (!said.back && said.text) toast.add({ title: t("not_sent"), description: said.text, type: "warning", timeout: 0 });
      break;
    }
    case "moved":
      window.dispatchEvent(new CustomEvent("mw:moved", { detail: { node: String(args.node) } }));
      break;
    case "heard":
      unheard.get(String(args.tag))?.(args.through !== false);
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
      heardAt = performance.now();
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
      // Another tab took this session over.
      closedForGood = true;
      endReason = t("other_tab");
      setStatus("closed");
      return;
    }
    setStatus("reconnecting");
    const delay = Math.min(10000, 500 * 2 ** retry);
    retry += 1;
    window.setTimeout(connect, delay);
  };
}
