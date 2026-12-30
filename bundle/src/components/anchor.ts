import type { MouseEvent } from "react";
import { createContext } from "react";
import { navigate } from "../ws";
import { hasSession, isInternalPath, safeUrl } from "../lib";

// What makes an element a link to `href`: a page of the app is opened on the
// session, without a reload, unless the click asks for a new tab or window.
// Anything else is the browser's own business.
export function anchorProps(href: unknown, target: unknown) {
  const blank = target === "_blank";
  const internal = isInternalPath(href) && !blank && hasSession();
  return {
    href: safeUrl(href),
    target: blank ? "_blank" : undefined,
    rel: blank ? "noreferrer" : undefined,
    onClick: internal
      ? (e: MouseEvent) => {
          if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
          e.preventDefault();
          navigate(href as string);
        }
      : undefined,
  };
}

// For a link that a text or a value holds: one to a page of the app opens it on the session, as `ui.Link` does,
// and a link to a heading stays on the page. A link to anywhere else opens
// a new tab.
// `served` is one the app serves itself, a file say, which is no page.
export function linkProps(href: unknown, served = false) {
  const stays = (isInternalPath(href) && !served) || (typeof href === "string" && href.startsWith("#"));
  return anchorProps(href, stays ? undefined : "_blank");
}

// True for what a Sidebar holds, where a link is a place to go and looks it.
export const InSidebar = createContext(false);

// What a page with a sidebar and a header on it have to say to each other
// for the narrow screen, where the sidebar is a panel and the header has the
// button that opens it. A header can sit in the page's header slot or among
// its children, and can be hidden, so it says for itself that it is there.
export interface PageNav {
  // Whether the sidebar is a panel on a narrow screen. One that never folds
  // away is not, and the header then opens a panel of its own.
  panel: boolean;
  open: boolean;
  toggle: () => void;
  // The header's links, for the panel to list, or null when no header shows
  // a button and the page has to give one itself.
  announce: (links: string[] | null) => void;
}
export const PageNavContext = createContext<PageNav | null>(null);
