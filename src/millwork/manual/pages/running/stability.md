---
title: What stays the same
order: 4
description: What an app can build on from one release to the next, and how a change to it is announced.
related: /running/development, /testing
---

# What stays the same
<!-- keywords: stability, public api, semantic versioning, semver, breaking changes, compatibility, upgrade, supported versions -->

From 1.0 on, an app written for one release of millwork runs on the next.
That holds for what this manual shows and what `millwork reference` lists. It
is the components with their props, what handlers get, the calls on the
session, the app, a task, a chat and a test's page, the settings of the
theme, and what a custom component is given.

## When something does change
<!-- keywords: major release, minor release, patch release, changelog -->

A change to any of that comes in a minor release, such as 1.1, and never
in a patch, such as 1.0.1. The old spelling keeps working for at least
one minor release and warns, as [Development](/running/development#deprecations)
shows. The [changelog](https://github.com/DvGils/millwork/blob/main/CHANGELOG.md)
lists it under "Breaking changes" and says what to write instead.

A fix for a security problem is the exception. It may take effect at
once, and the changelog says so.

## What may change in any release
<!-- keywords: private, internal, html, css classes, selectors, wire protocol -->

- **The HTML of the page**, its elements, class names and `data-`
  attributes. A browser test that finds a button by its role and its words
  keeps working, and one that goes through [TestApp](/testing) does not
  depend on the HTML at all.
- **What the browser and the server say to each other**, the names of the
  cookies, and the addresses under `/_mw/`. Two of those stay, the health
  check at `/_mw/health` and the address a sign-in provider sends people
  back to.
- **How a component looks**, in small ways such as its spacing or the
  shade of a default color. A theme's own tokens are left as they are.
- **A name that neither this manual nor the reference mentions**, also when
  it has no underscore.

## Versions of Python

millwork runs on Python 3.12 and every release after it. The tests run on
all of them on Linux, and on the oldest and the newest on Windows and
macOS. They also run with the oldest version of each package that
millwork accepts.

## Browsers
<!-- keywords: supported browsers, chrome, edge, firefox, safari, ios, android, internet explorer -->

Pages are made for the current versions of Chrome, Edge, Firefox and Safari,
on a computer, a tablet and a phone. millwork's own tests run in a Chromium
browser, which is what Chrome and Edge are built on.
