"""Runtime engine: one RoomEngine per room, owned by the entry's engine."""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_BRIGHTNESS_PCT,
    ATTR_SUPPORTED_COLOR_MODES,
    ATTR_TRANSITION,
    brightness_supported,
)
from homeassistant.components.light import DOMAIN as LIGHT_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    EntityCategory,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Context,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.util import dt as dt_util

from .ambient import (
    LightReading,
    Member,
    Rejection,
    ambient_light,
    brightness_pct,
    light_fraction,
    measure_group,
    must_hold,
    next_dark,
    next_sun_dark,
    own_light,
    parse_lux,
)
from .const import (
    BRIGHTNESS_AMBIENT,
    CONF_AREA,
    CONF_AUTO_NEIGHBORS,
    CONF_AUTO_OTHER_LIGHTS,
    CONF_BRIGHT_ABOVE,
    CONF_BRIGHT_MINUTES,
    CONF_BRIGHTNESS_DARK_LUX,
    CONF_BRIGHTNESS_FULL_LUX,
    CONF_BRIGHTNESS_MIN,
    CONF_BRIGHTNESS_MODE,
    CONF_DARK_BELOW,
    CONF_DARK_SOURCE,
    CONF_DARK_ZONE,
    CONF_DIM_PERCENT,
    CONF_DIM_WAIT,
    CONF_EMPTY_WAIT,
    CONF_ILLUMINANCE_SENSOR,
    CONF_KEEP_MANUAL,
    CONF_LEARN_AMBIENT_MAX,
    CONF_LEARN_MIN_PREVIOUS,
    CONF_LEARN_WEIGHT,
    CONF_LIGHTS,
    CONF_MIN_OFF_SECONDS,
    CONF_NAME,
    CONF_NEIGHBOR_ZONES,
    CONF_OFF_WHEN_BRIGHT,
    CONF_ON_DELAY,
    CONF_ON_WHEN_DARK,
    CONF_OTHER_LIGHTS,
    CONF_PASSAGE_CLOSE_ENDS,
    CONF_PASSAGE_SENSORS,
    CONF_PASSAGE_WAIT,
    CONF_PRESENCE_SENSORS,
    CONF_SCHEDULE,
    CONF_SETTLE_SECONDS,
    CONF_SUN_ELEVATION,
    CONF_TRANSITION,
    CONF_TURN_ON,
    CONF_ZONE_SENSORS,
    CONF_ZONE_WAIT,
    DARK_SENSOR,
    DARK_SUN,
    DARK_WAIT_MARGIN,
    DARK_ZONE,
    DIM_TRANSITION,
    DOMAIN,
    GOAL_ATTEMPTS,
    GOAL_RETRY_SECONDS,
    LEARN_GROUP_SECONDS,
    LEARN_QUIET_BEFORE,
    REENTRY_SECONDS,
    ROOM_DEFAULTS,
    STARTUP_GRACE,
    SUBENTRY_ROOM,
    SUN_HYSTERESIS,
    TURN_ON_ALWAYS,
    TURN_ON_NEVER,
    TURN_ON_WHEN_DARK,
    Action,
    Reason,
    Status,
)
from .schedule import Band, active_band, next_boundary
from .schema import room_config, room_title, settings
from .store import BrightRoomsStore, Contribution

_LOGGER = logging.getLogger(__name__)

_BAD = (STATE_UNAVAILABLE, STATE_UNKNOWN)
SUN_ENTITY = "sun.sun"
# Domains of the presence sensors' own settings shown in the panel.
SENSOR_SETTING_DOMAINS = ("number", "select", "switch", "button")
# A state that matches what Bright Rooms asked for, reported without its
# context up to this long after the end of the transition, is still ours:
# Home Assistant keeps an entity's context for 5 s, some lights report later.
EXPECT_SECONDS = 5


def update_signal(entry_id: str) -> str:
    """Dispatcher signal sent when anything of an entry changes."""
    return f"{DOMAIN}_{entry_id}_update"


def room_signal(room_id: str) -> str:
    """Dispatcher signal sent when a room changes."""
    return f"{DOMAIN}_{room_id}_room_update"


def _iso(value: datetime | None) -> str | None:
    return dt_util.as_local(value).isoformat() if value else None


def _available(state: State | None) -> bool:
    return state is not None and state.state not in _BAD


@dataclass(frozen=True, slots=True)
class RoomConfig:
    """Settings of a room (subentry data with defaults)."""

    area_id: str
    presence_sensors: tuple[str, ...]
    passage_sensors: tuple[str, ...]
    passage_wait: float
    passage_close_ends: bool
    keep_manual: bool
    zone_sensors: tuple[str, ...]
    auto_neighbors: bool
    neighbor_zones: tuple[str, ...]
    lights: tuple[str, ...]
    illuminance_sensor: str | None
    other_lights: tuple[str, ...]
    auto_other_lights: bool
    on_delay: float
    turn_on: str
    brightness_mode: str
    dark_source: str
    dark_zone: str | None
    sun_elevation: float
    dark_below: float
    bright_above: float
    off_when_bright: bool
    on_when_dark: bool
    bright_minutes: float
    min_off_seconds: float
    brightness_min: float
    brightness_dark_lux: float
    brightness_full_lux: float
    empty_wait: float
    zone_wait: float
    dim_percent: float
    dim_wait: float
    transition: float
    schedule: tuple[Band, ...] = ()

    @property
    def only_when_dark(self) -> bool:
        """Turning on depends on the dark state."""
        return self.turn_on == TURN_ON_WHEN_DARK

    @classmethod
    def from_data(cls, data: dict[str, Any]) -> RoomConfig:
        """Read a room's subentry data."""
        d = {**ROOM_DEFAULTS, **data}
        turn_on = data.get(CONF_TURN_ON)
        if turn_on is None and "only_when_dark" in data:  # saved before 0.4.0
            turn_on = TURN_ON_WHEN_DARK if data["only_when_dark"] else TURN_ON_ALWAYS
        return cls(
            area_id=d[CONF_AREA],
            presence_sensors=tuple(d.get(CONF_PRESENCE_SENSORS) or ()),
            passage_sensors=tuple(d.get(CONF_PASSAGE_SENSORS) or ()),
            passage_wait=float(d[CONF_PASSAGE_WAIT]),
            passage_close_ends=bool(d[CONF_PASSAGE_CLOSE_ENDS]),
            keep_manual=bool(d[CONF_KEEP_MANUAL]),
            zone_sensors=tuple(d.get(CONF_ZONE_SENSORS) or ()),
            auto_neighbors=bool(d[CONF_AUTO_NEIGHBORS]),
            neighbor_zones=tuple(d.get(CONF_NEIGHBOR_ZONES) or ()),
            lights=tuple(d.get(CONF_LIGHTS) or ()),
            illuminance_sensor=d.get(CONF_ILLUMINANCE_SENSOR) or None,
            other_lights=tuple(d.get(CONF_OTHER_LIGHTS) or ()),
            auto_other_lights=bool(d[CONF_AUTO_OTHER_LIGHTS]),
            on_delay=float(d[CONF_ON_DELAY]),
            turn_on=str(turn_on or ROOM_DEFAULTS[CONF_TURN_ON]),
            brightness_mode=str(d[CONF_BRIGHTNESS_MODE]),
            dark_source=str(d[CONF_DARK_SOURCE]),
            dark_zone=d.get(CONF_DARK_ZONE) or None,
            sun_elevation=float(d[CONF_SUN_ELEVATION]),
            dark_below=float(d[CONF_DARK_BELOW]),
            bright_above=float(d[CONF_BRIGHT_ABOVE]),
            off_when_bright=bool(d[CONF_OFF_WHEN_BRIGHT]),
            on_when_dark=bool(d[CONF_ON_WHEN_DARK]),
            bright_minutes=float(d[CONF_BRIGHT_MINUTES]),
            min_off_seconds=float(d[CONF_MIN_OFF_SECONDS]),
            brightness_min=float(d[CONF_BRIGHTNESS_MIN]),
            brightness_dark_lux=float(d[CONF_BRIGHTNESS_DARK_LUX]),
            brightness_full_lux=float(d[CONF_BRIGHTNESS_FULL_LUX]),
            empty_wait=float(d[CONF_EMPTY_WAIT]),
            zone_wait=float(d[CONF_ZONE_WAIT]),
            dim_percent=float(d[CONF_DIM_PERCENT]),
            dim_wait=float(d[CONF_DIM_WAIT]),
            transition=float(d[CONF_TRANSITION]),
            schedule=tuple(_bands(d.get(CONF_SCHEDULE) or [])),
        )


def _bands(raw: list[Any]) -> list[Band]:
    bands = []
    for item in raw:
        try:
            bands.append(Band.from_data(item))
        except KeyError, TypeError, ValueError:
            _LOGGER.warning("Ignoring an invalid time band: %s", item)
    return bands


