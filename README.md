# Bright Rooms

A Home Assistant integration that switches your lights with **presence sensors** and the **ambient light**, measured without the lights' own contribution.

Most presence automations either ignore daylight or are fooled by their own lamp: the lamp raises the illuminance sensor, the automation decides it is bright and turns the lamp off. Bright Rooms learns how many lux each light adds to the illuminance sensor and subtracts it, so it knows the **ambient light**. It turns the lights on when someone arrives in the dark, gives a warning before turning them off when nobody is left, and turns them off when it gets bright enough.

> **Status: early development.** The rules and the integration are covered by automated tests. Feedback and issues are welcome.

## Concepts

- A **light zone** ("zone" below) is a group of lights switched by its own presence sensors, with its own settings and rules. Each zone belongs to a Home Assistant **area**; an area can have several zones, for example the desk and the sofa of an open-plan living room, each with its own presence sensor. Nothing is configured on an area: it gets a device with an **Automatic (all zones)** switch.
- **Presence sensors**: motion, occupancy or presence sensors. The zone is occupied while at least one is on.
- **Door and window sensors**: an opening turns the lights on at once and counts as presence for a while. Use them alone (a closet or a pantry) or with presence sensors (a balcony: the door turns the light on as you step out, an outdoor motion sensor keeps it on while you are there).
- **Nearby presence**: while someone is detected nearby, the lights wait longer before turning off, because people move to the next zone and come back. By default the other zones of the same area count as nearby; you can add nearby zones of other areas (the kitchen of an open-plan kitchen and living room) and extra sensors (a hallway).
- **Ambient light** = the illuminance sensor's reading minus the contributions of the zone's lights that are on (scaled by their brightness). **Dark** and **bright** use two thresholds, so a passing cloud does not switch the lights.
- **Contribution**: how many lux a light adds to the illuminance sensor at full brightness. Learned automatically, measured on demand, or typed by hand.
- **Manually** means a change made by anyone but Bright Rooms: a switch, an app, a voice assistant or another automation. Manual choices win.

## How it works

- **Turning on** (*Turn on automatically*): *When dark* turns the lights on when someone arrives and it is dark (or there is no reading); *At every arrival* whatever the light; *Never (turn off only)* leaves turning on to you, and Bright Rooms only turns the lights off. With *When dark*, *Also turn on when it gets dark* turns the lights on at dusk if someone is already there and every light is off. An optional *Turn-on delay* waits for continuous presence.
- **Brightness at turn-on**: *Keep the light's own* sends no brightness, so a lamp comes back at its last level or at the level another integration (such as Adaptive Lighting) sets; *Follow the ambient light* dims the lights in the dark and turns them on at full brightness with some daylight. A rule can set a fixed brightness.
- **Dark and bright from**: *This zone's illuminance sensor* (the ambient light described above), *Another light zone* (a zone without a sensor next to one that has it) or *The sun's elevation* (a zone without a sensor, such as a hallway; dark below the chosen elevation, bright 1° above it). Without any source a zone counts as dark.
- **Turning off when the zone empties**: Bright Rooms waits (*Delay after the zone empties*, longer while there is nearby presence), dims the dimmable lights as a warning, then turns everything off. If someone comes back during the warning, the lights return to their brightness; if someone comes back within 10 seconds after the lights went off, they come back on as they were. A light turned on manually in an empty zone is turned off the same way, unless *Keep manually turned-on lights on until someone leaves* is on: then it waits for the next departure.
- **Turning off when it gets bright** (*Turn off when it gets bright*): when it goes from dark to bright and stays bright for some minutes, the lights go off, also with people in the zone. A light turned on manually when it is already bright stays on.
- **Doors and windows**: an opening counts as presence for *Presence time after an opening* (5 minutes by default; a new opening restarts it), so a door left open turns the lights off after that time. With *Closing the door means the zone is empty* (on by default), closing the door empties the zone and its lights go off after the delay: right for a closet you leave closing the door. Turn it off where people close the door behind them and stay inside, such as a bathroom; if they stay long, add a presence sensor.
- **Your choices win**: a light turned off manually while the zone is occupied stays off until the next arrival; a change during the warning cancels the turn-off. A brightness change of a light that stays on (by you or by another integration) is not treated as turning it on manually.
- **Rules**: each zone can have up to 8 rules that change some settings while their conditions hold. Conditions: a time window and days (*evenings, 20:00–23:00*), dark or bright in this or another zone, and the state of an entity (*`input_boolean.guests` is `on`*). Changes: the turn-on delay, the delay after the zone empties, the extra wait and the sensors for nearby presence, a fixed brightness, and *Don't turn on automatically*. The first rule that holds wins; outside the rules the zone's own settings apply. Rules are edited in the panel.
- **Lights that drop out**: if a command fails or a light does not follow, Bright Rooms tries again (three times, 10 s apart) and shows *Command failed* until it works. A light that comes back gets what the zone wanted.
- **Learning the contributions**: every time a light is switched (by Bright Rooms or manually) with little daylight and nothing else changing, Bright Rooms compares the illuminance before and after. Measurements that look wrong are discarded; the zone page says why. **Measure lights** on the zone page measures every light by itself on demand: it turns the zone's lights off, turns each one on at full brightness, reads the sensor, and puts the lights back as they were.
- **Ambient light on hold**: after a light changes, the ambient light is held for the settling time, because illuminance sensors report late. It is also held while a light that is on has no contribution yet: the panel then says *Ambient light on hold: ‹light› has no contribution yet*, and the zone cannot turn off for brightness until you measure that light or type its value.
- **After a restart** Bright Rooms never turns lights on because of the states it finds. A zone found empty with its lights on gets the usual turn-off once the presence sensors have been available for 30 seconds.

