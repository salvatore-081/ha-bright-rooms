// A room: its live status, contributions and presence sensor settings, and
// the form to add or edit it.

import { element } from "../define";
import { LitElement, type PropertyValues, css, html, nothing } from "lit";
import { property, state } from "lit/decorators.js";
import "../components/br-room-tile";
import "../components/br-entities-card";
import "../components/br-schedule-editor";
import "../components/br-switch";
import {
  errorText,
  fetchSchema,
  measureRoom,
  saveRoom,
  setContribution,
  stopMeasure,
} from "../api";
import { confirmDialog } from "../components/br-confirm";
import {
  type FormatContext,
  darkSource,
  formatAgo,
  formatLux,
  measureBlocker,
  measureText,
  rejectionText,
} from "../format";
import {
  CUSTOM_FIELDS,
  type FieldGroup,
  cleanData,
  fieldApplies,
  formCallbacks,
  localizeSelects,
  nestErrors,
  splitErrors,
  zoneFormGroups,
} from "../form";
import { type HelpTexts, fetchHelp } from "../help";
import { navigate, notify, panelPath } from "../nav";
import {
  normalizeBands,
  roomValues,
  scheduleSaveError,
  scheduleValid,
  serializeBands,
  validateSchedule,
} from "../schedule";
import { shared, tokens } from "../styles";
import { entityName, zoneLabel, zoneLabels } from "../zones";
import type {
  Band,
  FormField,
  HomeAssistant,
  LightSnapshot,
  RoomSnapshot,
  Snapshot,
} from "../types";
import { confirmDelete } from "./br-view-rooms";

/** A contribution typed in the panel: a non-negative number, or null when not valid. */
export const parseContribution = (text: string): number | null => {
  const trimmed = text.trim().replace(",", ".");
  if (!/^\d+(\.\d+)?$/.test(trimmed)) return null;
  return Math.round(Number(trimmed));
};

@element("br-room-editor")
export class BrRoomEditor extends LitElement {
  @property({ attribute: false }) hass!: HomeAssistant;
  @property({ attribute: false }) snapshot!: Snapshot;
  @property({ attribute: false }) ctx!: FormatContext;
  @property({ attribute: false }) roomId?: string;
  @property({ type: Boolean }) formReady = false;

  @state() private _schema?: FormField[];
  @state() private _data: Record<string, unknown> = {};
  @state() private _errors: Record<string, string> = {};
  /** The time bands being edited (saved with the rest of the room). */
  @state() private _bands: Band[] = [];
  @state() private _showBandErrors = false;
  @state() private _loadError?: string;
  @state() private _saving = false;
  /** Contributions being typed, by light. */
  @state() private _edits: Record<string, string> = {};
  @state() private _busyLight?: string;
  /** Groups opened or closed by the user (the others follow their default). */
  @state() private _toggled = new Set<string>();
  @state() private _measureBusy = false;
  /** Help of the fields and sections, from the integration's translations. */
  @state() private _help: HelpTexts = {};
  private _loadedFor?: string;

