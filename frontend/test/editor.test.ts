import { afterEach, describe, expect, it, vi } from "vitest";
import "../src/panel/br-room-editor";
import "../src/components/br-room-tile";
import { formatContext } from "../src/format";
import { localizer } from "../src/localize";
import type { BrConfirm } from "../src/components/br-confirm";
import type { FormField, HomeAssistant } from "../src/types";
import { NOW, hass, light, room, snapshot } from "./fixtures";

const ctx = formatContext(hass("en"), localizer("en"), NOW);

const mount = async <T extends HTMLElement & { updateComplete: Promise<boolean> }>(el: T) => {
  document.body.appendChild(el);
  await el.updateComplete;
  return el.shadowRoot!;
};

const text = (root: ShadowRoot | Element) => root.textContent!.replace(/\s+/g, " ");

afterEach(() => {
  document.body.innerHTML = "";
});

const SCHEMA: FormField[] = [
  "name",
  "area",
  "lights",
  "presence_sensors",
  "passage_sensors",
  "turn_on",
  "on_when_dark",
  "dark_source",
  "illuminance_sensor",
  "dark_zone",
  "sun_elevation",
  "dark_below",
  "brightness_mode",
  "brightness_min",
  "empty_wait",
  "other_lights",
].map((name) => ({ name }));

type FormEl = HTMLElement & { schema: FormField[] };

const editor = async (values: Record<string, unknown>, snap = snapshot()) => {
  const calls: Record<string, unknown>[] = [];
  const h = hass("en");
  h.callWS = (async (msg: Record<string, unknown>) => {
    calls.push(msg);
    if (msg.type === "bright_rooms/schema")
      return { schema: SCHEMA, values, settings_schema: [], settings: {} };
    if (msg.type === "bright_rooms/room/save")
      return { errors: { passage_sensors: "invalid", dark_zone: "dark_zone_invalid" } };
    if (msg.type === "frontend/get_translations")
      return {
        resources:
          msg.category === "config_subentries"
            ? {
                "component.bright_rooms.config_subentries.room.step.user.sections.daylight.description":
                  "Daylight help",
                "component.bright_rooms.config_subentries.room.step.user.sections.advanced.data_description.auto_other_lights":
                  "Other lights help",
              }
            : {},
      };
    return null;
  }) as HomeAssistant["callWS"];
  const el = document.createElement("br-room-editor");
  Object.assign(el, { hass: h, snapshot: snap, ctx, roomId: "sub-kitchen", formReady: true });
  const root = await mount(el);
  await vi.waitFor(() => expect(root.querySelector("ha-form")).not.toBeNull());
  const fields = () =>
    [...root.querySelectorAll<FormEl>(".forms ha-form")].flatMap((f) =>
      f.schema.map((x) => x.name),
    );
  return { el, root, calls, fields };
};

