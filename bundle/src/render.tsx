// Rendering a node: look its type up in the registry and render it as a real
// React component, so its hooks are its own. A node with `hidden` is rendered
// but not shown, keeping its client state. Unknown types resolve to the app's
// custom components. An error inside one node shows that node's id, never a
// blank page.

import { Component as ReactComponent, memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, type ReactNode } from "react";
import { useNode, usePageOf, useResetEpoch, type Node } from "./store";
import { usePushedTheme } from "./theme";
import { emit as wsEmit, emitHeard } from "./ws";
import { registry } from "./components";
import { CustomComponent } from "./custom";
import { ensureTailwindRuntime } from "./tailwind-runtime";
import { HiddenAbove, useHiddenAbove } from "./veil";

export interface RenderProps {
  node: Node;
  props: Record<string, unknown>;
  children: ReactNode;
  emit: (name: string, payload?: unknown) => void;
}

export type Renderer = (p: RenderProps) => ReactNode;

// The questions of a page, which the session puts under its root whatever that
// is. They are drawn beside it, since a table or a chat draws nothing it is
// given to hold.
const isQuestion = (under: string) => (id: string) => id.startsWith(`${under}/@ask:`);
export function Questions({ root }: { root: string }) {
  const node = useNode(root);
  return node?.children.filter(isQuestion(root)).map((id) => <Render key={id} id={id} />) ?? null;
}
function withoutQuestions(node: Node): Node {
  const asks = isQuestion(node.id);
  return node.children.some(asks) ? { ...node, children: node.children.filter((id) => !asks(id)) } : node;
}

export const Render = memo(function Render({ id }: { id: string }) {
  const whole = useNode(id);
  const node = useMemo(() => whole && withoutQuestions(whole), [whole]);
  const epoch = useResetEpoch(id);
  usePushedTheme();
  // A part of the page body is drawn anew on another page, though it has
  // the id of one that was here: a form does not carry what was typed into
  // it from one page to the next.
  const page = usePageOf(id);
  // A reset draws the node anew, and the keyboard would be nowhere after it
  // when it was in the node. So where it was is noted as the reset comes in,
  // while the old elements are still there, and it is put back in that
  // place among the new ones: a field that is reset on Enter takes the next
  // entry. The place is the element's number among those of its own kind,
  // the second input or the first button, since a reset changes what else
  // is there: a field that is emptied loses its clear button.
  const wrapper = useRef<HTMLDivElement>(null);
  const above = useHiddenAbove();
  const drawn = useRef(epoch);
  const keyboard = useRef<{ kind: string; at: number } | null>(null);
  if (drawn.current !== epoch) {
    drawn.current = epoch;
    const inside = wrapper.current;
    const active = document.activeElement;
    keyboard.current =
      inside && active && inside.contains(active)
        ? { kind: active.tagName, at: Array.from(inside.getElementsByTagName(active.tagName)).indexOf(active) }
        : null;
  }
  useLayoutEffect(() => {
    const was = keyboard.current;
    keyboard.current = null;
    if (!was) return;
    const again = wrapper.current?.getElementsByTagName(was.kind)[was.at];
    if (again instanceof HTMLElement) again.focus();
  }, [epoch]);
  if (!node) return null;
  // The wrapper is always there, so flipping `hidden` never remounts the subtree:
  // `display: contents` keeps it out of the layout while shown.
  const hidden = Boolean(node.props.hidden);
  return (
    <div ref={wrapper} data-node={id} style={{ display: hidden ? "none" : "contents" }}>
      <HiddenAbove.Provider value={above || hidden}>
        <Boundary key={`${node.type}:${epoch}:${page}`} id={id}>
          <NodeComponent node={node} />
        </Boundary>
      </HiddenAbove.Provider>
    </div>
  );
});

function NodeComponent({ node }: { node: Node }) {
  const Renderer = registry[node.type];
  // The same function at every drawing, so a component that hands it on to
  // parts of itself that are drawn only when what they get changes does
  // not draw them all again each time.
  const id = node.id;
  const emit = useCallback((name: string, payload: unknown = null) => wsEmit(id, name, payload), [id]);
  // A component of the app's own gets a promise with it, of the session
  // being done with the event.
  const said = useCallback((name: string, payload: unknown = null) => emitHeard(id, name, payload), [id]);
  const children = node.children.map((cid) => <Render key={cid} id={cid} />);
  const cls = node.props.cls;
  useEffect(() => {
    if (typeof cls === "string" && cls) void ensureTailwindRuntime();
  }, [cls]);
  if (!Renderer) {
    return (
      <CustomComponent node={node} props={node.props} emit={said}>
        {children}
      </CustomComponent>
    );
  }
  return <Renderer node={node} props={node.props} emit={emit}>{children}</Renderer>;
}

export class Boundary extends ReactComponent<{ id: string; children: ReactNode }, { error: string | null }> {
  state = { error: null as string | null };

  static getDerivedStateFromError(error: Error) {
    return { error: error.message };
  }

  componentDidUpdate(prev: { id: string; children: ReactNode }) {
    if (prev.children !== this.props.children && this.state.error) this.setState({ error: null });
  }

  render() {
    if (this.state.error) {
      return (
        <div className="rounded-md border border-destructive/50 bg-destructive/5 p-2 text-xs text-destructive">
          {this.props.id}: {this.state.error}
        </div>
      );
    }
    return this.props.children;
  }
}

// A slot prop ({"$node": id}) rendered in place.
export function Slot({ value }: { value: unknown }) {
  if (value && typeof value === "object" && "$node" in (value as object)) {
    return <Render id={(value as { $node: string }).$node} />;
  }
  return null;
}

export function isSlot(value: unknown): boolean {
  return !!value && typeof value === "object" && "$node" in (value as object);
}
