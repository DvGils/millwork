import { describe, expect, it } from "vitest";
import { OwnedText } from "../owned";

// A field with the keyboard in it, and what was typed and told.
function field(held = "", ...told: string[]) {
  const f = new OwnedText(held);
  f.enters();
  const mine = told.map((text) => {
    f.types();
    return f.says(text);
  });
  return { f, mine };
}

describe("a text the server owns", () => {
  it("does not go back to what was typed before", () => {
    const { f } = field("", "a", "ab");
    f.types();
    expect(f.hears("a")).toBe(false);
    expect(f.hears("ab")).toBe(false);
  });

  it("shows what the server made of what was typed last", () => {
    const { f, mine } = field("", " ab");
    expect(f.hears("AB")).toBe(true);
    expect(f.answered(mine[0], true)).toBe(false);
    expect(field("", "4006381333931").f.hears("")).toBe(false);
    const emptied = field("x", "x,");
    expect(emptied.f.hears("")).toBe(true);
  });

  it("keeps someone else's value for when the person is done", () => {
    const { f, mine } = field("ten", "twen");
    f.hears("twen");
    f.answered(mine[0], true);
    expect(f.hears("nine")).toBe(false);
    // The person goes on, and that is what counts.
    f.types();
    const more = f.says("twenty");
    expect(f.hears("twenty")).toBe(false);
    f.answered(more, true);
    f.hears("nine");
    // Or leaves, and sees what there is.
    expect(f.leaves(false)).toBe(true);
    expect(f.held).toBe("nine");
  });

  it("takes any value while nobody is writing", () => {
    const f = new OwnedText("a");
    expect(f.hears("b")).toBe(true);
    f.enters();
    expect(f.hears("c")).toBe(true);
    f.types();
    expect(f.hears("d")).toBe(false);
    // The text went off with Enter, and the handler empties the field.
    f.sent();
    expect(f.hears("")).toBe(true);
  });

  it("does not let go of what was not told yet", () => {
    const { f } = field("ten");
    f.types();
    expect(f.hears("nine")).toBe(false);
    expect(f.leaves(false)).toBe(false);
    expect(f.unsaid).toBe(true);
    const mine = f.says("2");
    expect(f.hears("2")).toBe(false);
    expect(f.answered(mine, true)).toBe(true);
    expect(f.held).toBe("2");
  });

  it("keeps a text that is about to be told, also when the keyboard has left", () => {
    const { f } = field("ten");
    f.types(true);
    expect(f.leaves(false)).toBe(false);
    expect(f.hears("nine")).toBe(false);
    const mine = f.says("two");
    expect(f.hears("two")).toBe(false);
    expect(f.answered(mine, true)).toBe(true);
    expect(f.held).toBe("two");
    // One that is told to nobody makes way.
    const own = field("ten").f;
    own.types();
    own.leaves(false);
    expect(own.hears("nine")).toBe(true);
  });

  it("goes by the server once the keyboard has left, when it had its say", () => {
    const refused = field("5", "50");
    expect(refused.f.leaves(false)).toBe(false);
    expect(refused.f.answered(refused.mine[0], true)).toBe(true);
    // Not when the handler raised.
    const raised = field("5", "50");
    raised.f.leaves(false);
    expect(raised.f.answered(raised.mine[0], false)).toBe(false);
  });

  it("is still being written in when the window comes back", () => {
    const { f, mine } = field("ten", "twen");
    f.hears("twen");
    f.answered(mine[0], true);
    expect(f.leaves(true)).toBe(false);
    f.enters();
    expect(f.hears("nine")).toBe(false);
  });
});
