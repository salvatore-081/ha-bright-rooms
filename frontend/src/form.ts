// Helpers that make ha-form speak the panel's language and split the room form.

import type { Localize } from "./localize";
import type { FormField } from "./types";

export interface FormCallbacks {
  computeLabel: (field: FormField) => string;
  computeHelper: (field: FormField) => string | undefined;
  computeError: (error: string, field?: FormField) => string;
  localizeValue: (key: string) => string;
}

/** Turn "learn_min_previous" into "Learn min previous" when there is no translation. */
export const humanize = (name: string): string => {
  const text = name.replaceAll("_", " ").trim();
  return text ? text[0].toUpperCase() + text.slice(1) : name;
};

const translated = (t: Localize, key: string): string | undefined => {
  const text = t(key);
  return text === key ? undefined : text;
};

/** The callbacks of ha-form; `help` holds the help texts read from the translations (help.ts). */
export const formCallbacks = (t: Localize, help: Record<string, string> = {}): FormCallbacks => ({
  // Sections (type "expandable") have their title under "section.".
  computeLabel: (field) =>
    translated(t, field.type === "expandable" ? `section.${field.name}` : `field.${field.name}`) ??
    humanize(field.name),
  computeHelper: (field) => help[field.name] ?? translated(t, `help.${field.name}`),
  // ha-form passes our error codes (name_taken, no_lights, ...).
  computeError: (error) => translated(t, `error.${error}`) ?? error,
  localizeValue: (key) => translated(t, `selector.${key}`) ?? key.split(".").pop() ?? key,
});

/** Field errors of a save, with "base" shown above the form. */
export const splitErrors = (errors: Record<string, string> | undefined) => {
  const { base, ...fields } = errors ?? {};
  return { base, fields };
};

/**
 * ha-form looks up the errors of a section's fields under the section's
 * name; the integration answers with flat field names. Move them there.
 */
export const nestErrors = (
  schema: FormField[],
  errors: Record<string, string>,
): Record<string, unknown> => {
  const out: Record<string, unknown> = { ...errors };
  for (const field of schema) {
    if (field.type !== "expandable" || !field.schema) continue;
    const inner: Record<string, string> = {};
    for (const sub of field.schema) {
      if (sub.name in errors) {
        inner[sub.name] = errors[sub.name];
        if (!field.flatten) delete out[sub.name];
      }
    }
    if (Object.keys(inner).length && !field.flatten) out[field.name] = inner;
  }
  return out;
};

export interface FieldGroup {
  key: string;
  icon: string;
  schema: FormField[];
  /** Closed until opened (DESIGN § Form sections). */
  collapsed?: boolean;
}

/**
 * Groups of the room form by field name, when the integration sends no
 * sections: the sections of the Home Assistant flow, in the same order.
 */
export const ROOM_GROUPS: { key: string; icon: string; fields: string[]; collapsed?: boolean }[] = [
  { key: "zone", icon: "mdi:lightbulb-group-outline", fields: ["name", "area", "lights"] },
  { key: "presence", icon: "mdi:motion-sensor", fields: ["presence_sensors", "on_delay"] },
  {
    key: "doors",
    icon: "mdi:door-open",
    fields: ["passage_sensors", "passage_wait", "passage_close_ends"],
    collapsed: true,
  },
  // auto_neighbors and neighbor_zones are drawn by the editor itself.
  {
    key: "nearby",
    icon: "mdi:account-multiple-outline",
    fields: ["auto_neighbors", "neighbor_zones", "zone_sensors", "zone_wait"],
    collapsed: true,
  },
  {
    key: "daylight",
    icon: "mdi:brightness-6",
    fields: [
      "turn_on",
      "on_when_dark",
      "dark_source",
      "illuminance_sensor",
      "dark_zone",
      "sun_elevation",
      "dark_below",
      "bright_above",
      "off_when_bright",
      "bright_minutes",
    ],
  },
  {
    key: "brightness",
    icon: "mdi:brightness-percent",
    fields: ["brightness_mode", "brightness_min", "brightness_dark_lux", "brightness_full_lux"],
    collapsed: true,
  },
  {
    key: "off",
    icon: "mdi:lightbulb-off-outline",
    fields: ["empty_wait", "dim_percent", "dim_wait", "keep_manual"],
  },
  // auto_other_lights is drawn by the editor itself.
  {
    key: "advanced",
    icon: "mdi:cog-outline",
    fields: ["auto_other_lights", "other_lights", "min_off_seconds", "transition"],
    collapsed: true,
  },
];

/** The zone's values with the defaults of the settings that decide what applies. */
export const formModes = (data: Record<string, unknown>) => ({
  turnOn: (data.turn_on as string | undefined) || "when_dark",
  brightnessMode: (data.brightness_mode as string | undefined) || "keep",
  darkSource: (data.dark_source as string | undefined) || "sensor",
});

/** Fields that apply only with the illuminance sensor as the source of dark and bright. */
export const SENSOR_FIELDS = [
  "illuminance_sensor",
  "dark_below",
  "bright_above",
  "auto_other_lights",
  "other_lights",
];
const CURVE_FIELDS = ["brightness_min", "brightness_dark_lux", "brightness_full_lux"];

/**
 * Whether a field of the room form applies with these values; the others are
 * hidden (their values stay in the data and are saved as they are).
 */
