---
title: Hosting checklist
order: 2
description: The checklist for any host, systemd and container examples, replicas, and the page's security headers.
related: /running/deployment, /running/app-options, /components/custom
---

# Hosting checklist
<!-- keywords: production, security, https, tls, websocket proxy, load balancer -->

Any host that runs one process and routes HTTPS to it can serve a
millwork app. It provides:

- TLS at the proxy or the platform's edge, with the websocket upgrade
  passed through.
- `--proxied`, and a listener only the proxy can reach, whether a unix
  socket, a loopback port or the container's network.
- `/_mw/health` as the readiness probe. As a liveness probe it would
  restart a slow start, so that one gets a generous threshold.
- A files directory with room, named with `Files(...)`, when uploads are
  larger than the temporary directory should hold.
- The `secret` and the provider's credentials from the environment or the
  platform's secret store. An app without sign-in that identifies its
  visitors wants a secret too, or every browser is a new visitor after a
  restart.
- `keep_alive=True` when the host stops an idle container, since
  platforms differ on whether an open websocket counts as activity and
  the health pings count everywhere.
- A path prefix per app, or a hostname per app, when several share a
  host.

The proxy has no need to compress millwork's own files. millwork sends
its scripts and stylesheet gzipped to a browser that takes gzip, which
is a third of their size, and it compresses each once. Pages are sent as
they are, since a page is small and holds what belongs to one visitor.
So are the files of `public/`, which a proxy may compress.

The millwork parts of a service definition are the command line. Under
systemd, with the socket in the unit's runtime directory and the files in
its state directory:

```ini
RuntimeDirectory=millwork
StateDirectory=millwork/sales
ExecStart=/srv/apps/sales/.venv/bin/millwork run app.py --uds /run/millwork/sales.sock --root-path /sales
```

In a container, behind the platform's router:

```dockerfile
CMD ["/app/.venv/bin/millwork", "run", "app.py", "--host", "0.0.0.0", "--port", "8000", "--proxied"]
```

## More than one replica
<!-- keywords: scale, scaling, horizontal, replicas, workers, sticky sessions, kubernetes -->

HTTP is stateless and the socket is the session. Identity comes from the
cookie, and everything a session owns, its state, its files and its tasks,
travels over the socket to the process that holds it. Replicas need no
sticky routing and no shared storage. When a replica goes away, its
sessions go with it, and their tabs start fresh sessions elsewhere, as
they would on a reload. The cookie is valid on every replica that has the
same `secret`, and so is the one that names a [visitor](/pages/visitors).

A connection that drops for a moment is where sticky routing helps. The
session waits for its tab, for as long as `session_grace` says, on the
replica that holds it. A router that sends the returning tab to any
replica reaches that one by chance, one time in three with three
replicas. On another replica the tab starts a fresh session, and what was
typed, a running task and uploaded files stay behind with the old one
until it ends.

Cookie affinity in the load balancer settles this, with nothing changed
in the app. The socket's handshake carries the browser's cookies like any
request, so a balancer that pins a browser to a replica with a cookie of
its own brings a returning tab back to its session. Check that the
balancer picks another replica when the one a cookie names is gone.
Affinity pins a browser, so all of its tabs are on one replica.

Replicas serve the same version. A page names the files of its own
version, so while two versions run side by side a browser has to get its
page, its files and its socket from one of them. A new version takes the
old one's place in one go, or a browser is kept on one replica until the
old ones are gone.

## The page's security headers
<!-- keywords: csp, content security policy, iframe, embed -->

Every page carries a Content Security Policy. Scripts come from the app's
origin with a nonce, connections go to the app's origin, images and media
may come from anywhere over HTTPS, and no other site may frame the page.
Stylesheets and fonts come from the app's origin, and from a font
service when the theme names one.
Inside that policy, the text of a chat's reply draws only the app's own
pictures unless the chat has `images="all"`, and
`ui.Markdown(images="own")` does the same for other text.
No page allows `eval`, and a custom component runs without it. One that
needs a library loads it
[from `public/`](/components/custom#a-library-from-public).
`App(csp=None)` drops the header, and a string of your own
replaces it, with `{scripts}` marking where millwork puts the script
sources, the page's nonce among them. `mw.DEFAULT_CSP` is the string
millwork uses, for an app that wants to change one thing in it. Such a string has to let in a font service of the theme
itself, or carry `{styles}` and `{fonts}` where millwork is to name it.
