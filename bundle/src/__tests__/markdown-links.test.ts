import { beforeEach, describe, expect, it, vi } from "vitest";

const navigated: string[] = [];
vi.mock("../ws", () => ({ navigate: (p: string) => navigated.push(p) }));
vi.mock("../lib", async (orig) => ({ ...(await orig<typeof import("../lib")>()), hasSession: () => true }));

beforeEach(() => {
  (globalThis as any).window = { __mw: { base: "/manual" } };
  navigated.length = 0;
});

describe("markdown links under a path prefix", () => {
  it("maps an app path once and opens it on the session", async () => {
    const { transformUrl } = await import("../components/markdown");
    const { linkProps } = await import("../components/anchor");
    expect(transformUrl("/pages/foo", "a")).toBe("/pages/foo");
    expect(transformUrl("/public/pic.png", "img")).toBe("/manual/public/pic.png");
    const props = linkProps("/pages/foo");
    expect(props.href).toBe("/manual/pages/foo");
    expect(props.target).toBeUndefined();
    props.onClick!({ button: 0, preventDefault() {} } as any);
    expect(navigated).toEqual(["/pages/foo"]);
  });

  it("keeps a heading link on the page and sends the rest to a new tab", async () => {
    const { linkProps } = await import("../components/anchor");
    expect(linkProps("#stat")).toMatchObject({ href: "#stat", target: undefined });
    expect(linkProps("https://example.org")).toMatchObject({ href: "https://example.org", target: "_blank" });
    expect(linkProps("mailto:a@b.c").target).toBe("_blank");
    expect(linkProps("javascript:alert(1)").href).toBe("about:blank");
  });
});

describe("which pictures a text may draw", () => {
  beforeEach(() => {
    const location = { href: "https://app.example/manual/page", origin: "https://app.example" };
    (globalThis as any).window = { __mw: { base: "/manual" }, location };
  });

  it("draws every picture unless it is told to keep to the app's own", async () => {
    const { pictureShown, transformUrl } = await import("../components/markdown");
    const theirs = transformUrl("https://pictures.example/p.png?d=what+the+model+read", "img");
    expect(pictureShown(theirs, undefined)).toBe(true);
    expect(pictureShown(theirs, "all")).toBe(true);
    expect(pictureShown(theirs, "own")).toBe(false);
    expect(pictureShown(theirs, "none")).toBe(false);
  });

  it("takes for the app's own what is under its origin or in the page already", async () => {
    const { pictureShown, transformUrl } = await import("../components/markdown");
    const own = ["/public/chart.png", "chart.png", "https://app.example/public/chart.png", "HTTPS://APP.EXAMPLE/x.png", "blob:https://app.example/1f", "data:image/png;base64,AAAA"];
    for (const src of own) expect([src, pictureShown(transformUrl(src, "img"), "own")]).toEqual([src, true]);
    const theirs = [
      "https://pictures.example/p.png",
      "http://app.example/p.png",
      "https://app.example.evil.example/p.png",
      "https://app.example@evil.example/p.png",
      "https://app.example:8443/p.png",
      "//evil.example/p.png",
      "/\\evil.example/p.png",
      "javascript:alert(1)",
      "data:text/html,<p>",
    ];
    for (const src of theirs) expect([src, pictureShown(transformUrl(src, "img"), "own")]).toEqual([src, false]);
    // No picture at all is drawn where none is asked for, the app's own included.
    for (const src of own) expect(pictureShown(transformUrl(src, "img"), "none")).toBe(false);
    expect(pictureShown(undefined, "all")).toBe(false);
  });
});

