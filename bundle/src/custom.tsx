// An app's custom component: JSX fetched as text, compiled once per source
// however many of it a page holds, rendered as a real component with `props`,
// `emit` and `children` as React props, so its own state survives a server
// push. The compiler, sucrase, is a lazy chunk: pages without custom
// components never load it. What it makes runs as a script of the page, by
// the nonce that the page's policy lets scripts in by, so no page has to
// allow `eval`.

import { mw } from "./lib";
import * as React from "react";
import { useCallback, useContext, useEffect, useLayoutEffect, useMemo, useState, type ComponentType, type ReactNode } from "react";
import type { Node } from "./store";
import { imports } from "./imports";
import { missingIcons } from "./icons";
import { coming } from "./pointing";
import { fileUrl, request } from "./ws";
import { ensureTailwindRuntime } from "./tailwind-runtime";
import { ChatContext, type ChatApi } from "./chat-context";

type Compiled = ComponentType<{
  props: Record<string, unknown>;
  emit: (name: string, payload?: unknown) => Promise<void>;
  request: (name: string, payload?: unknown) => Promise<unknown>;
  fileUrl: (id: string) => Promise<string>;
  chat?: ChatApi;
  children?: ReactNode;
}>;

const sources = new Map<string, Promise<string>>();
// The compiling of each component, under way or done, with the source it is
// of: a hundred rows that mount together wait for the one compiling.
const compiling = new Map<string, { code: string; made: Promise<Compiled> }>();
// What has been compiled, for a mount that can draw at once.
const compiled = new Map<string, Compiled>();
let version = 0;

// The content version of each component, from the boot and then from every
// session message: in the source URL, so the browser keeps a version for good
// and a changed component is fetched under a new URL without a reload.
function versions(): Record<string, string> {
  const w = window as unknown as { __mw?: { components?: Record<string, string> } };
  w.__mw ??= {};
  w.__mw.components ??= {};
  return w.__mw.components;
}

// Called with the versions a new session reports; a component whose version
// moved (a deploy while the tab was open) is loaded afresh on its next mount.
export function syncVersions(next: Record<string, string>) {
  const current = versions();
  const changed = Object.keys(next).filter((name) => current[name] !== undefined && current[name] !== next[name]);
  Object.assign(current, next);
  for (const name of changed) {
    invalidate(name);
    window.dispatchEvent(new CustomEvent("mw:reload-component", { detail: { name } }));
  }
}

function load(name: string): Promise<string> {
  const key = `${version}:${name}`;
  let p = sources.get(key);
  if (!p) {
    const v = versions()[name];
    const url = `${mw("/components/")}${encodeURIComponent(name)}.jsx${v ? `?v=${encodeURIComponent(v)}` : ""}`;
    p = fetch(url, { cache: v ? "default" : "no-cache" }).then((r) => {
      if (!r.ok) throw new Error(`custom component ${name}: HTTP ${r.status}`);
      return r.text();
    });
    // A failed fetch is not remembered: the next mount tries again.
    p.catch(() => sources.delete(key));
    sources.set(key, p);
  }
  return p;
}

// Called for the dev loop's reload_component command, or for every component when no name is given.
export function invalidate(name?: string, newVersion?: string) {
  if (name !== undefined && newVersion) versions()[name] = newVersion;
  if (name === undefined) {
    version += 1;
    sources.clear();
    compiling.clear();
    compiled.clear();
    return;
  }
  // Only this component's entries go; the others keep their keys and their mounts.
  for (const held of [sources, compiling, compiled]) {
    for (const key of [...held.keys()]) if (key.endsWith(`:${name}`)) held.delete(key);
  }
}

// `asked` is the fetch the source came from. A source that was asked for
// before the component changed is compiled for the mount that asked, and
// kept for no other.
function compile(name: string, code: string, asked: Promise<string>): Promise<Compiled> {
  const key = `${version}:${name}`;
  const hit = compiling.get(key);
  if (hit && hit.code === code) return hit.made;
  const made = build(name, code);
  if (sources.get(key) !== asked) return made;
  const entry = { code, made };
  compiling.set(key, entry);
  // Kept for the mounts to come, unless the source moved on meanwhile. A
  // compiling that failed is not remembered: the next mount tries again.
  made.then(
    (component) => {
      if (compiling.get(key) === entry) compiled.set(key, component);
    },
    () => {
      if (compiling.get(key) === entry) compiling.delete(key);
    },
  );
  return made;
}

type Body = (react: typeof React, require: (from: string) => unknown, exports: Record<string, unknown>) => void;

// The inline scripts of the page carry the nonce, in a property that only a
// script of the page can read.
const nonce = () => document.querySelector<HTMLScriptElement>("script[nonce]")?.nonce ?? "";