  static styles = [
    tokens,
    shared,
    css`
      :host {
        display: block;
        max-width: 1100px;
        margin: 0 auto;
      }
      .header {
        display: flex;
        align-items: center;
        gap: 8px;
        margin: 0 0 16px;
      }
      .header h1 {
        flex: 1;
        margin: 0;
        font-size: 1.5rem;
        font-weight: 400;
      }
      .layout {
        display: grid;
        grid-template-columns: minmax(0, 1fr) 360px;
        gap: var(--br-gap);
        align-items: start;
      }
      .layout.new {
        grid-template-columns: minmax(0, 720px);
        justify-content: center;
      }
      .side,
      .forms {
        display: grid;
        /* A track that can shrink: long entity names in a card must not
           widen the column (and scroll the page sideways). */
        grid-template-columns: minmax(0, 1fr);
        gap: var(--br-gap);
        min-width: 0;
      }
      .side > *,
      .forms > * {
        min-width: 0;
      }
      .section h2 {
        display: flex;
        align-items: center;
        gap: 10px;
        margin: 0;
        padding: 16px 16px 0;
        font-size: 1rem;
        font-weight: 500;
      }
      .section h2 ha-icon {
        color: var(--br-muted);
      }
      .section h2 button.fold {
        flex: 1;
        display: flex;
        align-items: center;
        gap: 10px;
        padding: 0;
        border: none;
        background: none;
        color: inherit;
        font: inherit;
        text-align: left;
        cursor: pointer;
        border-radius: 8px;
      }
      .section h2 button.fold:focus-visible {
        outline: 2px solid var(--br-primary);
        outline-offset: 2px;
      }
      .section h2 .chevron {
        margin-left: auto;
        transition: transform 0.15s;
      }
      .section.open h2 .chevron {
        transform: rotate(180deg);
      }
      .section.closed h2 {
        padding-bottom: 16px;
      }
      .measure {
        display: grid;
        gap: 8px;
        padding: 0 16px 8px;
      }
      .measure .row {
        display: flex;
        align-items: center;
        gap: 8px;
        flex-wrap: wrap;
      }
      .rejection {
        color: var(--br-warning);
        font-size: 0.85rem;
      }
      .section .card-content {
        padding-top: 8px;
      }
      .hint {
        margin: 4px 0 0;
        color: var(--br-muted);
        font-size: 0.9rem;
        line-height: 1.5;
      }
      .actions {
        position: sticky;
        bottom: 0;
        display: flex;
        gap: 8px;
        flex-wrap: wrap;
        padding: 12px 0;
        border-top: 1px solid var(--br-border);
        background: var(--primary-background-color, #fafafa);
      }
      .neighbors-custom {
        display: grid;
        gap: 14px;
        padding-top: 8px;
      }
      .switch-row {
        display: flex;
        align-items: flex-start;
        gap: 12px;
      }
      fieldset {
        border: 0;
        margin: 0;
        padding: 0;
      }
      legend {
        padding: 0;
        margin-bottom: 6px;
      }
      .zone-chips {
        display: flex;
        flex-wrap: wrap;
        gap: 6px;
      }
      .zone-toggle {
        min-height: 32px;
        padding: 0 12px;
        border-radius: 16px;
        border: 1px solid var(--br-border);
        background: transparent;
        color: var(--br-text);
        font: inherit;
        font-size: 0.9rem;
        cursor: pointer;
      }
      .zone-toggle[aria-pressed="true"] {
        background: var(--br-primary);
        border-color: var(--br-primary);
        color: var(--br-on-primary);
      }
      .zone-toggle:focus-visible {
        outline: 2px solid var(--br-primary);
        outline-offset: 2px;
      }
      .in-use {
        font-size: 0.9rem;
      }
      .in-use ha-icon {
        --mdc-icon-size: 18px;
        color: var(--br-muted);
        margin-right: 6px;
        vertical-align: -3px;
      }
      [hidden] {
        display: none;
      }
      .contribution {
        display: grid;
        gap: 6px;
        padding: 10px 16px;
      }
      .contribution + .contribution {
        border-top: 1px solid var(--br-border);
      }
      .contribution .lname {
        font-weight: 500;
      }
      .contribution .meta {
        color: var(--br-muted);
        font-size: 0.85rem;
      }
      .contribution .edit {
        display: flex;
        align-items: center;
        gap: 8px;
        flex-wrap: wrap;
      }
      .contribution input {
        width: 6em;
        min-height: 36px;
        box-sizing: border-box;
        padding: 0 8px;
        border-radius: 8px;
        border: 1px solid var(--br-border);
        background: transparent;
        color: var(--br-text);
        font: inherit;
      }
      .contribution input:focus-visible {
        outline: 2px solid var(--br-primary);
        outline-offset: 1px;
      }
      .contribution .btn {
        min-height: 32px;
        padding: 0 12px;
      }
      .sensors br-entities-card {
        margin-top: 8px;
      }
      @media (max-width: 900px) {
        .layout {
          grid-template-columns: minmax(0, 1fr);
        }
        .side {
          order: -1;
        }
      }
    `,
  ];

  protected willUpdate(changed: PropertyValues) {
    const key = this.roomId ?? "new";
    if ((changed.has("roomId") || changed.has("hass")) && this._loadedFor !== key && this.hass) {
      this._loadedFor = key;
      this._load();
    }
  }