## Requirements

- Home Assistant 2026.10 or later.
- Presence sensors (mmWave sensors work best: they see people sitting still) or door and window sensors.
- Recommended: an illuminance sensor for each zone, placed where its lamps reach it. Zones without one can take dark and bright from another zone or from the sun.

## Panel

Bright Rooms adds a **Bright Rooms** panel to the sidebar (administrators only), in English and Italian:

- **Overview**: the areas with their light zones; a tile per zone with its status, presence, ambient light with the dark and bright thresholds, the lights and their brightness, a countdown to the next step, the active rule and the last action with its reason.
- **Light zones**: add, edit and delete zones, grouped by area. A zone page shows its live status, its settings and rules, the **contributions** of its lights (type a value, learn it again, or **Measure lights**), why the last measurement of a light was discarded, and the **settings of its presence sensors** (sensitivity, clear time, ranges: the sensors' own controls, shown in place).
- **Settings**: settling time and how contributions are learned.

## Card

The **Bright Rooms card** (`custom:bright-rooms-card`) shows the areas and light zones in compact form on any dashboard, with a visual editor. It needs no resource to be added by hand.

```yaml
type: custom:bright-rooms-card
title: Lights            # optional
rooms: [01J..., 01J...]  # optional: which areas and light zones (all by default)
```

## Installation

### Marketplace (HACS)

1. Open the Marketplace, menu (⋮) → **Custom repositories**.
2. Add `https://github.com/salvatore-081/ha-bright-rooms` as an **Integration**.
3. Install **Bright Rooms** and restart Home Assistant.

Install a release: the panel and the card are built when a release is published and ship only in its zip (`bright_rooms.zip`). Installed from a commit, the integration works without them.

### Manual

Download `bright_rooms.zip` from the latest release, unpack it into `config/custom_components/bright_rooms` and restart Home Assistant.

## Configuration

1. **Settings → Devices & services → Add integration → Bright Rooms**.
2. In the **Bright Rooms** panel, add a light zone for each group of lights: a name, its area, its lights and presence sensors, and how it gets dark and bright. The other sections (doors and windows, nearby presence, brightness, advanced) are optional.
3. Press **Measure lights** on the zone page one evening, or let Bright Rooms learn the contributions over a few evenings, or type the values.

Light zones and settings can also be managed from the integration page (**Add light zone**, **Configure**): both edit the same configuration.

Zone settings, by section:

| Setting | Default | Meaning |
|---|---|---|
| **Presence** | | |
| Turn-on delay | 0 s | Continuous presence needed before the lights turn on |
| **Doors and windows** | | |
| Door and window sensors | none | An opening counts as presence; a zone needs at least one presence or door and window sensor |
| Presence time after an opening | 300 s | A new opening restarts it |
| Closing the door means the zone is empty | on | Off where the door is closed with someone inside |
| **Nearby presence** | | |
| Other zones in this area count as nearby | on | Their presence sensors make turning off wait longer |
| Nearby zones in other areas / Extra nearby sensors | none | More nearby presence |
| Longest extra wait for nearby presence | 150 s | After that, nearby presence no longer holds the lights |
| **Turning on, dark and bright** | | |
| Turn on automatically | When dark | When dark, At every arrival, or Never (turn off only) |
| Also turn on when it gets dark | on | With *When dark*, someone already in the zone and every light off |
| Dark and bright from | This zone's illuminance sensor | Or another light zone, or the sun's elevation |
| Dark below sun elevation | 3° | With the sun; bright 1° above |
| Dark below / Bright above | 40 / 80 lx | Ambient light thresholds; in between the zone keeps its state |
| Turn off when it gets bright / Turn off after bright for | on / 10 min | Only when it goes from dark to bright |
| **Brightness** | | |
| Brightness at turn-on | Keep the light's own | Or follow the ambient light |
| Minimum brightness | 100 % | Up to *Minimum brightness up to* (10 lx); full from *Full brightness from* (200 lx) |
| **Turning off** | | |
| Delay after the zone empties | 30 s | Before the warning; the sensor's own clear time comes on top |
| Warning: dim to / Warning: dimmed for | 30 % / 10 s | 100 % or 0 s: no warning |
| Keep manually turned-on lights on until someone leaves | off | Instead of turning them off after the delay |
| **Advanced** | | |
| Lights of other zones in this area reach the sensor / Other lights the sensor sees | on / none | A change of one of them discards a measurement |
| Minimum off time before turning back on | 0 s | For bulbs that misbehave when switched quickly |
| Turn-off fade | 3 s | Dimmable lights |

Zones saved with an older version keep their behaviour: the brightness follows the ambient light, and "turn on only when dark" becomes *When dark* or *At every arrival*.

## Entities

For each area with light zones (device "Bright Rooms ‹area name›"):

| Entity | Description |
|---|---|
| `switch.…_automatic` | **Automatic (all zones)**: Bright Rooms on or off in every zone of the area; on when any zone is on |

For each light zone (device "Bright Rooms ‹zone name›", in its area, under the area's device):

| Entity | Description |
|---|---|
| `switch.…_automatic` | **Automatic**: Bright Rooms on or off in the zone; turning it off stops what is in progress and leaves the lights as they are |
| `sensor.…_ambient_light` | **Ambient light** without the zone's own lights (lx); attributes: `raw` (sensor reading), `held` |
| `binary_sensor.…_dark` | **Dark**: on when dark; unknown without a reading |
| `sensor.…_status` | **Status**: `disabled` (Automatic off), `off`, `on`, `waiting` (to turn off), `dimmed`; attributes: last action (including `failed`), reason, when, detail of a failure, active rule, next step |
| `sensor.…_contribution_‹light›` | **Contribution** of each light (lx, diagnostic); attributes: number of measurements, last update |

## Development

Backend:

```bash
uv venv --python 3.14
uv pip install "pytest-homeassistant-custom-component==0.13.375"
uv run --no-project pytest -q
```

The ambient light, the darkness hysteresis, the brightness curve and the checks of a measurement live in `ambient.py` as pure functions, without Home Assistant, and are tested on their own. `engine.py` runs one engine per light zone on state changes and timers.

Frontend (Lit and TypeScript, built with Vite into `custom_components/bright_rooms/frontend/`):

```bash
cd frontend
npm ci --ignore-scripts
npm run lint && npm run typecheck && npm test
npm run build
```

The panel talks to the integration through its WebSocket API (`websocket_api.py`, commands `bright_rooms/*`; the contract is in `DESIGN.md`); the forms are the integration's own schemas, shown with Home Assistant's `ha-form`.

## Acknowledgements

The panel and its release follow the model of [RoomMind](https://github.com/snazzybean/roommind) (MIT, Copyright (c) 2026 SnazzyBean), as in [Tidy Rooms](https://github.com/salvatore-081/ha-tidy-rooms): a sidebar panel and a dashboard card registered by the integration itself, a Lit frontend bundled with Vite and shipped in the release zip built by CI. Two small pieces are adapted from its code: loading Home Assistant's `ha-form` in a panel opened directly (`frontend/src/load-ha-elements.ts`; RoomMind credits the technique to alarmo and scheduler-card) and the filter that keeps only the card's strings in its bundle (`frontend/vite.card.config.ts`).

## License

MIT