describe("zone editor", () => {
  it("hides the fields that do not apply and still saves their values", async () => {
    const { el, root, calls, fields } = await editor({
      name: "Desk",
      dark_source: "sun",
      dark_below: 25,
      brightness_mode: "keep",
      turn_on: "never",
    });
    expect(fields()).toEqual([
      "name",
      "area",
      "lights",
      "presence_sensors",
      "turn_on",
      "dark_source",
      "sun_elevation",
      "empty_wait",
    ]);
    // Collapsed groups are closed: the door sensors are not drawn.
    expect(root.querySelector(".section.doors .fold")!.getAttribute("aria-expanded")).toBe("false");
    // The section titles come from the panel's strings.
    expect(text(root.querySelector(".section.daylight h2")!)).toContain(
      "Turning on, dark and bright",
    );
    (root.querySelector(".actions .btn.filled") as HTMLButtonElement).click();
    await vi.waitFor(() =>
      expect(calls.some((c) => c.type === "bright_rooms/room/save")).toBe(true),
    );
    const save = calls.find((c) => c.type === "bright_rooms/room/save")!;
    expect(save.data).toMatchObject({ dark_source: "sun", dark_below: 25, turn_on: "never" });
    // A field error opens its collapsed group.
    await el.updateComplete;
    await vi.waitFor(() => expect(fields()).toContain("passage_sensors"));
    expect(root.querySelector(".section.doors .fold")!.getAttribute("aria-expanded")).toBe("true");
    // The error of a hidden field is listed above the form.
    expect(text(root.querySelector(".hidden-errors")!)).toContain(
      "Light zone: Choose another zone that takes its dark and bright from its own sensor or the sun.",
    );
    // Section help comes from the translations.
    expect(text(root.querySelector(".section.daylight")!)).toContain("Daylight help");
  });

  it("shows the curve, the sensor fields and the other lights with their defaults", async () => {
    const { root, fields } = await editor({ name: "Desk", brightness_mode: "ambient" });
    expect(fields()).toEqual(
      expect.arrayContaining(["on_when_dark", "illuminance_sensor", "dark_below"]),
    );
    expect(fields()).not.toContain("dark_zone");
    // brightness and advanced are collapsed: open them.
    for (const key of ["brightness", "advanced"])
      (root.querySelector(`.section.${key} .fold`) as HTMLButtonElement).click();
    await vi.waitFor(() => expect(fields()).toContain("brightness_min"));
    expect(fields()).toContain("other_lights");
    expect(root.querySelector(".auto-other-lights")).not.toBeNull();
    expect(text(root.querySelector(".other-lights")!)).toContain(
      "Lights of other zones in this area reach the sensor",
    );
    expect(text(root.querySelector(".other-lights")!)).toContain("Other lights help");
  });

  it("measures the lights and shows progress, result and discarded measurements", async () => {
    const zone = room({
      blocked_by: ["light.tavolo"],
      measure: {
        running: false,
        light: null,
        result: "too_bright",
        at: "2026-01-12T19:30:00+01:00",
      },
      lights: [light({ last_rejection: "other_light_changed", contribution: null })],
    });
    const { el, root, calls } = await editor({ name: "Cucina" }, snapshot({ rooms: [zone] }));
    const side = root.querySelector(".side")!;
    const tile = side.querySelector("br-room-tile")!;
    await (tile as HTMLElement & { updateComplete: Promise<boolean> }).updateComplete;
    expect(text(tile.shadowRoot!.querySelector(".blocked")!)).toContain(
      "Ambient light on hold: Tavolo has no contribution yet",
    );
    expect(text(side)).toContain(
      "Last measurement discarded: another light changed at the same time.",
    );
    expect(text(side)).toContain("Stopped today 19:30: too much ambient light.");
    expect(text(side)).toContain("about 3 min");
    (side.querySelector(".measure-start") as HTMLButtonElement).click();
    await el.updateComplete;
    const dialog = root.querySelector("br-confirm") as BrConfirm;
    await dialog.updateComplete;
    (dialog.shadowRoot!.querySelector(".confirm") as HTMLButtonElement).click();
    await vi.waitFor(() =>
      expect(calls).toContainEqual({ type: "bright_rooms/room/measure", room_id: "sub-kitchen" }),
    );
    el.snapshot = snapshot({
      rooms: [
        { ...zone, measure: { running: true, light: "light.tavolo", result: null, at: null } },
      ],
    });
    await el.updateComplete;
    expect(text(root.querySelector(".side")!)).toContain("Measuring Tavolo…");
    (root.querySelector(".measure-stop") as HTMLButtonElement).click();
    await vi.waitFor(() =>
      expect(calls).toContainEqual({
        type: "bright_rooms/room/measure_stop",
        room_id: "sub-kitchen",
      }),
    );
  });

  it("disables measuring without the zone's own sensor and hides the contributions", async () => {
    const cfg = room().config;
    const noSensor = room({ config: { ...cfg, illuminance_sensor: null } });
    const { root } = await editor({ name: "Cucina" }, snapshot({ rooms: [noSensor] }));
    expect((root.querySelector(".measure-start") as HTMLButtonElement).disabled).toBe(true);
    expect(text(root.querySelector(".measure")!)).toContain("Choose an illuminance sensor");
    document.body.innerHTML = "";
    const sun = room({ config: { ...cfg, dark_source: "sun" } });
    const second = await editor({ name: "Cucina" }, snapshot({ rooms: [sun] }));
    const card = second.root.querySelector(".contributions")!;
    expect(card.querySelector(".measure")).toBeNull();
    expect(card.querySelectorAll(".contribution")).toHaveLength(0);
    expect(text(card)).toContain("takes dark and bright from the sun");
  });
});