  private async _load() {
    this._schema = undefined;
    this._errors = {};
    this._loadError = undefined;
    this._edits = {};
    fetchHelp(this.hass, this.hass.language || "en").then((help) => (this._help = help));
    try {
      const form = await fetchSchema(this.hass, this.roomId);
      this._schema = form.schema;
      const { schedule, ...values } = form.values;
      this._data = values;
      this._bands = normalizeBands(schedule);
      this._showBandErrors = false;
    } catch (err) {
      this._loadError = errorText(err, this.ctx.t);
    }
  }

  private get _room(): RoomSnapshot | undefined {
    return this.roomId ? this.snapshot.rooms.find((r) => r.id === this.roomId) : undefined;
  }

  render() {
    const { t } = this.ctx;
    const room = this._room;
    const title = this.roomId ? (room?.name ?? t("editor.unknown")) : t("editor.new_title");
    return html`
      <div class="header">
        <button
          class="icon-btn"
          aria-label=${t("common.back")}
          title=${t("common.back")}
          @click=${this._back}
        >
          <ha-icon icon="mdi:arrow-left"></ha-icon>
        </button>
        <h1>${title}</h1>
      </div>
      ${
        this.roomId && !room && this._loadError
          ? html`<div class="error-box">${t("editor.not_found")}</div>`
          : html`<div class="layout ${room ? "" : "new"}">
              <div class="forms">${this._form()}</div>
              ${
                room
                  ? html`<div class="side">
                      <br-room-tile .room=${room} .ctx=${this.ctx} .link=${false}></br-room-tile>
                      ${this._contributions(room)} ${this._sensors(room)}
                    </div>`
                  : nothing
              }
            </div>`
      }
    `;
  }

  private _form() {
    const { t } = this.ctx;
    if (this._loadError) return html`<div class="error-box">${this._loadError}</div>`;
    if (!this._schema || !this.formReady)
      return html`<div class="card card-content muted">
        ${this.formReady || !this._schema ? t("panel.loading") : t("editor.form_unavailable")}
      </div>`;
    const cb = formCallbacks(t);
    const { base, fields } = splitErrors(this._errors);
    const groups = zoneFormGroups(localizeSelects(this._schema, t), this._data);
    return html`
      ${base ? html`<div class="error-box">${cb.computeError(base)}</div>` : nothing}
      ${this._hiddenErrors(fields)} ${groups.map((group) => this._group(group, fields))}
      ${this._schedule(fields)}
      <div class="actions">
        <button class="btn filled" ?disabled=${this._saving} @click=${this._save}>
          <ha-icon icon="mdi:content-save-outline"></ha-icon>${t("common.save")}
        </button>
        <button class="btn" ?disabled=${this._saving} @click=${this._back}>
          ${t("common.cancel")}
        </button>
        <span class="spacer"></span>
        ${
          this.roomId
            ? html`<button class="btn danger" ?disabled=${this._saving} @click=${this._delete}>
                <ha-icon icon="mdi:delete-outline"></ha-icon>${t("common.delete")}
              </button>`
            : nothing
        }
      </div>
    `;
  }

  /** Errors of fields that are not shown (they do not apply now), listed above the form. */
  private _hiddenErrors(fields: Record<string, string>) {
    const { t } = this.ctx;
    const cb = formCallbacks(t);
    const hidden = Object.entries(fields).filter(
      ([name]) =>
        !name.startsWith("schedule") &&
        !CUSTOM_FIELDS.includes(name) &&
        this._schema?.some((f) => f.name === name) &&
        !fieldApplies(name, this._data),
    );
    if (!hidden.length) return nothing;
    return html`<div class="error-box hidden-errors">
      ${hidden.map(
        ([name, error]) => html`<div>${t(`field.${name}`)}: ${cb.computeError(error)}</div>`,
      )}
    </div>`;
  }

  /** A group of the form is open: by default unless collapsed; always with an error in it. */
  private _isOpen(group: FieldGroup, fields: Record<string, string>): boolean {
    const own = group.schema.some((f) => f.name in fields);
    const drawn =
      (group.key === "nearby" && ("neighbor_zones" in fields || "auto_neighbors" in fields)) ||
      (group.key === "advanced" && "auto_other_lights" in fields);
    if (own || drawn) return true;
    return Boolean(group.collapsed) === this._toggled.has(group.key);
  }

