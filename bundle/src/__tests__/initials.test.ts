import { describe, expect, it } from "vitest";
import { initials } from "../components/header";

describe("the initials of a person without a picture", () => {
  it("takes the first letter of the first two words", () => {
    expect(initials("Ada Lovelace")).toBe("AL");
    expect(initials("ada")).toBe("A");
    expect(initials("Grace Brewster Hopper")).toBe("GB");
  });
  it("passes over what is no letter or digit", () => {
    expect(initials("Kai (kitchen)")).toBe("KK");
    expect(initials("— 'Zoë' & 7up")).toBe("Z7");
    expect(initials("  ")).toBe("");
  });
});