@dataclass(slots=True)
class Reentry:
    """Lights an empty room's turn-off switched off: back on if someone returns."""

    lights: dict[str, int | None]  # light -> brightness to restore (None: just on)
    until: datetime  # end of the window
    in_flight: bool = True  # the lights have not all reported off yet
    arrived: bool = False  # someone came back while in flight


@dataclass(frozen=True, slots=True)
class LastAction:
    """The last thing a room did, or decided not to do."""

    action: Action
    reason: Reason
    at: datetime
    detail: str | None = None  # why a command failed

    def as_dict(self) -> dict[str, Any]:
        """JSON-ready."""
        return {
            "action": self.action.value,
            "reason": self.reason.value,
            "at": _iso(self.at),
            "detail": self.detail,
        }


@dataclass(slots=True)
class OffSequence:
    """Turning off an empty room: zone wait, empty wait, dimmed warning."""

    phase: str = "empty"  # "zone", "empty" or "dimmed"
    zone_until: datetime | None = None  # end of the longest zone wait
    zone_timed_out: bool = False
    deadline: datetime | None = None
    remembered: dict[str, int] = field(
        default_factory=dict
    )  # brightness before dimming
    # Zone sensors of the current wait (read when the wait starts).
    zone_sensors: tuple[str, ...] = ()


@dataclass(slots=True)
class Calibration:
    """Measuring every light of a zone on its own, on demand."""

    lights: list[str]  # in order
    restore: dict[str, int | None]  # lights on at the start -> brightness
    index: int = 0
    light: str | None = None  # being measured now
    before: float | None = None


@dataclass(slots=True)
class Goal:
    """What the room's lights should be after Bright Rooms' last decision."""

    state: str  # STATE_ON or STATE_OFF
    reason: Reason
    # Brightness (0-255) of dimmable lights that go back to a known level.
    brightness: dict[str, int] = field(default_factory=dict)
    attempts: int = 0
    failed: bool = False  # a failure was recorded: record the success too
    warned: bool = False


@dataclass(slots=True)
class Measurement:
    """A contribution measurement in progress: lights switched together."""

    turned_on: bool
    started: datetime
    context_id: str | None
    before: float | None
    members: dict[str, float] = field(default_factory=dict)  # light -> fraction