export const fieldApplies = (name: string, data: Record<string, unknown>): boolean => {
  const { turnOn, brightnessMode, darkSource } = formModes(data);
  if (name === "on_when_dark") return turnOn === "when_dark";
  if (CURVE_FIELDS.includes(name)) return brightnessMode === "ambient";
  if (SENSOR_FIELDS.includes(name)) return darkSource === "sensor";
  if (name === "dark_zone") return darkSource === "zone";
  if (name === "sun_elevation") return darkSource === "sun";
  return true;
};

/** The schema without the fields that do not apply, also inside sections. */
export const visibleFields = (schema: FormField[], data: Record<string, unknown>): FormField[] =>
  schema
    .filter((f) => f.type === "expandable" || fieldApplies(f.name, data))
    .map((f) => (f.schema ? { ...f, schema: visibleFields(f.schema, data) } : f));

/**
 * Select fields with a translation key get their option labels from the
 * panel's strings (selector.<key>.options.<value>), so they read well also
 * where ha-form does not translate them.
 */
export const localizeSelects = (schema: FormField[], t: Localize): FormField[] =>
  schema.map((f) => {
    if (f.schema) return { ...f, schema: localizeSelects(f.schema, t) };
    const select = f.selector?.select as
      { options?: unknown[]; translation_key?: string; [key: string]: unknown } | undefined;
    const tk = select?.translation_key;
    if (!select || !tk || !Array.isArray(select.options)) return f;
    const options = select.options.map((o) => {
      const value =
        typeof o === "string" ? o : String((o as { value?: unknown } | null)?.value ?? "");
      const label =
        translated(t, `selector.${tk}.options.${value}`) ??
        (typeof o === "object" && o && "label" in o ? String(o.label) : value);
      return { value, label };
    });
    const rest = { ...select };
    delete rest.translation_key;
    return { ...f, selector: { ...f.selector, select: { ...rest, options } } };
  });

/**
 * The room form in cards. With sections from the integration the schema is
 * kept whole (ha-form draws them); otherwise fields are grouped by name, and
 * fields not listed go to an "other" group at the end.
 */
export const groupFields = (schema: FormField[]): FieldGroup[] => {
  if (schema.some((f) => f.type === "expandable"))
    return [{ key: "room", icon: "mdi:tune-variant", schema }];
  const listed = new Set(ROOM_GROUPS.flatMap((g) => g.fields));
  const groups: FieldGroup[] = ROOM_GROUPS.map((g) => ({
    key: g.key,
    icon: g.icon,
    schema: schema.filter((f) => g.fields.includes(f.name)),
    ...(g.collapsed ? { collapsed: true } : {}),
  }));
  groups.push({
    key: "other",
    icon: "mdi:tune-variant",
    schema: schema.filter((f) => !listed.has(f.name)),
  });
  return groups.filter((g) => g.schema.length > 0);
};

/** Fields the editor draws itself: the nearby zones. */
export const NEIGHBOR_FIELDS = ["auto_neighbors", "neighbor_zones"];

/** Fields the editor draws itself: nearby zones and the other zones' lights. */
export const CUSTOM_FIELDS = [...NEIGHBOR_FIELDS, "auto_other_lights"];

/** The schema without some fields, also inside sections. */
export const withoutFields = (schema: FormField[], names: string[]): FormField[] =>
  schema
    .filter((f) => !names.includes(f.name))
    .map((f) => (f.schema ? { ...f, schema: withoutFields(f.schema, names) } : f));

/** Groups that always exist because the editor draws something in them, and the group they follow. */
const DRAWN_GROUPS: { key: string; after: string }[] = [
  { key: "nearby", after: "doors" },
  { key: "advanced", after: "off" },
];

/**
 * The groups of the room form, without the fields that do not apply, with
 * "nearby" and "advanced" always present (the editor draws the nearby zones
 * and the other zones' lights in them).
 */
export const zoneFormGroups = (
  schema: FormField[],
  data: Record<string, unknown> = {},
): FieldGroup[] => {
  const groups = groupFields(visibleFields(withoutFields(schema, CUSTOM_FIELDS), data));
  if (groups.length === 1 && groups[0].key === "room") return groups;
  for (const { key, after } of DRAWN_GROUPS) {
    if (groups.some((g) => g.key === key)) continue;
    const spec = ROOM_GROUPS.find((g) => g.key === key)!;
    const group: FieldGroup = { key, icon: spec.icon, schema: [], collapsed: spec.collapsed };
    // After the closest group before it in ROOM_GROUPS, or first.
    const order = ROOM_GROUPS.map((g) => g.key);
    const before = order.slice(0, order.indexOf(after) + 1).reverse();
    const at = before.map((k) => groups.findIndex((g) => g.key === k)).find((i) => i >= 0);
    groups.splice(at === undefined ? 0 : at + 1, 0, group);
  }
  return groups;
};

/** Drop empty values (cleared fields), as the integration expects them missing. */
export const cleanData = (data: Record<string, unknown>): Record<string, unknown> =>
  Object.fromEntries(
    Object.entries(data).filter(
      ([, v]) => v !== undefined && v !== null && v !== "" && !(Array.isArray(v) && v.length === 0),
    ),
  );
