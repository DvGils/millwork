---
title: Navigation
order: 2
description: Links and s.navigate, headings, the history, and navigation in the header and sidebar.
related: /components/layout, /pages/error-pages
---

# Navigation
<!-- keywords: redirect, router, go to a page, switch page, history, menu, links -->

A `ui.Link` whose `href` is a path inside the app navigates over the
session. Nothing reloads, the tab's history gets an entry, and the back
button works. From a handler, `s.navigate(path)` does the same. A
`#heading` on the path scrolls to that heading once the page is up, which
is how this manual's search opens a section. Without one, the page opens
at the top, and the back button returns to where the reader was. A link
to `#heading` and nothing else scrolls to that heading of the page it is
on.

```python live
def example(s):
    return ui.Row(
        ui.Button("Open the Charts page", on_click=lambda s, _: s.navigate("/components/charts")),
        ui.Link(label="or follow a link", href="/components/charts#stat"),
        ui.Text(f"You are at {s.path}", variant="muted"),
        gap=4,
        wrap=True,
    )
```

A link to another site is an ordinary link. Give it `target="_blank"` to
open a new tab. A link inside `ui.Markdown` behaves the same way. A path
of the app opens on the session, anything else opens a new tab.

A path that `app.route` or `app.mount` serves is no page, so the browser
asks for it itself, as it does when the address is typed. What a route
sends as an attachment is saved, and the page stays where it is. Anything
else the browser shows in place of the page, and the back button returns
to it. `s.navigate` to such a path does the same.

## In the header and the sidebar

`ui.Header(links=[...])` puts links in the app bar, and `ui.Sidebar` holds
a longer list. A `ui.Link` in a sidebar is drawn as a row to press, with
its `icon` in front, a `badge` such as a count at its end, and the one
marked `active=True` set apart, so the list needs no classes of its own.
`ui.SidebarGroup` folds a set of links
under a label. This manual's sidebar is a `Sidebar` of such groups. The
[Layout](/components/layout) page shows them all.

On a narrow screen the header's links do not fit beside the title. A
button at the left of the header opens them in a panel, with the page's
sidebar below them when it has one. The panel closes when a link in it
is pressed and when the page behind it changes. A sidebar with
`collapsible="none"` stays on the page at every width, so the button
then opens the links alone.

## What travels with the session

The session's state, its files, its identity and its tasks stay as the
tab moves around the app, so a value one page set is there for the next.
A page that should forget something on the way out does so in its `close`
hook, which [Sessions](/pages/sessions) describes.