class RoomEngine:
    """Switches the lights of one room."""

    def __init__(
        self,
        hass: HomeAssistant,
        parent: BrightRoomsEngine,
        subentry_id: str,
        title: str,
        data: dict[str, Any],
    ) -> None:
        """Read the configuration."""
        self.hass = hass
        self.parent = parent
        self.subentry_id = subentry_id
        self.title = title
        self.data = dict(data)
        self.cfg = RoomConfig.from_data(self.data)
        self.enabled = True
        self.occupied: bool | None = None
        self.zone_occupied = False
        self.raw_lux: float | None = None
        self.ambient: int | None = None
        self.held = False
        self.dark: bool | None = None
        self.last_action: LastAction | None = None
        self._hold_until: datetime | None = None
        self._timers: dict[str, CALLBACK_TYPE] = {}
        self._pending_on = False
        self._seq: OffSequence | None = None
        self._bright_deadline: datetime | None = None
        self._measurement: Measurement | None = None
        # A turn-on waiting for an undecided dark state: since when, and why.
        self._dark_wait_since: datetime | None = None
        self._dark_wait_reason: Reason | None = None
        self._goal: Goal | None = None
        self._reentry: Reentry | None = None
        # A light was turned off by someone else since the last arrival seen
        # (true at start: no arrival seen yet).
        self._off_by_someone_else = True
        self._startup_check = False
        # End of the window of presence opened by a passage sensor.
        self._passage_until: datetime | None = None
        # A light was turned on by someone else while the zone was not occupied.
        self._manual_on = False
        # Measuring every light on demand, and the result of the last one.
        self._cal: Calibration | None = None
        self._cal_result: tuple[str, datetime] | None = None
        # Why the last measurement of each light was discarded.
        self._rejections: dict[str, str] = {}
        self._last_change: dict[str, datetime] = {}
        self._own_contexts: deque[str] = deque(maxlen=64)
        self._expect: dict[str, tuple[str, datetime]] = {}
        self._unsub: CALLBACK_TYPE | None = None

    # ----------------------------------------------------------------- setup

    @callback
    def start(self) -> None:
        """Read the current states and start listening; nothing is switched."""
        now = dt_util.utcnow()
        self.occupied = self._occupancy()
        self.raw_lux = self._raw()
        self._update_ambient(now, initial=True)
        self.zone_occupied = self._zone()
        cfg = self.cfg
        # Lights found on in an empty zone: as if turned on by hand.
        self._manual_on = (
            cfg.keep_manual and self.occupied is not True and bool(self._lights_on())
        )
        watched = {
            *cfg.presence_sensors,
            *cfg.passage_sensors,
            *self._all_zone_sensors(),
            *cfg.lights,
            *self._other_lights,
        }
        if self._lux_sensor:
            watched.add(self._lux_sensor)
        if cfg.dark_source == DARK_SUN:
            watched.add(SUN_ENTITY)
        watched.update(self._rule_entities())
        self._unsub = async_track_state_change_event(
            self.hass, sorted(watched), self._on_state
        )
        self._startup_check = True
        self._check_startup()
        self._schedule_band_refresh()

    @callback
    def stop(self) -> None:
        """Stop listening and cancel every timer (lights are left as they are)."""
        if self._unsub:
            self._unsub()
            self._unsub = None
        for cancel in self._timers.values():
            cancel()
        self._timers.clear()

    # ---------------------------------------------------------------- timers

    def _schedule(self, name: str, delay: float, action: Callable[[], None]) -> None:
        self._cancel(name)
        if delay <= 0:
            action()
            return

        @callback
        def fire(_now: datetime) -> None:
            self._timers.pop(name, None)
            action()
            self.parent.notify(self)

        self._timers[name] = async_call_later(self.hass, delay, fire)

    def _cancel(self, name: str) -> None:
        if cancel := self._timers.pop(name, None):
            cancel()

    # ---------------------------------------------------------------- inputs

    def _occupancy(self) -> bool | None:
        """Occupied: a presence sensor on, or a passage window open.

        None (nothing started or stopped by it) when every presence sensor is
        unavailable, or, in a zone with passage sensors only, every passage
        sensor; an open window is occupied all the same.
        """
        if self._passage_until is not None:
            return True
        cfg = self.cfg
        states = [self.hass.states.get(e) for e in cfg.presence_sensors]
        valid = [s for s in states if _available(s)]
        if any(s.state == STATE_ON for s in valid):
            return True
        if cfg.presence_sensors:
            return False if valid else None
        if any(_available(self.hass.states.get(e)) for e in cfg.passage_sensors):
            return False
        return None

    def _presence_on(self) -> bool:
        return any(
            (s := self.hass.states.get(e)) is not None and s.state == STATE_ON
            for e in self.cfg.presence_sensors
        )

    def neighbors(self) -> dict[str, list[str]]:
        """Nearby presence: the zone's neighbouring sensors, by origin.

        `auto`: presence sensors of the other zones of the same area (with
        `auto_neighbors`); `manual_zones`: the zones chosen as neighbours;
        `sensors`: the zone's own extra list (`zone_sensors`); `effective`:
        all of them, without this zone's own presence sensors and repeats.
        """
        cfg = self.cfg
        zones = self.parent.rooms
        auto: list[str] = []
        if cfg.auto_neighbors:
            for zone in zones.values():
                if zone is not self and zone.cfg.area_id == cfg.area_id:
                    auto.extend(zone.cfg.presence_sensors)
        manual = [z for z in cfg.neighbor_zones if z in zones and z != self.subentry_id]
        from_manual = [e for z in manual for e in zones[z].cfg.presence_sensors]
        own = set(cfg.presence_sensors)
        effective = [
            e
            for e in dict.fromkeys([*auto, *from_manual, *cfg.zone_sensors])
            if e not in own
        ]
        return {
            "auto": list(dict.fromkeys(e for e in auto if e not in own)),
            "manual_zones": manual,
            "sensors": list(cfg.zone_sensors),
            "effective": effective,
        }

    def other_lights(self) -> dict[str, list[str]]:
        """Lights the illuminance sensor may see besides the zone's own.

        A change of one of them during a measurement discards it. `auto`:
        the lights of the other zones of the same area (with
        `auto_other_lights`); `manual`: the zone's `other_lights`;
        `effective`: both, without the zone's own lights and repeats.
        """
        cfg = self.cfg
        own = set(cfg.lights)
        auto: list[str] = []
        if cfg.auto_other_lights:
            for zone in self.parent.rooms.values():
                if zone is not self and zone.cfg.area_id == cfg.area_id:
                    auto.extend(zone.cfg.lights)
        auto = [e for e in dict.fromkeys(auto) if e not in own]
        return {
            "auto": auto,
            "manual": list(cfg.other_lights),
            "effective": [
                e for e in dict.fromkeys([*auto, *cfg.other_lights]) if e not in own
            ],
        }

    @property
    def _other_lights(self) -> set[str]:
        return set(self.other_lights()["effective"])

    def _all_zone_sensors(self) -> set[str]:
        """The room's zone sensors and those of its bands."""
        sensors = set(self.neighbors()["effective"])
        for band in self.cfg.schedule:
            sensors.update(band.zone_sensors or ())
        return sensors

    def _zone_sensors_now(self) -> tuple[str, ...]:
        """Those of the wait in progress, else the effective ones now."""
        if self._seq is not None and self._seq.phase in ("zone", "empty"):
            return self._seq.zone_sensors
        return tuple(self.effective()["zone_sensors"])

    def _zone(self, sensors: tuple[str, ...] | None = None) -> bool:
        return any(
            (s := self.hass.states.get(e)) is not None and s.state == STATE_ON
            for e in (self._zone_sensors_now() if sensors is None else sensors)
        )

    @property
    def _lux_sensor(self) -> str | None:
        """The illuminance sensor, when the zone's daylight comes from it."""
        cfg = self.cfg
        return cfg.illuminance_sensor if cfg.dark_source == DARK_SENSOR else None

    def _rule_entities(self) -> set[str]:
        return {b.entity for b in self.cfg.schedule if b.entity}

    def _raw(self) -> float | None:
        if not self._lux_sensor:
            return None
        state = self.hass.states.get(self._lux_sensor)
        return parse_lux(state.state) if state is not None else None

    def dimmable(self, entity_id: str, state: State | None = None) -> bool:
        """Whether a light supports brightness."""
        state = state or self.hass.states.get(entity_id)
        modes = state.attributes.get(ATTR_SUPPORTED_COLOR_MODES) if state else None
        if modes is None:
            entry = er.async_get(self.hass).async_get(entity_id)
            modes = (
                (entry.capabilities or {}).get(ATTR_SUPPORTED_COLOR_MODES)
                if entry
                else None
            )
        return brightness_supported(modes)

    def _reading(self, entity_id: str) -> LightReading:
        state = self.hass.states.get(entity_id)
        on = state is not None and state.state == STATE_ON
        return LightReading(
            available=_available(state),
            on=on,
            fraction=light_fraction(
                state.attributes.get(ATTR_BRIGHTNESS) if on and state else None,
                self.dimmable(entity_id, state),
            ),
            contribution=self.contribution(entity_id).value,
        )

    def _lights_on(self) -> list[str]:
        return [
            e
            for e in self.cfg.lights
            if (s := self.hass.states.get(e)) is not None and s.state == STATE_ON
        ]

    def contribution(self, entity_id: str) -> Contribution:
        """A light's learned contribution."""
        return self.parent.store.contribution(self.subentry_id, entity_id)

    # ---------------------------------------------------------------- events

    @callback
    def _on_state(self, event: Event[EventStateChangedData]) -> None:
        entity_id = event.data["entity_id"]
        old, new = event.data["old_state"], event.data["new_state"]
        now = dt_util.utcnow()
        cfg = self.cfg
        if entity_id in cfg.lights:
            self._on_light(entity_id, old, new, event.context, now)
        elif entity_id in self._other_lights and _light_change(old, new):
            self._last_change[entity_id] = now
            self._drop_measurement(Rejection.OTHER_LIGHT_CHANGED)
            if self._cal is not None and _light_change(old, new) in (
                "switch",
                "brightness",
            ):
                self._cal_finish("stopped", restore=False)
        if entity_id == self._lux_sensor:
            self.raw_lux = parse_lux(new.state) if new is not None else None
            self._update_ambient(now)
        if entity_id == SUN_ENTITY and cfg.dark_source == DARK_SUN:
            self._update_ambient(now)
        if entity_id in self._rule_entities():
            self.zone_occupied = self._zone()
        if entity_id in cfg.presence_sensors:
            self._on_presence(now)
        if entity_id in cfg.passage_sensors:
            self._on_passage(old, new, now)
        if entity_id in self._all_zone_sensors():
            self._on_zone(now)
        self._check_empty_lights_on(now)
        self.parent.notify(self)

    def _check_empty_lights_on(self, now: datetime) -> None:
        """An empty room with a light on gets the normal turn-off sequence.

        Covers a light back from unavailable already on, one turned on by
        someone else or by a wall switch, and a departure seen while the
        lights were unavailable. Not while something else is in progress: a
        sequence, a pending turn-on, a turn-off still being retried or in
        flight, or the startup grace.
        """
        goal = self._goal
        if (
            not self.enabled
            or self._cal is not None
            or self.occupied is not False
            or self._seq is not None
            or self._pending_on
            or self._startup_check
            or (self.cfg.keep_manual and self._manual_on)
            or (goal is not None and goal.state == STATE_OFF and not goal.warned)
            or (self._reentry is not None and self._reentry.in_flight)
            or not self._lights_on()
        ):
            return
        self._seq = OffSequence()
        self._sequence_wait(now)

    def _on_light(
        self,
        entity_id: str,
        old: State | None,
        new: State | None,
        context: Context | None,
        now: datetime,
    ) -> None:
        kind = _light_change(old, new)
        if kind is None:
            return
        prior = self._last_change.get(entity_id)
        self._last_change[entity_id] = now
        if self._cal is not None:
            if kind in ("switch", "brightness") and not self._is_ours(
                entity_id, new, context, now
            ):
                self._cal_finish("stopped", restore=False)
            elif kind != "unavailable":
                return  # our own steps: no learning, goals or sequences
        if kind == "switch" and old is not None and new is not None:
            self._measure_switch(entity_id, old, new, context, prior, now)
        elif self._measurement is not None:
            self._drop_measurement(
                Rejection.LIGHT_CHANGED
                if entity_id in self._measurement.members
                else Rejection.OTHER_LIGHT_CHANGED
            )
        # Hold the ambient light only when the lamp's output may have changed:
        # a light that becomes available again (an integration starting up, a
        # dropped connection) only tells its state.
        if kind in ("switch", "brightness"):
            self._start_hold(now)
        if kind in ("switch", "brightness") and not self._is_ours(
            entity_id, new, context, now
        ):
            if new is not None and new.state == STATE_OFF and self.occupied is True:
                self._off_by_someone_else = True
            if (
                kind == "switch"
                and new is not None
                and new.state == STATE_ON
                and self.occupied is not True
            ):
                self._manual_on = True
            # Another integration adjusting the level during the empty wait does
            # not stop the turn-off; during the warning someone wants light.
            if not (
                kind == "brightness"
                and self._seq is not None
                and self._seq.phase != "dimmed"
            ):
                self._changed_by_someone_else(now)
        if not self._lights_on():
            self._manual_on = False
            if self._seq is not None:
                self._end_sequence()
        self._update_ambient(now)
        if kind == "available":
            self._on_light_back(entity_id)
        self._check_reentry(now)
        self._check_goal_reached(now)

    def _is_ours(
        self, entity_id: str, new: State | None, context: Context | None, now: datetime
    ) -> bool:
        if context is not None and context.id in self._own_contexts:
            return True
        # A turn-off still in flight when someone came back.
        r = self._reentry
        if (
            r is not None
            and r.in_flight
            and entity_id in r.lights
            and new is not None
            and new.state == STATE_OFF
        ):
            return True
        # A command that raised or reported late but took effect after all.
        if self._goal is not None and new is not None and new.state == self._goal.state:
            return True
        expected = self._expect.get(entity_id)
        return (
            expected is not None
            and new is not None
            and now <= expected[1]
            and new.state == expected[0]
        )

    def _changed_by_someone_else(self, now: datetime) -> None:
        # Someone is looking after the lights: no turn-off after a restart.
        self._end_startup_check()
        self._clear_goal()  # their choice wins
        self._reentry = None
        if self._seq is not None:
            # Someone took over: leave every light as it is now.
            self._end_sequence()
        if self._pending_on:
            self._cancel_pending_on()
            self._record(Action.SKIPPED_ON, Reason.CHANGED_BY_SOMEONE_ELSE, now)

    def _on_presence(self, now: datetime) -> None:
        previous, self.occupied = self.occupied, self._occupancy()
        if previous is False and self.occupied is True:
            self._end_startup_check()
            self._on_arrival(now)
        elif previous is True and self.occupied is False:
            self._end_startup_check()
            self._on_leave(now)
        else:
            if self.occupied is not True:
                self._cancel_pending_on()
            self._check_startup()
        self._check_goal_reason()

    def _on_passage(self, old: State | None, new: State | None, now: datetime) -> None:
        """A door or window: an opening opens a window of presence.

        Only transitions seen while running count (not to or from
        unavailable). A closing ends the window with `passage_close_ends`, and
        is then a departure even when the zone was already empty (a light
        turned on by hand goes off as at the end of a stay).
        """
        opened = (
            old is not None
            and new is not None
            and old.state == STATE_OFF
            and new.state == STATE_ON
        )
        closed = (
            old is not None
            and new is not None
            and old.state == STATE_ON
            and new.state == STATE_OFF
        )
        if opened:
            was = self.occupied
            self._passage_until = now + timedelta(seconds=self.cfg.passage_wait)
            self._schedule("passage", self.cfg.passage_wait, self._passage_end)
            self._on_presence(now)
            if was is None:
                # Presence sensors unavailable: the opening is an arrival anyway.
                self._end_startup_check()
                self._on_arrival(now)
            return
        elif closed and self.cfg.passage_close_ends:
            self._passage_until = None
            self._cancel("passage")
            was = self.occupied
            self._on_presence(now)
            if was is not True and self.occupied is False and self._seq is None:
                self._end_startup_check()
                self._on_leave(now)
            return
        self._on_presence(now)

    @callback
    def _passage_end(self) -> None:
        """The window of presence of a passage is over."""
        self._passage_until = None
        self._on_presence(dt_util.utcnow())
        self._check_empty_lights_on(dt_util.utcnow())

    # --------------------------------------------------------------- startup

    def _check_startup(self) -> None:
        """Wait until every presence sensor has been available for a while."""
        if not self._startup_check:
            return
        if not all(
            _available(self.hass.states.get(e))
            for e in (*self.cfg.presence_sensors, *self.cfg.passage_sensors)
        ):
            self._cancel("startup")
            return
        if "startup" not in self._timers:
            self._schedule("startup", STARTUP_GRACE, self._startup_done)

    def _end_startup_check(self) -> None:
        self._startup_check = False
        self._cancel("startup")

    @callback
    def _startup_done(self) -> None:
        """Found empty with lights on after a start: turn off as usual."""
        self._startup_check = False
        if self.occupied is False and self._seq is None and not self._manual_on:
            self._on_leave(dt_util.utcnow())

    def _on_zone(self, now: datetime) -> None:
        self.zone_occupied = self._zone()
        seq = self._seq
        if seq is None or seq.phase == "dimmed":
            return
        if (
            seq.phase == "zone"
            and not self.zone_occupied
            or seq.phase == "empty"
            and self.zone_occupied
            and not seq.zone_timed_out
        ):
            self._sequence_wait(now)

    # --------------------------------------------------------------- turn on

    def _on_arrival(self, now: datetime) -> None:
        self._off_by_someone_else = False
        self._manual_on = False
        if self._cal is not None:
            return
        r = self._reentry
        if r is not None and self.enabled and now <= r.until:
            if r.in_flight:
                # Decided when the turn-off completes (_check_reentry).
                r.arrived = True
            else:
                self._restore_reentry()
            return
        self._reentry = None
        if self._seq is not None:
            self._cancel_sequence(now, restore=True)
            return
        if not self.enabled:
            self._record(Action.SKIPPED_ON, Reason.DISABLED, now)
            return
        self._pending_on = True
        self._schedule("on", self.effective(now)["on_delay"], self._try_turn_on)

    def _cancel_pending_on(self) -> None:
        self._pending_on = False
        self._dark_wait_since = None
        self._cancel("on")

    @property
    def dark_undecided(self) -> bool:
        """A reading exists but the ambient light is not known yet.

        Held after a light change with no earlier value, a light that is on
        with an unknown contribution, or unavailable. Without a reading the
        room simply counts as dark. A zone that takes its daylight from
        another is undecided when that one is; the sun is never undecided.
        """
        if self.cfg.dark_source == DARK_ZONE:
            other = self._dark_target()
            return other is not None and other.dark_undecided
        if self.cfg.dark_source == DARK_SUN:
            return False
        return self.raw_lux is not None and self.ambient is None

    def _on_became_dark(self) -> None:
        """Dark arrived with people already in the room: as if they came in now.

        No `on_delay` (the room is already occupied); only when every
        available light is off, so lights turned off by hand stay off.
        """
        cfg = self.cfg
        if (
            not (self.enabled and cfg.on_when_dark and cfg.only_when_dark)
            or self._turn_on_blocked()
            or self.occupied is not True
            or self._pending_on
            or self._seq is not None
        ):
            return
        states = [self.hass.states.get(e) for e in cfg.lights]
        available = [s for s in states if s is not None and _available(s)]
        if not available or any(s.state == STATE_ON for s in available):
            return
        self._pending_on = True
        self._schedule("on", 0, lambda: self._try_turn_on(Reason.BECAME_DARK))

    @callback
    def _try_turn_on(self, reason: Reason | None = None) -> None:
        """Turn the lights on if the room still wants them.

        `reason` None: someone came in (skips are recorded); otherwise the
        reason of the turn-on, and a skip is silent.
        """
        now = dt_util.utcnow()
        self._pending_on = False
        if not self.enabled or self.occupied is not True:
            return
        if self._turn_on_blocked():
            if reason is None and self.cfg.turn_on != TURN_ON_NEVER:
                self._record(Action.SKIPPED_ON, Reason.BLOCKED, now)
            return
        states = {e: self.hass.states.get(e) for e in self.cfg.lights}
        available = [e for e, s in states.items() if _available(s)]
        if not available:
            # Every light is unavailable: turn them on when they come back.
            if self.cfg.lights and not (self.cfg.only_when_dark and self.dark is False):
                self._goal = Goal(STATE_ON, reason or self._presence_reason())
            return
        if any(states[e].state == STATE_ON for e in available):  # type: ignore[union-attr]
            if reason is None:
                self._record(Action.SKIPPED_ON, Reason.LIGHTS_ALREADY_ON, now)
            return
        if self.cfg.only_when_dark and self.dark_undecided:
            # Wait for the ambient light (settling time), then decide; past the
            # limit an undecided room counts as dark, like one with no reading.
            since = self._dark_wait_since = self._dark_wait_since or now
            limit = float(self.parent.settings[CONF_SETTLE_SECONDS]) + DARK_WAIT_MARGIN
            left = limit - (now - since).total_seconds()
            if left > 0:
                self._pending_on = True
                self._dark_wait_reason = reason
                self._schedule("on", left, lambda: self._try_turn_on(reason))
                return
        self._dark_wait_since = None
        if self.cfg.only_when_dark and self.dark is False:
            if reason is None:
                self._record(Action.SKIPPED_ON, Reason.NOT_DARK, now)
            return
        ready = max(states[e].last_changed for e in available) + timedelta(  # type: ignore[union-attr]
            seconds=self.cfg.min_off_seconds
        )
        if ready > now:
            # Lamps that change tint when switched quickly: wait, then check again.
            self._pending_on = True
            self._schedule(
                "on", (ready - now).total_seconds(), lambda: self._try_turn_on(reason)
            )
            return
        self._turn_on(available, now, reason)

    def _turn_on_blocked(self) -> bool:
        """No automatic turn-on: `turn_on` never, a rule, or measuring."""
        return (
            self.cfg.turn_on == TURN_ON_NEVER
            or self._cal is not None
            or bool(self.effective()["block_on"])
        )

    def _presence_reason(self) -> Reason:
        return (
            Reason.PRESENCE_DARK if self.cfg.only_when_dark else Reason.PRESENCE_ALWAYS
        )

    def _turn_on(
        self, lights: list[str], now: datetime, reason: Reason | None = None
    ) -> None:
        reason = reason or self._presence_reason()
        self._set_goal(Goal(STATE_ON, reason), lights)
        self._record(Action.TURNED_ON, reason, now)

    # -------------------------------------------------------------- turn off

    def _on_leave(self, now: datetime) -> None:
        self._cancel_pending_on()
        self._manual_on = False
        if self._cal is not None:
            return
        if self._reentry is not None:
            self._reentry.arrived = False  # gone again before the lights went off
        if not self.enabled or not self._lights_on():
            return
        self._seq = OffSequence()
        self._sequence_wait(now)

    def _sequence_wait(self, now: datetime) -> None:
        """Zone wait while a zone sensor is on (within its limit), then empty wait."""
        seq = self._seq
        assert seq is not None
        eff = self.effective(now)
        empty_wait, zone_wait = eff["empty_wait"], eff["zone_wait"]
        seq.zone_sensors = tuple(eff["zone_sensors"])
        self.zone_occupied = self._zone(seq.zone_sensors)
        if self.zone_occupied and not seq.zone_timed_out:
            if seq.zone_until is None:
                seq.zone_until = now + timedelta(seconds=zone_wait)
            if seq.zone_until > now:
                seq.phase = "zone"
                seq.deadline = seq.zone_until
                self._schedule(
                    "seq", (seq.zone_until - now).total_seconds(), self._zone_timeout
                )
                return
            seq.zone_timed_out = True
        seq.phase = "empty"
        seq.deadline = now + timedelta(seconds=empty_wait)
        self._schedule("seq", empty_wait, self._sequence_dim)

    @callback
    def _zone_timeout(self) -> None:
        if self._seq is None:
            return
        self._seq.zone_timed_out = True
        self._sequence_wait(dt_util.utcnow())

    @callback
    def _sequence_dim(self) -> None:
        seq = self._seq
        if seq is None:
            return
        now = dt_util.utcnow()
        on = self._lights_on()
        if not on:
            self._end_sequence()
            return
        cfg = self.cfg
        if cfg.dim_percent < 100 and cfg.dim_wait > 0:
            for entity_id in on:
                state = self.hass.states.get(entity_id)
                brightness = state.attributes.get(ATTR_BRIGHTNESS) if state else None
                if not self.dimmable(entity_id, state) or not brightness:
                    continue
                seq.remembered[entity_id] = int(brightness)
                target = max(1, round(brightness * cfg.dim_percent / 100))
                self._call(
                    SERVICE_TURN_ON,
                    [entity_id],
                    {ATTR_BRIGHTNESS: target, ATTR_TRANSITION: DIM_TRANSITION},
                )
        if seq.remembered:
            seq.phase = "dimmed"
            seq.deadline = now + timedelta(seconds=cfg.dim_wait)
            self._record(Action.DIMMED, self._off_reason(seq), now)
            self._schedule("seq", cfg.dim_wait, self._sequence_off)
            return
        self._sequence_off()

    @callback
    def _sequence_off(self) -> None:
        seq = self._seq
        if seq is None:
            return
        self._end_sequence()
        now = dt_util.utcnow()
        lights: dict[str, int | None] = {}
        for entity_id in self._lights_on():
            state = self.hass.states.get(entity_id)
            brightness = state.attributes.get(ATTR_BRIGHTNESS) if state else None
            if entity_id in seq.remembered:
                brightness = seq.remembered[entity_id]
            lights[entity_id] = (
                int(brightness) if brightness and self.dimmable(entity_id) else None
            )
        if lights:
            # In flight at most as long as the command is retried.
            self._reentry = Reentry(
                lights,
                now
                + timedelta(
                    seconds=REENTRY_SECONDS + GOAL_RETRY_SECONDS * GOAL_ATTEMPTS
                ),
            )
        self._turn_off(self._off_reason(seq), now)

    @staticmethod
    def _off_reason(seq: OffSequence) -> Reason:
        return Reason.ZONE_TIMEOUT if seq.zone_timed_out else Reason.EMPTY

    def _end_sequence(self) -> None:
        self._seq = None
        self._cancel("seq")

    def _cancel_sequence(self, now: datetime, restore: bool) -> None:
        """Someone is back: dimmed lights go back to their brightness."""
        seq = self._seq
        self._end_sequence()
        if not restore or seq is None or seq.phase != "dimmed":
            return
        restored = False
        for entity_id, brightness in seq.remembered.items():
            state = self.hass.states.get(entity_id)
            if state is None or state.state != STATE_ON:
                continue
            self._call(
                SERVICE_TURN_ON,
                [entity_id],
                {ATTR_BRIGHTNESS: brightness, ATTR_TRANSITION: DIM_TRANSITION},
            )
            restored = True
        if restored:
            self._record(Action.RESTORED, Reason.PRESENCE_BACK, now)

    def _turn_off(self, reason: Reason, now: datetime) -> None:
        on = self._lights_on()
        if not on:
            return
        self._set_goal(Goal(STATE_OFF, reason), on)
        self._record(Action.TURNED_OFF, reason, now)

    @callback
    def _bright_off(self) -> None:
        self._bright_deadline = None
        if (
            not self.enabled
            or self._cal is not None
            or not self.cfg.off_when_bright
            or self.dark is not False
        ):
            return
        self._cancel_pending_on()
        self._end_sequence()
        self._reentry = None
        self._turn_off(Reason.BRIGHT, dt_util.utcnow())

    # --------------------------------------------------------------- ambient

    def _start_hold(self, now: datetime) -> None:
        settle = float(self.parent.settings[CONF_SETTLE_SECONDS])
        self._hold_until = now + timedelta(seconds=settle)

        def release() -> None:
            self._update_ambient(dt_util.utcnow())

        self._schedule("hold", settle, release)

    def _dark_target(self) -> RoomEngine | None:
        """The zone this one takes its daylight from (`dark_source` zone)."""
        if self.cfg.dark_source != DARK_ZONE or not self.cfg.dark_zone:
            return None
        other = self.parent.rooms.get(self.cfg.dark_zone)
        if other is None or other is self or other.cfg.dark_source == DARK_ZONE:
            return None
        return other

    def _sun_elevation(self) -> float | None:
        state = self.hass.states.get(SUN_ENTITY)
        if not _available(state):
            return None
        try:
            return float(state.attributes["elevation"])  # type: ignore[union-attr]
        except KeyError, TypeError, ValueError:
            return None

    def _update_ambient(self, now: datetime, initial: bool = False) -> None:
        cfg = self.cfg
        before = (self.ambient, self.held, self.dark)
        previous = self.dark
        if cfg.dark_source == DARK_ZONE:
            other = self._dark_target()
            self.raw_lux = None
            self.ambient = other.ambient if other else None
            self.held = other.held if other else False
            self.dark = other.dark if other else None
        elif cfg.dark_source == DARK_SUN:
            self.raw_lux, self.ambient, self.held = None, None, False
            self.dark = next_sun_dark(
                previous, self._sun_elevation(), cfg.sun_elevation, SUN_HYSTERESIS
            )
        else:
            readings = [self._reading(e) for e in cfg.lights]
            holding = self._hold_until is not None and now < self._hold_until
            if self.raw_lux is None:
                self.ambient, self.held = None, False
            elif holding or must_hold(readings):
                self.held = True
            else:
                self.ambient = ambient_light(self.raw_lux, own_light(readings))
                self.held = False
            self.dark = next_dark(
                previous, self.ambient, cfg.dark_below, cfg.bright_above
            )
        if initial:
            return
        if (self.ambient, self.held, self.dark) != before:
            self.parent.daylight_changed(self)
        if previous is True and self.dark is False:
            if self.enabled and self.cfg.off_when_bright:
                self._bright_deadline = now + timedelta(minutes=self.cfg.bright_minutes)
                self._schedule("bright", self.cfg.bright_minutes * 60, self._bright_off)
        elif self.dark is not False and self._bright_deadline is not None:
            self._bright_deadline = None
            self._cancel("bright")
        if previous is False and self.dark is True:
            self._on_became_dark()
        if previous is None and self.dark is not None and self._dark_wait_since:
            # Decided: the waiting turn-on applies the normal rules now.
            reason = self._dark_wait_reason
            self._schedule("on", 0, lambda: self._try_turn_on(reason))
        if previous != self.dark:
            self._check_goal_reason()
            # Bands (of this room or of others) may depend on this room's light.
            self.zone_occupied = self._zone()
            self.parent.dark_changed(self)

    # -------------------------------------------------------------- learning

    def _may_measure(self, old: State, prior: datetime | None, now: datetime) -> bool:
        """The light was unchanged long enough before this change."""
        settings = self.parent.settings
        lasted = (now - old.last_updated).total_seconds()
        quiet_since = now - timedelta(seconds=LEARN_QUIET_BEFORE)
        return lasted >= float(settings[CONF_LEARN_MIN_PREVIOUS]) and (
            prior is None or prior < quiet_since
        )

    def _measure_switch(
        self,
        entity_id: str,
        old: State,
        new: State,
        context: Context | None,
        prior: datetime | None,
        now: datetime,
    ) -> None:
        """A light switched on or off: join the group being measured, or start one."""
        turned_on = new.state == STATE_ON
        lit = new if turned_on else old
        fraction = light_fraction(
            lit.attributes.get(ATTR_BRIGHTNESS), self.dimmable(entity_id, lit)
        )
        m = self._measurement
        if m is not None:
            together = (now - m.started).total_seconds() <= LEARN_GROUP_SECONDS or (
                context is not None and context.id == m.context_id
            )
            if entity_id not in m.members and m.turned_on == turned_on and together:
                if not self._may_measure(old, prior, now):
                    self._drop_measurement(Rejection.LIGHT_CHANGED)
                    return
                m.members[entity_id] = fraction
                self._schedule_measurement()
                return
            # Switched again, or another light on its own: not measurable.
            self._drop_measurement(
                None if entity_id in m.members else Rejection.OTHER_LIGHT_CHANGED
            )
        if not self._lux_sensor or not self._may_measure(old, prior, now):
            return
        quiet_since = now - timedelta(seconds=LEARN_QUIET_BEFORE)
        if any(
            at >= quiet_since
            for other, at in self._last_change.items()
            if other != entity_id
        ):
            _LOGGER.debug(
                "%s: %s not measured: %s",
                self.title,
                entity_id,
                Rejection.OTHER_LIGHT_CHANGED,
            )
            self._rejections[entity_id] = Rejection.OTHER_LIGHT_CHANGED.value
            return
        self._measurement = Measurement(
            turned_on=turned_on,
            started=now,
            context_id=context.id if context is not None else None,
            before=self.raw_lux,
            members={entity_id: fraction},
        )
        self._schedule_measurement()

    def _schedule_measurement(self) -> None:
        self._schedule(
            "measure",
            float(self.parent.settings[CONF_SETTLE_SECONDS]),
            self._finish_measurement,
        )

    def _drop_measurement(self, why: Rejection | None) -> None:
        m, self._measurement = self._measurement, None
        self._cancel("measure")
        if m is not None and why is not None:
            _LOGGER.debug("%s: %s not measured: %s", self.title, list(m.members), why)
            for entity_id in m.members:
                self._rejections[entity_id] = why.value

    @callback
    def _finish_measurement(self) -> None:
        m, self._measurement = self._measurement, None
        if m is None:
            return
        lights = list(m.members)
        current = [self.contribution(e) for e in lights]
        settings = self.parent.settings
        result = measure_group(
            turned_on=m.turned_on,
            before=m.before,
            after=self.raw_lux,
            others=own_light(
                self._reading(e) for e in self.cfg.lights if e not in m.members
            ),
            members=[
                Member(m.members[e], c.value)
                for e, c in zip(lights, current, strict=True)
            ],
            ambient_max=float(settings[CONF_LEARN_AMBIENT_MAX]),
            weight=float(settings[CONF_LEARN_WEIGHT]),
        )
        if isinstance(result, Rejection):
            _LOGGER.debug("%s: %s not measured: %s", self.title, lights, result)
            for entity_id in lights:
                self._rejections[entity_id] = result.value
            return
        now = dt_util.utcnow()
        for entity_id, c, value in zip(lights, current, result, strict=True):
            if value is None:
                continue
            self._rejections.pop(entity_id, None)
            _LOGGER.debug(
                "%s: %s contribution %s -> %s", self.title, entity_id, c.value, value
            )
            self.parent.store.set_contribution(
                self.subentry_id,
                entity_id,
                Contribution(value, c.samples + 1, _iso(now)),
            )
        self._update_ambient(now)

    # ------------------------------------------------------------- commands

    def _call(
        self,
        service: str,
        lights: list[str],
        data: dict[str, Any],
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        """Send a light command with Bright Rooms' own context."""
        context = Context()
        self._own_contexts.append(context.id)
        expected = STATE_ON if service == SERVICE_TURN_ON else STATE_OFF
        until = dt_util.utcnow() + timedelta(
            seconds=EXPECT_SECONDS + float(data.get(ATTR_TRANSITION, 0))
        )
        for entity_id in lights:
            self._expect[entity_id] = (expected, until)
        self.hass.async_create_task(
            self._async_call(
                service, {ATTR_ENTITY_ID: lights, **data}, context, on_error
            ),
            eager_start=False,
        )

    async def _async_call(
        self,
        service: str,
        data: dict[str, Any],
        context: Context,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        try:
            await self.hass.services.async_call(
                LIGHT_DOMAIN, service, data, blocking=True, context=context
            )
        except HomeAssistantError as err:
            _LOGGER.debug("%s: light.%s failed: %s", self.title, service, err)
            if on_error is not None:
                on_error(str(err) or type(err).__name__)
                self.parent.notify(self)

    def _record(
        self, action: Action, reason: Reason, now: datetime, detail: str | None = None
    ) -> None:
        self.last_action = LastAction(action, reason, now, detail)

    # -------------------------------------------------------------- re-entry

    def _check_reentry(self, now: datetime) -> None:
        """The turn-off in flight completed: open the window, or turn back on."""
        r = self._reentry
        if r is None or not r.in_flight:
            return
        if any(
            (s := self.hass.states.get(e)) is not None and s.state == STATE_ON
            for e in r.lights
        ):
            return
        r.in_flight = False
        r.until = now + timedelta(seconds=REENTRY_SECONDS)
        if r.arrived and self.occupied is True:
            self._restore_reentry()

    def _restore_reentry(self) -> None:
        """Someone came back right after the lights went off: back as they were."""
        r, self._reentry = self._reentry, None
        if r is None:
            return
        states = {e: self.hass.states.get(e) for e in r.lights}
        lights = [
            e for e, s in states.items() if s is not None and s.state == STATE_OFF
        ]
        if not lights:
            return
        ready = max(states[e].last_changed for e in lights) + timedelta(  # type: ignore[union-attr]
            seconds=self.cfg.min_off_seconds
        )
        self._cancel_pending_on()
        self._pending_on = True

        def turn_on() -> None:
            self._pending_on = False
            if not self.enabled or self.occupied is not True:
                return
            off = [
                e
                for e in lights
                if (s := self.hass.states.get(e)) is not None and s.state == STATE_OFF
            ]
            if not off:
                return
            goal = Goal(
                STATE_ON,
                Reason.PRESENCE_BACK,
                brightness={e: b for e, b in r.lights.items() if b is not None},
            )
            self._set_goal(goal, off)
            self._record(Action.TURNED_ON, Reason.PRESENCE_BACK, dt_util.utcnow())

        self._schedule("on", (ready - dt_util.utcnow()).total_seconds(), turn_on)

    # ---------------------------------------------------------------- bands

    def dark_of(self, room_id: str | None) -> bool | None:
        """Dark state of this room (None or its id) or of another room."""
        if room_id is None or room_id == self.subentry_id:
            return self.dark
        other = self.parent.rooms.get(room_id)
        return other.dark if other is not None else None

    def active_band(self, now: datetime | None = None) -> Band | None:
        """The room's band active now, if any."""
        return active_band(
            self.cfg.schedule,
            dt_util.as_local(now or dt_util.utcnow()),
            self.dark_of,
            self._state_of,
        )

    def _state_of(self, entity_id: str) -> str | None:
        state = self.hass.states.get(entity_id)
        return state.state if state is not None else None

    def active_band_label(self) -> str | None:
        """The active rule's name, else its position (#1, #2…)."""
        band = self.active_band()
        if band is None:
            return None
        return band.name or f"#{self.cfg.schedule.index(band) + 1}"

    def effective(self, now: datetime | None = None) -> dict[str, Any]:
        """Settings that apply now: the room's, or the active band's overrides."""
        cfg = self.cfg
        values: dict[str, Any] = {
            "on_delay": int(cfg.on_delay),
            "empty_wait": int(cfg.empty_wait),
            "zone_wait": int(cfg.zone_wait),
            "zone_sensors": list(self.neighbors()["effective"]),
            "brightness": None,
            "block_on": False,
        }
        band = self.active_band(now)
        if band is not None:
            values["block_on"] = band.block_on
            for key in ("on_delay", "empty_wait", "zone_wait", "brightness"):
                if (value := getattr(band, key)) is not None:
                    values[key] = value
            if band.zone_sensors is not None:
                values["zone_sensors"] = list(band.zone_sensors)
        return values

    def references(self, room_id: str) -> bool:
        """Whether a band of this room depends on another room's light."""
        return any(
            b.light is not None and b.light_room == room_id for b in self.cfg.schedule
        )

    def _schedule_band_refresh(self) -> None:
        """Update the entities and the panel when a band starts or ends."""
        now = dt_util.as_local(dt_util.utcnow())
        at = next_boundary(self.cfg.schedule, now)
        if at is not None:
            self._schedule(
                "band", (at - now).total_seconds(), self._schedule_band_refresh
            )

    # ----------------------------------------------------------------- goals

    def _set_goal(self, goal: Goal, lights: list[str]) -> None:
        """Command the lights towards a new goal; check and retry later."""
        self._goal = goal
        self._send_goal(goal, lights)

    def _send_goal(self, goal: Goal, lights: list[str]) -> None:
        goal.attempts += 1

        @callback
        def failed(detail: str) -> None:
            if self._goal is not goal:
                return
            goal.failed = True
            self._record(Action.FAILED, goal.reason, dt_util.utcnow(), detail)

        dimmable = [e for e in lights if self.dimmable(e)]
        plain = [e for e in lights if e not in dimmable]
        cfg = self.cfg
        if goal.state == STATE_ON:
            for entity_id in [e for e in dimmable if e in goal.brightness]:
                dimmable.remove(entity_id)
                self._call(
                    SERVICE_TURN_ON,
                    [entity_id],
                    {ATTR_BRIGHTNESS: goal.brightness[entity_id]},
                    failed,
                )
            pct = self._turn_on_pct()
            if pct is None:  # keep: the lamp's own level
                plain, dimmable = plain + dimmable, []
            if plain:
                self._call(SERVICE_TURN_ON, plain, {}, failed)
            if dimmable:
                self._call(
                    SERVICE_TURN_ON, dimmable, {ATTR_BRIGHTNESS_PCT: pct}, failed
                )
        else:
            if plain:
                self._call(SERVICE_TURN_OFF, plain, {}, failed)
            if dimmable:
                data = {ATTR_TRANSITION: cfg.transition} if cfg.transition else {}
                self._call(SERVICE_TURN_OFF, dimmable, data, failed)
        self._schedule("goal", GOAL_RETRY_SECONDS, self._goal_retry)

    def _turn_on_pct(self) -> int | None:
        """Brightness of an automatic turn-on: the rule's, the curve, or none."""
        rule = self.effective()["brightness"]
        if rule is not None:
            return int(rule)
        cfg = self.cfg
        if cfg.brightness_mode != BRIGHTNESS_AMBIENT:
            return None
        return brightness_pct(
            self.ambient,
            cfg.brightness_min,
            cfg.brightness_dark_lux,
            cfg.brightness_full_lux,
        )

    def _goal_reached(self, goal: Goal) -> bool:
        return all(
            (s := self.hass.states.get(e)) is not None and s.state == goal.state
            for e in self.cfg.lights
        )

    def _check_goal_reached(self, now: datetime) -> None:
        goal = self._goal
        if goal is None or not self._goal_reached(goal):
            return
        self._clear_goal()
        if goal.failed:
            # Done after all (a retry, or a command that worked but raised).
            action = Action.TURNED_ON if goal.state == STATE_ON else Action.TURNED_OFF
            self._record(action, goal.reason, now)

    @callback
    def _goal_retry(self) -> None:
        """Send the goal again to the available lights that did not follow."""
        goal = self._goal
        if goal is None:
            return
        now = dt_util.utcnow()
        self._check_goal_reached(now)
        if self._goal is not goal:
            return
        behind = [
            e
            for e in self.cfg.lights
            if _available(s := self.hass.states.get(e)) and s.state != goal.state  # type: ignore[union-attr]
        ]
        if not behind:
            return  # only unavailable lights left: done when they come back
        if goal.attempts >= GOAL_ATTEMPTS:
            if not goal.warned:
                goal.warned = True
                _LOGGER.warning(
                    "%s: %s did not turn %s after %s attempts",
                    self.title,
                    ", ".join(behind),
                    goal.state,
                    goal.attempts,
                )
                if not goal.failed:
                    goal.failed = True
                    self._record(Action.FAILED, goal.reason, now, "no response")
            return
        self._send_goal(goal, behind)

    def _clear_goal(self) -> None:
        self._goal = None
        self._cancel("goal")
        for name in [n for n in self._timers if n.startswith("back:")]:
            self._cancel(name)

    def _check_goal_reason(self) -> None:
        """Drop the goal when the reason for it no longer holds."""
        goal = self._goal
        if goal is None:
            return
        if goal.state == STATE_ON:
            if self.occupied is not True or (
                self.cfg.only_when_dark and self.dark is False
            ):
                self._clear_goal()
        elif goal.reason is Reason.BRIGHT:
            if self.dark is True:
                self._clear_goal()
        elif self.occupied is True:
            self._clear_goal()

    def _on_light_back(self, entity_id: str) -> None:
        """A light is available again: give it the goal, or catch up on an arrival."""
        if not self.enabled:
            return
        goal = self._goal
        state = self.hass.states.get(entity_id)
        if state is None:
            return
        if goal is not None:
            if state.state == goal.state:
                return
            delay = 0.0
            if goal.state == STATE_ON:
                ready = state.last_changed + timedelta(seconds=self.cfg.min_off_seconds)
                delay = (ready - dt_util.utcnow()).total_seconds()
            self._schedule(
                f"back:{entity_id}", delay, lambda: self._apply_back(entity_id)
            )
            return
        cfg = self.cfg
        if (
            self.occupied is not True
            or self._turn_on_blocked()
            or self._off_by_someone_else
            or self._pending_on
            or self._seq is not None
            or (cfg.only_when_dark and self.dark is False)
            or self._lights_on()
        ):
            return
        # Someone came in while the lights were unavailable.
        self._pending_on = True
        self._schedule("on", 0, lambda: self._try_turn_on(Reason.LIGHT_BACK))

    @callback
    def _apply_back(self, entity_id: str) -> None:
        goal = self._goal
        state = self.hass.states.get(entity_id)
        if goal is None or not _available(state) or state.state == goal.state:  # type: ignore[union-attr]
            return
        # From now on the goal is about this light coming back.
        goal.reason = Reason.LIGHT_BACK
        goal.attempts = 0
        goal.failed = goal.warned = False
        self._send_goal(goal, [entity_id])
        action = Action.TURNED_ON if goal.state == STATE_ON else Action.TURNED_OFF
        self._record(action, Reason.LIGHT_BACK, dt_util.utcnow())

    # ---------------------------------------------------------------- public

    def set_enabled(self, enabled: bool) -> None:
        """Automatic switch: disabling cancels everything, lights stay as they are."""
        if enabled == self.enabled:
            return
        self.enabled = enabled
        if not enabled:
            if self._cal is not None:
                self._cal_finish("stopped", restore=False)
            self._clear_goal()
            self._reentry = None
            self._cancel_pending_on()
            self._end_sequence()
            self._bright_deadline = None
            self._cancel("bright")
        self.parent.store.set_enabled(self.subentry_id, enabled)
        self.parent.notify(self)

    # -------------------------------------------------------------- measuring

    def start_measure(self) -> str | None:
        """Measure every light on its own; an error code, or None when started."""
        if not self._lux_sensor:
            return "not_supported"
        if self._cal is not None:
            return "busy"
        self._cancel_pending_on()
        self._end_sequence()
        self._clear_goal()
        self._reentry = None
        self._drop_measurement(None)
        self._bright_deadline = None
        self._cancel("bright")
        restore: dict[str, int | None] = {}
        for entity_id in self._lights_on():
            state = self.hass.states.get(entity_id)
            brightness = state.attributes.get(ATTR_BRIGHTNESS) if state else None
            restore[entity_id] = (
                int(brightness) if brightness and self.dimmable(entity_id) else None
            )
        self._cal = Calibration(list(self.cfg.lights), restore)
        if restore:
            self._call(SERVICE_TURN_OFF, list(restore), {})
        self._schedule("cal", self._settle, self._cal_before)
        self.parent.notify(self)
        return None

    def stop_measure(self) -> None:
        """Stop measuring; the lights stay as they are."""
        if self._cal is not None:
            self._cal_finish("stopped", restore=False)
            self.parent.notify(self)

    @property
    def _settle(self) -> float:
        return float(self.parent.settings[CONF_SETTLE_SECONDS])

    @callback
    def _cal_before(self) -> None:
        """Next light: read the sensor with everything off, then turn it on."""
        cal = self._cal
        if cal is None:
            return
        while cal.index < len(cal.lights) and not _available(
            self.hass.states.get(cal.lights[cal.index])
        ):
            cal.index += 1  # unavailable: not measured
        if cal.index >= len(cal.lights):
            self._cal_finish("done", restore=True)
            return
        raw = self._raw()
        if raw is None:
            self._cal_finish("no_reading", restore=True)
            return
        if raw > float(self.parent.settings[CONF_LEARN_AMBIENT_MAX]):
            self._cal_finish("too_bright", restore=True)
            return
        light = cal.light = cal.lights[cal.index]
        cal.before = raw
        data = {ATTR_BRIGHTNESS: 255} if self.dimmable(light) else {}
        self._call(SERVICE_TURN_ON, [light], data)
        self._schedule("cal", self._settle, self._cal_after)

    @callback
    def _cal_after(self) -> None:
        """Read the sensor with the light on, store it, turn the light off."""
        cal = self._cal
        if cal is None or cal.light is None or cal.before is None:
            return
        raw = self._raw()
        if raw is None:
            self._cal_finish("no_reading", restore=True)
            return
        light = cal.light
        value = round(max(0.0, raw - cal.before))
        samples = self.contribution(light).samples
        self.parent.store.set_contribution(
            self.subentry_id,
            light,
            Contribution(value, samples + 1, _iso(dt_util.utcnow())),
        )
        self._rejections.pop(light, None)
        self._call(SERVICE_TURN_OFF, [light], {})
        cal.index += 1
        cal.light = cal.before = None
        self._schedule("cal", self._settle, self._cal_before)

    def _cal_finish(self, result: str, restore: bool) -> None:
        cal, self._cal = self._cal, None
        self._cancel("cal")
        now = dt_util.utcnow()
        self._cal_result = (result, now)
        if cal is None:
            return
        if cal.light is not None and restore:
            self._call(SERVICE_TURN_OFF, [cal.light], {})
        if restore:
            for entity_id, brightness in cal.restore.items():
                data = {ATTR_BRIGHTNESS: brightness} if brightness else {}
                self._call(SERVICE_TURN_ON, [entity_id], data)
        self._update_ambient(now)

    def measure_snapshot(self) -> dict[str, Any]:
        """Progress and result of measuring the lights, for the panel."""
        cal, result = self._cal, self._cal_result
        return {
            "running": cal is not None,
            "light": cal.light if cal else None,
            "result": result[0] if result else None,
            "at": _iso(result[1]) if result else None,
        }

    def blocked_by(self) -> list[str]:
        """Lights on with an unknown contribution: they hold the ambient light."""
        if not self._lux_sensor:
            return []
        return [
            e
            for e in self.cfg.lights
            if (r := self._reading(e)).available and r.on and r.contribution is None
        ]

    def contribution_changed(self) -> None:
        """A contribution was set by hand."""
        self._update_ambient(dt_util.utcnow())
        self.parent.notify(self)

    @property
    def status(self) -> Status:
        """What the room is doing."""
        if not self.enabled:
            return Status.DISABLED
        if self._seq is not None:
            return Status.DIMMED if self._seq.phase == "dimmed" else Status.WAITING
        return Status.ON if self._lights_on() else Status.OFF

    @property
    def deadline(self) -> datetime | None:
        """Next timed step: end of the wait or of the dimming, or the bright timer."""
        times = []
        if self._seq is not None and self._seq.deadline is not None:
            times.append(self._seq.deadline)
        if self._bright_deadline is not None and self._lights_on():
            times.append(self._bright_deadline)
        if (
            self._passage_until is not None
            and self._seq is None
            and self._lights_on()
            and not self._presence_on()
        ):
            times.append(self._passage_until)
        return min(times) if times else None

    @property
    def name(self) -> str:
        """The room's name (its area's for rooms saved without one)."""
        return room_title(self.hass, self.data, self.title)

    def sensor_entities(self) -> list[str]:
        """Settings of the presence sensors' devices (sensitivity, delays…)."""
        registry = er.async_get(self.hass)
        devices = {
            entry.device_id
            for e in self.cfg.presence_sensors
            if (entry := registry.async_get(e)) is not None and entry.device_id
        }
        found: set[str] = set()
        for device_id in devices:
            for entry in er.async_entries_for_device(registry, device_id):
                if (
                    entry.entity_category is EntityCategory.CONFIG
                    and entry.domain in SENSOR_SETTING_DOMAINS
                    and entry.disabled_by is None
                ):
                    found.add(entry.entity_id)
        return sorted(found)

    def snapshot(self) -> dict[str, Any]:
        """Everything the panel shows about the room, JSON-ready."""
        lights = []
        for entity_id in self.cfg.lights:
            state = self.hass.states.get(entity_id)
            contribution = self.contribution(entity_id)
            brightness = state.attributes.get(ATTR_BRIGHTNESS) if state else None
            lights.append(
                {
                    "entity_id": entity_id,
                    "name": state.name if state else entity_id,
                    "state": state.state if state else STATE_UNAVAILABLE,
                    "brightness": int(brightness)
                    if state and state.state == STATE_ON and brightness is not None
                    else None,
                    "dimmable": self.dimmable(entity_id, state),
                    "contribution": contribution.value,
                    "samples": contribution.samples,
                    "updated": contribution.updated,
                    "last_rejection": self._rejections.get(entity_id),
                }
            )
        return {
            "id": self.subentry_id,
            "name": self.name,
            "area_id": self.cfg.area_id,
            "enabled": self.enabled,
            "config": {**room_config(self.data), CONF_NAME: self.name},
            "status": self.status.value,
            "occupied": self.occupied,
            "zone_occupied": self.zone_occupied,
            "passage_until": _iso(self._passage_until),
            "raw_lux": self.raw_lux,
            "ambient": self.ambient,
            "held": self.held,
            "dark": self.dark,
            "deadline": _iso(self.deadline),
            "last_action": self.last_action.as_dict() if self.last_action else None,
            "goal": self._goal.state if self._goal else None,
            "active_band": band.id if (band := self.active_band()) else None,
            "effective": self.effective(),
            "lights": lights,
            "sensor_entities": self.sensor_entities(),
            "neighbors": self.neighbors(),
            "other_lights": self.other_lights(),
            "measure": self.measure_snapshot(),
            "blocked_by": self.blocked_by(),
        }


def _light_change(old: State | None, new: State | None) -> str | None:
    """How a light changed: switch, brightness, available, unavailable or None."""
    if new is None or new.state in _BAD:
        return "unavailable" if old is not None and old.state not in _BAD else None
    if old is None or old.state in _BAD:
        return "available"
    if old.state != new.state:
        return "switch" if {old.state, new.state} == {STATE_ON, STATE_OFF} else None
    if new.state == STATE_ON and old.attributes.get(
        ATTR_BRIGHTNESS
    ) != new.attributes.get(ATTR_BRIGHTNESS):
        return "brightness"
    return None


class BrightRoomsEngine:
    """The rooms of the entry, their saved state and the global settings."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Read the configuration."""
        self.hass = hass
        self.entry = entry
        self.settings = settings(entry)
        self.store = BrightRoomsStore(hass, entry.entry_id)
        self.device_id: str | None = None  # set by async_setup_entry
        # Device of each room (area), set by async_setup_entry.
        self.area_device_ids: dict[str, str] = {}
        self.running = False  # between async_start and async_stop
        self.rooms: dict[str, RoomEngine] = {
            sub.subentry_id: RoomEngine(
                hass, self, sub.subentry_id, sub.title, dict(sub.data)
            )
            for sub in entry.subentries.values()
            if sub.subentry_type == SUBENTRY_ROOM
        }

    @property
    def signal(self) -> str:
        """Dispatcher signal sent when anything changes."""
        return update_signal(self.entry.entry_id)

    async def async_start(self) -> None:
        """Load the saved state and start the rooms."""
        await self.store.async_load(
            {room_id: list(r.cfg.lights) for room_id, r in self.rooms.items()}
        )
        for room_id, room in self.rooms.items():
            room.enabled = self.store.enabled(room_id)
            room.start()
        # Zones that take their daylight from another, started before it.
        now = dt_util.utcnow()
        for room in self.rooms.values():
            if room._dark_target() is not None:
                room._update_ambient(now, initial=True)
        self.running = True
        async_dispatcher_send(self.hass, self.signal)

    async def async_stop(self) -> None:
        """Stop the rooms and save."""
        self.running = False
        for room in self.rooms.values():
            room.stop()
        await self.store.async_save()

    @callback
    def notify(self, room: RoomEngine) -> None:
        """A room changed: entities and panel subscriptions update."""
        async_dispatcher_send(self.hass, room_signal(room.subentry_id))
        async_dispatcher_send(self.hass, self.signal)

    @callback
    def daylight_changed(self, room: RoomEngine) -> None:
        """Zones that take their daylight from this one follow it at once."""
        now = dt_util.utcnow()
        for other in self.rooms.values():
            if other is not room and other._dark_target() is room:
                other._update_ambient(now)
                self.notify(other)

    @callback
    def dark_changed(self, room: RoomEngine) -> None:
        """Rooms whose bands depend on this room's light update their state."""
        for other in self.rooms.values():
            if other is not room and other.references(room.subentry_id):
                other.zone_occupied = other._zone()
                self.notify(other)

    def set_room_enabled(self, room_id: str, enabled: bool) -> None:
        """Automatic switch of a light zone."""
        self.rooms[room_id].set_enabled(enabled)

    def area_name(self, area_id: str) -> str:
        """A room's name (the Home Assistant area)."""
        area = ar.async_get(self.hass).async_get_area(area_id)
        return area.name if area else area_id

    def area_zones(self, area_id: str) -> list[RoomEngine]:
        """The light zones of a room, by name."""
        return sorted(
            (z for z in self.rooms.values() if z.cfg.area_id == area_id),
            key=lambda z: z.name.casefold(),
        )

    def area_ids(self) -> list[str]:
        """Rooms (areas) that have light zones, by name."""
        return sorted(
            {z.cfg.area_id for z in self.rooms.values()},
            key=lambda a: self.area_name(a).casefold(),
        )

    def area_enabled(self, area_id: str) -> bool:
        """A room is on when any of its zones is."""
        return any(z.enabled for z in self.area_zones(area_id))

    def set_area_enabled(self, area_id: str, enabled: bool) -> None:
        """The room's Automatic switch: every zone of the area."""
        for zone in self.area_zones(area_id):
            zone.set_enabled(enabled)

    def set_contribution(
        self, room_id: str, entity_id: str, value: float | None
    ) -> None:
        """Set a contribution by hand; None forgets it (learned again)."""
        room = self.rooms[room_id]
        contribution = (
            Contribution()
            if value is None
            else Contribution(
                round(value),
                room.contribution(entity_id).samples,
                _iso(dt_util.utcnow()),
            )
        )
        self.store.set_contribution(room_id, entity_id, contribution)
        room.contribution_changed()

    def snapshot(self) -> dict[str, Any]:
        """Everything the panel shows, JSON-ready (rooms by area name)."""
        rooms = sorted(self.rooms.values(), key=lambda r: r.name.casefold())
        return {
            "entry_id": self.entry.entry_id,
            "settings": dict(self.settings),
            "rooms": [r.snapshot() for r in rooms],
            "areas": [
                {
                    "area_id": area_id,
                    "name": self.area_name(area_id),
                    "zone_ids": [z.subentry_id for z in self.area_zones(area_id)],
                    "enabled": self.area_enabled(area_id),
                }
                for area_id in self.area_ids()
            ],
        }