  private _toggleGroup(key: string) {
    const next = new Set(this._toggled);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    this._toggled = next;
  }

  private _group(group: FieldGroup, fields: Record<string, string>) {
    const { t } = this.ctx;
    const cb = formCallbacks(t, this._help);
    const open = this._isOpen(group, fields);
    const title = t(`section.${group.key}`);
    const icon = html`<ha-icon .icon=${group.icon}></ha-icon>`;
    const help = this._help[`section:${group.key}`];
    const bodyId = `group-${group.key}`;
    return html`<div class="card section ${group.key} ${open ? "open" : "closed"}">
      <h2>
        ${
          group.collapsed
            ? html`<button
                class="fold"
                aria-expanded=${open ? "true" : "false"}
                aria-controls=${bodyId}
                @click=${() => this._toggleGroup(group.key)}
              >
                ${icon}${title}<ha-icon class="chevron" icon="mdi:chevron-down"></ha-icon>
              </button>`
            : html`${icon}${title}`
        }
      </h2>
      ${
        open
          ? html`<div id=${bodyId}>
              ${help ? html`<div class="card-content hint">${help}</div>` : nothing}
              ${group.key === "nearby" ? this._neighbors(fields) : nothing}
              ${group.key === "advanced" && fieldApplies("auto_other_lights", this._data) ? this._otherLights() : nothing}
              <div class="card-content" ?hidden=${group.schema.length === 0}>
                <ha-form
                  .hass=${this.hass}
                  .data=${this._data}
                  .schema=${group.schema}
                  .error=${nestErrors(group.schema, fields)}
                  .computeLabel=${cb.computeLabel}
                  .computeHelper=${cb.computeHelper}
                  .computeError=${cb.computeError}
                  .localizeValue=${cb.localizeValue}
                  .disabled=${this._saving}
                  @value-changed=${this._changed}
                ></ha-form>
              </div>
            </div>`
          : nothing
      }
    </div>`;
  }

  /** A switch drawn by the editor, with the field's label and help. */
  private _switchField(name: string, checked: boolean, detail: unknown) {
    const { t } = this.ctx;
    return html`<div class="switch-row">
      <br-switch
        class=${name.replaceAll("_", "-")}
        .checked=${checked}
        .label=${t(`field.${name}`)}
        .disabled=${this._saving}
        @change=${(ev: CustomEvent<{ checked: boolean }>) =>
          (this._data = { ...this._data, [name]: ev.detail.checked })}
      ></br-switch>
      <div>
        <div>${t(`field.${name}`)}</div>
        ${this._help[name] ? html`<div class="hint">${this._help[name]}</div>` : nothing} ${detail}
      </div>
    </div>`;
  }

  /** Nearby presence: the other zones of this area, zones of other areas, the sensors in use. */
  private _neighbors(fields: Record<string, string>) {
    const { t } = this.ctx;
    const cb = formCallbacks(t);
    const area = this._data.area as string | undefined;
    const zones = this.snapshot.rooms.filter((z) => z.id !== this.roomId);
    const sameArea = zones.filter((z) => z.area_id === area);
    const others = zones.filter((z) => z.area_id !== area);
    const labels = zoneLabels(this.snapshot);
    const auto = this._data.auto_neighbors !== false;
    const chosen = (this._data.neighbor_zones as string[] | undefined) ?? [];
    const unknown = chosen.filter((id) => !others.some((z) => z.id === id));
    const error = fields.neighbor_zones ?? fields.auto_neighbors;
    const effective = this._room?.neighbors?.effective;
    return html`<div class="card-content neighbors-custom">
      ${this._switchField(
        "auto_neighbors",
        auto,
        html`<div class="hint auto-list">
          ${
            sameArea.length
              ? sameArea.map((z) => z.name).join(", ")
              : t(area ? "neighbors.auto_none" : "neighbors.auto_no_area")
          }
        </div>`,
      )}
      <fieldset class="other-zones">
        <legend>${t("field.neighbor_zones")}</legend>
        ${
          this._help.neighbor_zones
            ? html`<div class="hint">${this._help.neighbor_zones}</div>`
            : nothing
        }
        ${
          others.length || unknown.length
            ? html`<div class="zone-chips">
                ${[...others.map((z) => z.id), ...unknown].map(
                  (id) =>
                    html`<button
                      class="zone-toggle"
                      aria-pressed=${chosen.includes(id) ? "true" : "false"}
                      ?disabled=${this._saving}
                      @click=${() => this._toggleNeighbor(id)}
                    >
                      ${labels[id] ?? t("neighbors.unknown_zone")}
                    </button>`,
                )}
              </div>`
            : html`<div class="hint">${t("neighbors.zones_none")}</div>`
        }
      </fieldset>
      ${error ? html`<div class="error-box">${cb.computeError(error)}</div>` : nothing}
      ${
        effective
          ? html`<div class="in-use">
              <ha-icon icon="mdi:account-multiple-check-outline"></ha-icon>${t("neighbors.in_use", {
                names: effective.length
                  ? effective.map((id) => entityName(this.hass, id)).join(", ")
                  : t("neighbors.in_use_none"),
              })}
            </div>`
          : nothing
      }
    </div>`;
  }

