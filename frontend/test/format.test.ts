import { describe, expect, it } from "vitest";
import { errorText } from "../src/api";
import {
  ambientText,
  blockedText,
  brightnessPct,
  countdownText,
  darkText,
  deadlineTemplate,
  formatAgo,
  formatContext,
  formatCountdown,
  formatLux,
  lastActionText,
  lightText,
  luxScale,
  measureBlocker,
  measureText,
  occupancyText,
  rejectionText,
  statusIcon,
  statusLabel,
  statusTone,
} from "../src/format";
import { localizer } from "../src/localize";
import { NOW, hass, light, room } from "./fixtures";

const en = localizer("en");
const it_ = localizer("it");
const ctx = formatContext(hass("en"), en, NOW);
const ctxIt = formatContext(hass("it"), it_, NOW);

describe("countdowns", () => {
  it("formats the time left as a clock", () => {
    expect(formatCountdown(0)).toBe("0:00");
    expect(formatCountdown(-5000)).toBe("0:00");
    expect(formatCountdown(400)).toBe("0:01");
    expect(formatCountdown(45_000)).toBe("0:45");
    expect(formatCountdown(245_000)).toBe("4:05");
    expect(formatCountdown(3_723_000)).toBe("1:02:03");
  });

  it("fills the template with the countdown to the deadline", () => {
    expect(countdownText("Turns off in {time}", "2026-01-12T20:02:05+01:00", NOW)).toBe(
      "Turns off in 2:05",
    );
  });

  it("names the next step by status", () => {
    expect(deadlineTemplate(room(), en)).toBe("Dims in {time}");
    expect(deadlineTemplate(room({ config: { ...room().config, dim_percent: 100 } }), en)).toBe(
      "Turns off in {time}",
    );
    const onOff = room({ lights: [light({ dimmable: false, brightness: null })] });
    expect(deadlineTemplate(onOff, en)).toBe("Turns off in {time}");
    expect(deadlineTemplate(room({ status: "dimmed" }), en)).toBe("Turns off in {time}");
    expect(deadlineTemplate(room({ status: "on" }), it_)).toBe(
      "Si spengono per la luce tra {time}",
    );
    const opening = room({ status: "on" });
    expect(deadlineTemplate({ ...opening, passage_until: opening.deadline }, it_)).toBe(
      "La presenza dopo l'apertura finisce tra {time}",
    );
    expect(deadlineTemplate(room({ deadline: null }), en)).toBeNull();
    // No time dimmed: no warning, straight off.
    expect(deadlineTemplate(room({ config: { ...room().config, dim_wait: 0 } }), en)).toBe(
      "Turns off in {time}",
    );
  });
});

describe("times", () => {
  it("says how long ago, then the day", () => {
    expect(formatAgo("2026-01-12T19:59:40+01:00", ctx)).toBe("just now");
    expect(formatAgo("2026-01-12T19:55:00+01:00", ctx)).toBe("5 minutes ago");
    expect(formatAgo("2026-01-12T19:55:00+01:00", ctxIt)).toBe("5 minuti fa");
    expect(formatAgo("2026-01-12T17:00:00+01:00", ctx)).toBe("3 hours ago");
    expect(formatAgo("2026-01-11T21:15:00+01:00", ctxIt)).toBe("ieri 21:15");
    expect(formatAgo(null, ctx)).toBe("");
  });
});

