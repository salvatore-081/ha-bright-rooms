import { describe, expect, it } from "vitest";
import {
  ROOM_GROUPS,
  cleanData,
  fieldApplies,
  formCallbacks,
  groupFields,
  humanize,
  localizeSelects,
  nestErrors,
  visibleFields,
  zoneFormGroups,
} from "../src/form";
import { localizer } from "../src/localize";
import { parseContribution } from "../src/panel/br-room-editor";
import type { FormField } from "../src/types";

const field = (name: string): FormField => ({ name, selector: { number: {} } });

describe("form callbacks", () => {
  const cb = formCallbacks(localizer("it"));

  it("translates labels, helpers and errors", () => {
    expect(cb.computeLabel(field("dark_below"))).toBe("Buio sotto");
    // Help comes from the translations (help.ts).
    expect(cb.computeHelper(field("dark_below"))).toBeUndefined();
    expect(
      formCallbacks(localizer("it"), { dark_below: "Aiuto" }).computeHelper(field("dark_below")),
    ).toBe("Aiuto");
    expect(cb.computeError("no_lights")).toBe("Scegli almeno una luce.");
  });

  it("falls back to readable names and raw codes", () => {
    expect(cb.computeLabel(field("brand_new_option"))).toBe("Brand new option");
    expect(cb.computeLabel({ name: "daylight", type: "expandable", schema: [] })).toBe(
      "Accensione, buio e chiaro",
    );
    expect(cb.computeError("weird_code")).toBe("weird_code");
    expect(cb.localizeValue("mode.options.fast")).toBe("fast");
    expect(humanize("")).toBe("");
  });
});

describe("room form", () => {
  it("groups the fields by name like the flow's sections, the unknown ones last", () => {
    const groups = groupFields(
      [
        "name",
        "area",
        "lights",
        "dark_below",
        "transition",
        "presence_sensors",
        "passage_sensors",
        "brightness_mode",
        "empty_wait",
        "mystery",
      ].map(field),
    );
    expect(groups.map((g) => [g.key, g.schema.map((f) => f.name), g.collapsed ?? false])).toEqual([
      ["zone", ["name", "area", "lights"], false],
      ["presence", ["presence_sensors"], false],
      ["doors", ["passage_sensors"], true],
      ["daylight", ["dark_below"], false],
      ["brightness", ["brightness_mode"], true],
      ["off", ["empty_wait"], false],
      ["advanced", ["transition"], true],
      ["other", ["mystery"], false],
    ]);
    expect(ROOM_GROUPS.map((g) => g.key)).toEqual([
      "zone",
      "presence",
      "doors",
      "nearby",
      "daylight",
      "brightness",
      "off",
      "advanced",
    ]);
  });

  it("hides the fields that do not apply, with the defaults for missing values", () => {
    const shown = (data: Record<string, unknown>) =>
      [
        "on_when_dark",
        "brightness_min",
        "illuminance_sensor",
        "dark_below",
        "other_lights",
        "dark_zone",
        "sun_elevation",
        "off_when_bright",
      ].filter((name) => fieldApplies(name, data));
    expect(shown({})).toEqual([
      "on_when_dark",
      "illuminance_sensor",
      "dark_below",
      "other_lights",
      "off_when_bright",
    ]);
    expect(shown({ turn_on: "always", brightness_mode: "ambient", dark_source: "sun" })).toEqual([
      "brightness_min",
      "sun_elevation",
      "off_when_bright",
    ]);
    expect(shown({ turn_on: "never", dark_source: "zone" })).toEqual([
      "dark_zone",
      "off_when_bright",
    ]);
    const schema = ["turn_on", "dark_zone", "dark_below"].map(field);
    expect(visibleFields(schema, { dark_source: "zone" }).map((f) => f.name)).toEqual([
      "turn_on",
      "dark_zone",
    ]);
  });

  it("keeps the nearby and advanced groups for the fields the editor draws", () => {
    const groups = zoneFormGroups(
      ["name", "auto_neighbors", "illuminance_sensor", "auto_other_lights", "empty_wait"].map(
        field,
      ),
      { dark_source: "sun" },
    );
    expect(groups.map((g) => [g.key, g.schema.map((f) => f.name)])).toEqual([
      ["zone", ["name"]],
      ["nearby", []],
      ["off", ["empty_wait"]],
      ["advanced", []],
    ]);
  });

  it("labels the options of translated selects from the panel's strings", () => {
    const schema: FormField[] = [
      {
        name: "turn_on",
        selector: { select: { options: ["when_dark", "never"], translation_key: "turn_on" } },
      },
      {
        name: "dark_zone",
        selector: { select: { options: [{ value: "z1", label: "Desk" }] } },
      },
    ];
    const out = localizeSelects(schema, localizer("it"));
    expect(out[0].selector).toEqual({
      select: {
        options: [
          { value: "when_dark", label: "Quando è buio" },
          { value: "never", label: "Mai (solo spegnimento)" },
        ],
      },
    });
    expect(out[1]).toBe(schema[1]);
  });

  it("keeps the integration's sections whole, with their errors nested", () => {
    const schema: FormField[] = [
      field("area"),
      { name: "off", type: "expandable", schema: [field("dim_percent"), field("dim_wait")] },
    ];
    expect(groupFields(schema)).toEqual([{ key: "room", icon: "mdi:tune-variant", schema }]);
    expect(nestErrors(schema, { name: "name_taken", dim_wait: "invalid" })).toEqual({
      name: "name_taken",
      off: { dim_wait: "invalid" },
    });
    const flat: FormField[] = [{ ...schema[1], flatten: true }];
    expect(nestErrors(flat, { dim_wait: "invalid" })).toEqual({ dim_wait: "invalid" });
  });

  it("drops cleared values before saving", () => {
    expect(
      cleanData({ area: "cucina", zone_sensors: [], illuminance_sensor: "", x: null, n: 0 }),
    ).toEqual({ area: "cucina", n: 0 });
  });

  it("reads a typed contribution", () => {
    expect(parseContribution("120")).toBe(120);
    expect(parseContribution(" 85,6 ")).toBe(86);
    expect(parseContribution("0")).toBe(0);
    expect(parseContribution("")).toBeNull();
    expect(parseContribution("-3")).toBeNull();
    expect(parseContribution("abc")).toBeNull();
  });
});