  /** Other lights: those of the other zones of this area, and those in use. */
  private _otherLights() {
    const { t } = this.ctx;
    const area = this._data.area as string | undefined;
    const sameArea = this.snapshot.rooms.filter((z) => z.id !== this.roomId && z.area_id === area);
    const lights = sameArea.flatMap((z) => z.lights.map((l) => l.name));
    const auto = this._data.auto_other_lights !== false;
    const effective = this._room?.other_lights?.effective;
    return html`<div class="card-content neighbors-custom other-lights">
      ${this._switchField(
        "auto_other_lights",
        auto,
        html`<div class="hint auto-lights">
          ${
            lights.length
              ? lights.join(", ")
              : t(area ? "other_lights.auto_none" : "neighbors.auto_no_area")
          }
        </div>`,
      )}
      ${
        effective
          ? html`<div class="in-use">
              <ha-icon icon="mdi:lightbulb-group-outline"></ha-icon>${t("other_lights.in_use", {
                names: effective.length
                  ? effective.map((id) => entityName(this.hass, id)).join(", ")
                  : t("neighbors.in_use_none"),
              })}
            </div>`
          : nothing
      }
    </div>`;
  }

  private _toggleNeighbor(id: string) {
    const chosen = (this._data.neighbor_zones as string[] | undefined) ?? [];
    const next = chosen.includes(id) ? chosen.filter((z) => z !== id) : [...chosen, id];
    this._data = { ...this._data, neighbor_zones: next };
  }

  private _schedule(fields: Record<string, string>) {
    const { t } = this.ctx;
    const room = this._room;
    return html`<div class="card section schedule">
      <h2><ha-icon icon="mdi:tune-vertical"></ha-icon>${t("section.schedule")}</h2>
      <div class="card-content hint">${t("section_help.schedule")}</div>
      <div class="card-content">
        <br-schedule-editor
          .ctx=${this.ctx}
          .hass=${this.hass}
          .formReady=${this.formReady}
          .rooms=${this.snapshot.rooms.map((r) => ({ id: r.id, name: zoneLabel(this.snapshot, r.id) }))}
          .roomId=${this.roomId}
          .bands=${this._bands}
          .activeBand=${room?.active_band ?? null}
          .roomValues=${{
            ...roomValues(this._data),
            zone_sensors: room?.neighbors?.effective ?? roomValues(this._data).zone_sensors,
          }}
          .brightnessMode=${(this._data.brightness_mode as string | undefined) || "keep"}
          .saveError=${scheduleSaveError(fields)}
          .showErrors=${this._showBandErrors}
          .disabled=${this._saving}
          @bands-changed=${(ev: CustomEvent<{ bands: Band[] }>) => (this._bands = ev.detail.bands)}
        ></br-schedule-editor>
      </div>
    </div>`;
  }

