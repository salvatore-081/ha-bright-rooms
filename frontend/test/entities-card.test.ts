import { describe, expect, it } from "vitest";
import { shortNames } from "../src/components/br-entities-card";

describe("shortNames", () => {
  it("drops the words every name starts with", () => {
    expect(
      shortNames(["Desk sensor Range 1", "Desk sensor Absence delay", "Desk sensor sensitivity"]),
    ).toEqual(["Range 1", "Absence delay", "Sensitivity"]);
  });

  it("keeps names whole when nothing would remain", () => {
    expect(shortNames(["Desk", "Desk delay"])).toEqual(["Desk", "Desk delay"]);
    expect(shortNames(["Hall delay", "Desk delay"])).toEqual(["Hall delay", "Desk delay"]);
  });
});