describe("light", () => {
  it("formats lux in the user's language", () => {
    expect(formatLux(35, "en")).toBe("35 lx");
    expect(formatLux(1234.4, "en")).toBe("1,234 lx");
    expect(formatLux(1234.4, "it")).toBe("1234 lx");
    expect(formatLux(12000, "it")).toBe("12.000 lx");
    expect(formatLux(null, "en")).toBe("—");
  });

  it("turns brightness into a percentage", () => {
    expect(brightnessPct(255)).toBe(100);
    expect(brightnessPct(128)).toBe(50);
    expect(brightnessPct(1)).toBe(1);
    expect(brightnessPct(0)).toBe(0);
    expect(brightnessPct(null)).toBeNull();
  });

  it("describes a light", () => {
    expect(lightText(light(), en)).toBe("On · 50 %");
    expect(lightText(light({ dimmable: false, brightness: null }), en)).toBe("On");
    expect(lightText(light({ state: "off", brightness: null }), it_)).toBe("Spenta");
    expect(lightText(light({ state: "unavailable" }), en)).toBe("Unavailable");
  });

  it("explains the ambient light", () => {
    expect(ambientText(room(), ctx)).toBe("35 lx");
    expect(ambientText(room({ ambient: null }), ctx)).toBe("no reading");
    const noSensor = room({ config: { ...room().config, illuminance_sensor: null } });
    expect(ambientText(noSensor, ctx)).toBe("no illuminance sensor");
    expect(darkText(room(), en)).toBe("Dark");
    expect(darkText(room({ dark: false }), it_)).toBe("Chiaro");
    expect(darkText(room({ dark: null }), en)).toBe("Not known");
  });

  it("explains the ambient light of the other sources of dark and bright", () => {
    const cfg = room().config;
    expect(ambientText(room({ config: { ...cfg, dark_source: "sun" }, ambient: null }), ctx)).toBe(
      "from the sun",
    );
    // From another zone: its ambient light, even without a sensor of its own.
    const fromZone = room({ config: { ...cfg, dark_source: "zone", illuminance_sensor: null } });
    expect(ambientText(fromZone, ctx)).toBe("35 lx");
    expect(measureBlocker(fromZone)).toBe("not_sensor");
    expect(measureBlocker(room({ config: { ...cfg, illuminance_sensor: null } }))).toBe(
      "no_sensor",
    );
    expect(measureBlocker(room())).toBeNull();
  });

  it("explains what holds the learning and the measurement", () => {
    expect(blockedText(room(), en)).toBe("");
    expect(blockedText(room({ blocked_by: ["light.tavolo"] }), en)).toBe(
      "Ambient light on hold: Tavolo has no contribution yet. Measure it or set it by hand.",
    );
    expect(blockedText(room({ blocked_by: ["light.tavolo", "light.x"] }), it_)).toContain(
      "Tavolo, light.x non hanno ancora un contributo",
    );
    expect(rejectionText(light(), en)).toBe("");
    expect(rejectionText(light({ last_rejection: "too_bright" }), en)).toBe(
      "Last measurement discarded: too much ambient light.",
    );
    expect(rejectionText(light({ last_rejection: "new_reason" }), en)).toBe(
      "Last measurement discarded: new_reason.",
    );
    const at = "2026-01-12T19:30:00+01:00";
    const m = (measure: object) =>
      room({ measure: { running: false, light: null, result: null, at: null, ...measure } });
    expect(measureText(room(), ctx)).toBe("");
    expect(measureText(m({ running: true, light: "light.tavolo" }), ctx)).toBe("Measuring Tavolo…");
    expect(measureText(m({ running: true }), ctx)).toBe("Measuring…");
    expect(measureText(m({ result: "done", at }), ctx)).toMatch(/^Measured today .*19:30/);
    expect(measureText(m({ result: "too_bright", at }), ctxIt)).toContain("troppa luce ambiente");
  });

  it("translates WebSocket errors by code, with the message as a detail", () => {
    expect(errorText({ code: "unauthorized", message: "Unauthorized" }, en)).toBe(
      "Only administrators can do this. (Unauthorized)",
    );
    expect(errorText({ code: "busy", message: "busy" }, it_)).toBe(
      "In questa zona è già in corso una misura.",
    );
    expect(errorText({ code: "weird", message: "Something odd" }, en)).toBe("Something odd");
    expect(errorText("boom", en)).toBe("boom");
  });

  it("places the ambient light and the thresholds on the bar", () => {
    expect(luxScale(60, 40, 80)).toEqual({
      max: 120,
      value: 50,
      dark: (40 / 120) * 100,
      bright: (80 / 120) * 100,
      overflow: false,
    });
    expect(luxScale(500, 40, 80)).toMatchObject({ value: 100, overflow: true });
    expect(luxScale(null, 40, 80).value).toBeNull();
    expect(luxScale(10, 100, 120).max).toBe(200);
  });
});

describe("status and reasons", () => {
  it("has an icon, a tone and a label for each status", () => {
    expect(statusIcon("on")).toBe("mdi:lightbulb-on");
    expect(statusTone("on")).toBe("light");
    expect(statusTone("disabled")).toBe("off");
    expect(statusLabel("dimmed", it_)).toBe("Abbassate, stanno per spegnersi");
  });

  it("explains the last action in words", () => {
    expect(lastActionText(room().last_action!, en)).toBe(
      "Turned on: someone arrived and it was dark",
    );
    expect(
      lastActionText({ action: "skipped_on", reason: "not_dark", at: NOW.toISOString() }, it_),
    ).toBe("Non accese: non era buio");
    expect(
      lastActionText(
        { action: "turned_off", reason: "new_reason" as never, at: NOW.toISOString() },
        en,
      ),
    ).toBe("Turned off: new_reason");
    expect(
      lastActionText(
        {
          action: "failed",
          reason: "presence_dark",
          at: NOW.toISOString(),
          detail: "Device communication error",
        },
        it_,
      ),
    ).toBe("Comando non riuscito: è arrivato qualcuno ed era buio (Device communication error)");
    expect(
      lastActionText({ action: "turned_on", reason: "light_back", at: NOW.toISOString() }, en),
    ).toBe("Turned on: a light became available again");
  });

  it("describes presence in the room and nearby", () => {
    expect(occupancyText(room(), en)).toBe("Empty, someone nearby");
    expect(occupancyText(room({ occupied: true, zone_occupied: false }), en)).toBe(
      "Someone is here",
    );
    expect(occupancyText(room({ occupied: null }), it_)).toBe(
      "Sensori di presenza non disponibili",
    );
  });
});