  /** Contributions and measuring, from the saved settings of the zone. */
  private _contributions(room: RoomSnapshot) {
    const { t } = this.ctx;
    const source = darkSource(room);
    return html`<div class="card section contributions">
      <h2><ha-icon icon="mdi:lightbulb-on-outline"></ha-icon>${t("contrib.title")}</h2>
      ${
        source === "sensor"
          ? html`<div class="card-content hint">${t("contrib.hint")}</div>
              ${this._measure(room)} ${room.lights.map((light) => this._contribution(room, light))}`
          : html`<div class="card-content hint">${t(`contrib.unused_${source}`)}</div>`
      }
      <div style="height:6px"></div>
    </div>`;
  }

  /** "Measure lights": progress, last result, or why it is not possible. */
  private _measure(room: RoomSnapshot) {
    const { t } = this.ctx;
    const blocker = measureBlocker(room);
    const running = room.measure?.running === true;
    const status = measureText(room, this.ctx);
    const minutes = Math.max(
      1,
      Math.ceil((room.lights.length * 2 * (this.snapshot.settings?.settle_seconds ?? 75)) / 60),
    );
    return html`<div class="measure">
      <div class="row">
        ${
          running
            ? html`<button
                class="btn measure-stop"
                ?disabled=${this._measureBusy}
                @click=${() => this._stopMeasure(room)}
              >
                <ha-icon icon="mdi:stop"></ha-icon>${t("measure.stop")}
              </button>`
            : html`<button
                class="btn measure-start"
                ?disabled=${this._measureBusy || blocker !== null}
                @click=${() => this._startMeasure(room)}
              >
                <ha-icon icon="mdi:ruler"></ha-icon>${t("measure.button")}
              </button>`
        }
        ${status ? html`<span class="measure-status" role="status">${status}</span>` : nothing}
      </div>
      <div class="hint">${blocker ? t(`measure.${blocker}`) : t("measure.hint", { minutes })}</div>
    </div>`;
  }

  private async _startMeasure(room: RoomSnapshot) {
    const { t } = this.ctx;
    const ok = await confirmDialog(this.renderRoot as ShadowRoot, {
      title: t("measure.confirm_title", { room: room.name }),
      text: t("measure.confirm_text"),
      confirm: t("measure.button"),
      cancel: t("common.cancel"),
    });
    if (!ok) return;
    this._measureBusy = true;
    try {
      await measureRoom(this.hass, room.id);
    } catch (err) {
      notify(this, errorText(err, t));
    } finally {
      this._measureBusy = false;
    }
  }

  private async _stopMeasure(room: RoomSnapshot) {
    this._measureBusy = true;
    try {
      await stopMeasure(this.hass, room.id);
    } catch (err) {
      notify(this, errorText(err, this.ctx.t));
    } finally {
      this._measureBusy = false;
    }
  }

  private _contribution(room: RoomSnapshot, light: LightSnapshot) {
    const { t } = this.ctx;
    const typed = this._edits[light.entity_id];
    const value = typed ?? (light.contribution === null ? "" : String(light.contribution));
    const parsed = typed === undefined ? undefined : parseContribution(typed);
    const busy = this._busyLight === light.entity_id;
    const meta =
      light.contribution === null
        ? t("contrib.not_learned")
        : [
            t("contrib.samples", { n: light.samples }),
            light.updated ? t("contrib.updated", { when: formatAgo(light.updated, this.ctx) }) : "",
          ]
            .filter(Boolean)
            .join(" · ");
    const id = `c-${light.entity_id}`;
    const rejection = rejectionText(light, t);
    const blocking = room.blocked_by?.includes(light.entity_id) ?? false;
    return html`<div class="contribution">
      <label class="lname" for=${id}>${light.name}</label>
      <div class="meta">
        ${light.contribution === null ? nothing : html`${formatLux(light.contribution, this.ctx.language)} · `}${meta}
      </div>
      ${blocking ? html`<div class="rejection blocking">${t("contrib.blocking")}</div>` : nothing}
      ${rejection ? html`<div class="rejection">${rejection}</div>` : nothing}
      <div class="edit">
        <input
          id=${id}
          inputmode="numeric"
          .value=${value}
          placeholder="—"
          aria-invalid=${parsed === null ? "true" : "false"}
          ?disabled=${busy}
          @input=${(ev: InputEvent) =>
            (this._edits = {
              ...this._edits,
              [light.entity_id]: (ev.target as HTMLInputElement).value,
            })}
          @keydown=${(ev: KeyboardEvent) => {
            if (ev.key === "Enter" && parsed !== null && parsed !== undefined)
              this._setContribution(room, light, parsed);
          }}
        />
        <span class="muted">lx</span>
        <button
          class="btn"
          ?disabled=${busy || parsed === null || parsed === undefined || parsed === light.contribution}
          @click=${() => this._setContribution(room, light, parsed ?? null)}
        >
          ${t("common.save")}
        </button>
        <button
          class="btn"
          ?disabled=${busy || light.contribution === null}
          @click=${() => this._measureAgain(room, light)}
        >
          <ha-icon icon="mdi:refresh"></ha-icon>${t("contrib.measure_again")}
        </button>
      </div>
    </div>`;
  }

