// Help texts of the forms, read from the integration's own translations
// (translations/*.json, through Home Assistant's frontend/get_translations), so
// the panel and Home Assistant's flow show the same help and the panel bundle
// does not carry it twice.

import type { HomeAssistant } from "./types";

/** Help of a field by name, and the description of a section as "section:<name>". */
export type HelpTexts = Record<string, string>;

const DOMAIN = "bright_rooms";
const ROOM = `component.${DOMAIN}.config_subentries.room.step.user.sections.`;
const OPTIONS = `component.${DOMAIN}.options.step.init.data_description.`;

/**
 * The help texts in the flattened resources of frontend/get_translations:
 * `<ROOM><section>.data_description.<field>`, `<ROOM><section>.description`
 * and `<OPTIONS><field>`.
 */
export const helpFromResources = (resources: Record<string, unknown>): HelpTexts => {
  const out: HelpTexts = {};
  for (const [key, value] of Object.entries(resources)) {
    if (typeof value !== "string") continue;
    if (key.startsWith(OPTIONS)) out[key.slice(OPTIONS.length)] = value;
    else if (key.startsWith(ROOM)) {
      const [section, kind, field] = key.slice(ROOM.length).split(".");
      if (kind === "data_description" && field) out[field] = value;
      else if (kind === "description" && !field) out[`section:${section}`] = value;
    }
  }
  return out;
};

const cache = new WeakMap<object, Map<string, Promise<HelpTexts>>>();

const fetchCategory = async (hass: HomeAssistant, language: string, category: string) => {
  const res = await hass.callWS<{ resources?: Record<string, unknown> } | undefined>({
    type: "frontend/get_translations",
    language,
    category,
    integration: [DOMAIN],
  });
  return res && typeof res.resources === "object" && res.resources ? res.resources : {};
};

/**
 * The help texts in `language` (Home Assistant falls back to English), cached
 * per connection; empty when they cannot be read (a failure is not cached).
 */
export const fetchHelp = (hass: HomeAssistant, language: string): Promise<HelpTexts> => {
  const key = (hass.connection as object | undefined) ?? hass;
  let byLang = cache.get(key);
  if (!byLang) cache.set(key, (byLang = new Map()));
  const cached = byLang.get(language);
  if (cached) return cached;
  const pending = Promise.all([
    fetchCategory(hass, language, "config_subentries"),
    fetchCategory(hass, language, "options"),
  ])
    .then(([room, options]) => helpFromResources({ ...room, ...options }))
    .catch(() => {
      byLang.delete(language);
      return {};
    });
  byLang.set(language, pending);
  return pending;
};
