// The texts of the Home Assistant flow and of the panel say the same thing.
import { describe, expect, it } from "vitest";
import haEn from "../../custom_components/bright_rooms/translations/en.json";
import haIt from "../../custom_components/bright_rooms/translations/it.json";
import { ROOM_GROUPS } from "../src/form";
import { fetchHelp, helpFromResources } from "../src/help";
import type { HomeAssistant } from "../src/types";
import { LANGUAGES } from "../src/localize";

type Tree = { [key: string]: string | Tree };
const HA: Record<string, Tree> = { en: haEn as Tree, it: haIt as Tree };

const shape = (tree: Tree): unknown =>
  Object.fromEntries(
    Object.entries(tree).map(([k, v]) => [k, typeof v === "string" ? "" : shape(v)]),
  );

interface Section {
  name: string;
  description: string;
  data: Record<string, string>;
  data_description: Record<string, string>;
}
const sections = (lang: string, step: string) =>
  (
    haJson(lang).config_subentries.room.step as Record<
      string,
      { sections: Record<string, Section> }
    >
  )[step].sections;
const haJson = (lang: string) => HA[lang] as unknown as typeof haEn;

const BANNED =
  /cooktop|garage|storeroom|terrace|sonoff|piano cottura|ripostiglio|terrazzo|apporto|\bbox\b|room \(area\)|stanza \(area\)|\bfasce\b|\bfascia\b(?! oraria)|\bbands?\b/i;

describe("texts", () => {
  it("has the same keys in English and Italian, and the same sections in both steps", () => {
    expect(shape(HA.it)).toEqual(shape(HA.en));
    for (const lang of ["en", "it"])
      expect(sections(lang, "reconfigure")).toEqual(sections(lang, "user"));
  });

  it("puts the fields in the flow's sections in the panel's order", () => {
    const flow = Object.entries(sections("en", "user")).map(([key, s]) => [
      key,
      Object.keys(s.data),
    ]);
    expect(flow).toEqual(ROOM_GROUPS.map((g) => [g.key, g.fields]));
  });

  it("uses the same labels in the flow and in the panel, and has help for every field", () => {
    for (const lang of ["en", "it"]) {
      const panel = LANGUAGES[lang];
      for (const [key, s] of Object.entries(sections(lang, "user"))) {
        expect(panel[`section.${key}`]).toBe(s.name);
        expect(s.description).toBeTruthy();
        for (const [field, label] of Object.entries(s.data)) {
          expect(panel[`field.${field}`], field).toBe(label);
          expect(s.data_description[field], field).toBeTruthy();
        }
      }
      const options = haJson(lang).options.step.init;
      for (const [field, label] of Object.entries(options.data)) {
        expect(panel[`field.${field}`]).toBe(label);
        expect((options.data_description as Record<string, string>)[field], field).toBeTruthy();
      }
      // The panel reads help from the translations: none of it is in the bundle.
      expect(Object.keys(panel).filter((k) => k.startsWith("help."))).toEqual([]);
      for (const [sel, { options: opts }] of Object.entries(haJson(lang).selector))
        for (const [value, label] of Object.entries(opts as Record<string, string>))
          expect(panel[`selector.${sel}.options.${value}`]).toBe(label);
      for (const [code, text] of Object.entries(haJson(lang).config_subentries.room.error))
        expect(panel[`error.${code}`]).toBe(text);
    }
  });

  it("keeps units out of the panel's labels and the author's house out of every text", () => {
    for (const [lang, strings] of Object.entries(LANGUAGES)) {
      for (const [key, text] of Object.entries(strings)) {
        if (key.startsWith("field.")) expect(text, key).not.toMatch(/\((s|lx|%|min|°)\)/);
        expect(text.replace(/\{\w+\}/g, ""), `${lang} ${key}`).not.toMatch(BANNED);
      }
      expect(JSON.stringify(HA[lang])).not.toMatch(BANNED);
    }
  });

  it("reads the help of every field and section from Home Assistant's translations", async () => {
    // Flattened like homeassistant.helpers.translation.recursive_flatten.
    const flatten = (prefix: string, tree: Tree): Record<string, string> =>
      Object.assign(
        {},
        ...Object.entries(tree).map(([k, v]) =>
          typeof v === "string" ? { [prefix + k]: v } : flatten(`${prefix}${k}.`, v),
        ),
      );
    const calls: Record<string, unknown>[] = [];
    const hass = {
      connection: {},
      callWS: async (msg: Record<string, unknown>) => {
        calls.push(msg);
        const category = msg.category as string;
        return {
          resources: flatten(
            `component.bright_rooms.${category}.`,
            (HA[msg.language as string] as Record<string, Tree>)[category],
          ),
        };
      },
    } as unknown as HomeAssistant;
    const help = await fetchHelp(hass, "it");
    const zone = sections("it", "user");
    for (const [key, s] of Object.entries(zone)) {
      expect(help[`section:${key}`]).toBe(s.description);
      for (const [field, text] of Object.entries(s.data_description))
        expect(help[field], field).toBe(text);
    }
    expect(help.learn_min_previous).toBe(
      haJson("it").options.step.init.data_description.learn_min_previous,
    );
    expect(calls.map((c) => c.category)).toEqual(["config_subentries", "options"]);
    // Cached per connection and language.
    await fetchHelp(hass, "it");
    expect(calls).toHaveLength(2);
    expect(
      helpFromResources({
        x: 1,
        "component.bright_rooms.options.step.init.data_description.a": "A",
      }),
    ).toEqual({
      a: "A",
    });
  });
});