  private _sensors(room: RoomSnapshot) {
    const { t } = this.ctx;
    return html`<div class="card section sensors">
      <h2><ha-icon icon="mdi:motion-sensor"></ha-icon>${t("sensors.title")}</h2>
      <div class="card-content">
        ${
          room.sensor_entities.length
            ? html`<div class="hint">${t("sensors.hint")}</div>
                <br-entities-card
                  .hass=${this.hass}
                  .entities=${room.sensor_entities}
                  .unavailable=${t("sensors.unavailable")}
                ></br-entities-card>`
            : html`<div class="hint">${t("sensors.none")}</div>`
        }
      </div>
    </div>`;
  }

  private async _setContribution(room: RoomSnapshot, light: LightSnapshot, value: number | null) {
    const { t } = this.ctx;
    this._busyLight = light.entity_id;
    try {
      await setContribution(this.hass, room.id, light.entity_id, value);
      const edits = { ...this._edits };
      delete edits[light.entity_id];
      this._edits = edits;
      notify(
        this,
        value === null
          ? t("toast.contribution_reset", { light: light.name })
          : t("toast.contribution_saved", { light: light.name }),
      );
    } catch (err) {
      notify(this, errorText(err, t));
    } finally {
      this._busyLight = undefined;
    }
  }

  private async _measureAgain(room: RoomSnapshot, light: LightSnapshot) {
    const { t } = this.ctx;
    const ok = await confirmDialog(this.renderRoot as ShadowRoot, {
      title: t("confirm.measure_title", { light: light.name }),
      text: t("confirm.measure_text"),
      confirm: t("contrib.measure_again"),
      cancel: t("common.cancel"),
    });
    if (ok) await this._setContribution(room, light, null);
  }

  private _changed(ev: CustomEvent<{ value: Record<string, unknown> }>) {
    this._data = { ...this._data, ...ev.detail.value };
    for (const [key, value] of Object.entries(ev.detail.value))
      if (value === undefined) delete this._data[key];
  }

  private async _save() {
    const { t } = this.ctx;
    if (!scheduleValid(validateSchedule(this._bands))) {
      this._showBandErrors = true;
      notify(this, t("band_error.fix_first"));
      return;
    }
    this._saving = true;
    try {
      const data = { ...cleanData(this._data), schedule: serializeBands(this._bands) };
      const res = await saveRoom(this.hass, data, this.roomId);
      if (res.errors) {
        this._errors = res.errors;
        return;
      }
      this._errors = {};
      notify(this, t(this.roomId ? "toast.room_saved" : "toast.room_added"));
      if (this.roomId) this._load();
      else if (res.room_id) navigate(panelPath(`/rooms/${res.room_id}`), true);
      else navigate(panelPath("/rooms"));
    } catch (err) {
      this._errors = { base: errorText(err, t) };
    } finally {
      this._saving = false;
    }
  }

  private async _delete() {
    const room = this._room;
    if (!this.roomId) return;
    const deleted = await confirmDelete(
      this,
      this.hass,
      { id: this.roomId, name: room?.name ?? "" },
      this.ctx,
    );
    if (deleted) navigate(panelPath("/rooms"), true);
  }

  private _back() {
    navigate(panelPath("/rooms"));
  }
}

declare global {
  interface HTMLElementTagNameMap {
    "br-room-editor": BrRoomEditor;
  }
}