// Run compiled code and give what it exports. A script that is put in the
// page runs there and then, and hands its code over as a function.
function run(name: string, js: string): Record<string, unknown> {
  const page = window as unknown as { __mwDefine?: (body: Body) => void };
  let body: Body | undefined;
  let mistake = "";
  // A mistake in the syntax is no exception here. The page is told of it.
  const told = (e: ErrorEvent) => {
    const said = e.message.replace(/^.*?(?=SyntaxError)/, "").replace(/Failed to execute '\w+' on '\w+': /, "");
    mistake = e.lineno ? `${said} (line ${e.lineno})` : said;
  };
  const script = document.createElement("script");
  script.nonce = nonce();
  // On one line with the code's first, so that the lines of a mistake are
  // those of the file. What fails as it runs is shown under the file's name.
  script.textContent = `__mwDefine(function (React, require, exports) {${js}\n});\n//# sourceURL=components/${encodeURIComponent(name)}.jsx`;
  page.__mwDefine = (made) => (body = made);
  window.addEventListener("error", told);
  try {
    document.head.append(script);
  } finally {
    script.remove();
    window.removeEventListener("error", told);
    delete page.__mwDefine;
  }
  if (!body) throw new Error(mistake || "the browser did not run it, and its console says why");
  const made: Record<string, unknown> = {};
  const require = (from: string) => {
    if (!Object.hasOwn(imports, from)) throw new Error(`it imports ${from}, which is none of the modules it can import`);
    return imports[from];
  };
  body(React, require, made);
  return made;
}

// What React can draw: a function or a class, or what `memo` and
// `forwardRef` make of one. An element is something drawn already.
function isComponent(made: unknown): made is Compiled {
  if (typeof made === "function") return true;
  return typeof made === "object" && made !== null && "$$typeof" in made && !React.isValidElement(made);
}

// Whatever is wrong with it is said with the component's name.
async function build(name: string, code: string): Promise<Compiled> {
  try {
    const missing = missingIcons(code);
    if (missing.length) {
      throw new Error(
        `it imports ${missing.join(", ")} from lucide-react, which the bundle does not carry. ` +
          "The icons it has are the ones in millwork.ICONS. Any other icon can be an SVG of your own.",
      );
    }
    const { transform } = await import("sucrase");
    const { code: js } = transform(code, { transforms: ["jsx", "typescript", "imports"], production: true });
    // The compiler asks for strict mode, in which a name that was never
    // declared stops a component that otherwise runs.
    const made = run(name, js.replace(/^"use strict";/, ""));
    if (!isComponent(made.default)) throw new Error("it has no component as its default export");
    return made.default;
  } catch (e) {
    throw new Error(`custom component ${name}: ${e instanceof Error ? e.message : String(e)}`, { cause: e });
  }
}

export function CustomComponent({
  node,
  props,
  emit,
  children,
}: {
  node: Node;
  props: Record<string, unknown>;
  emit: (name: string, payload?: unknown) => Promise<void>;
  children: ReactNode;
}) {
  // One that is compiled already is drawn at once: a row added to a list, or
  // a page come back to, shows no empty place first.
  const [Comp, setComp] = useState<Compiled | null>(() => compiled.get(`${version}:${node.type}`) ?? null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const onReload = (e: Event) => {
      const which = (e as CustomEvent<{ name?: string }>).detail?.name;
      if (!which || which === node.type) setTick((t) => t + 1);
    };
    window.addEventListener("mw:reload-component", onReload);
    return () => window.removeEventListener("mw:reload-component", onReload);
  }, [node.type]);

  useEffect(() => {
    let alive = true;
    setError(null);
    void ensureTailwindRuntime();
    const asked = load(node.type);
    asked
      .then((src) => compile(node.type, src, asked))
      .then((c) => alive && setComp(() => c))
      .catch((e: Error) => alive && setError(e.message));
    return () => {
      alive = false;
    };
  }, [node.type, tick]);

  // Taken back in the same step that puts what it draws on the page.
  const drawsNothing = !Comp && !error;
  useLayoutEffect(() => {
    if (!drawsNothing) return;
    coming.add(node.id);
    return () => void coming.delete(node.id);
  }, [node.id, drawsNothing]);

  // `cls` and `hidden` are the wrapper's, as for any component; the
  // component gets the props the app gave it.
  const { cls, hidden: _hidden, ...own } = props as { cls?: unknown; hidden?: unknown } & Record<string, unknown>;
  const stable = useMemo(() => ({ ...own }), [props]); // eslint-disable-line react-hooks/exhaustive-deps
  // A custom component asks its own handlers (`on_<name>` on the Python side) and
  // fetches session files the same way the catalogue does.
  const ask = useCallback((name: string, payload?: unknown) => request(node.id, name, payload ?? null), [node.id]);
  // Inside a chat's composer the component may upload and send; elsewhere there is no chat.
  const chat = useContext(ChatContext);

  if (error) return <div className="text-destructive text-sm">{error}</div>;
  if (!Comp) return null;
  const rendered = (
    <Comp props={stable} emit={emit} request={ask} fileUrl={fileUrl} chat={chat ?? undefined}>
      {children}
    </Comp>
  );
  return typeof cls === "string" && cls ? <div className={cls}>{rendered}</div> : rendered;
}
