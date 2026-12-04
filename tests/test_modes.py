"""0.4.0: turn-on modes, brightness at turn-on, daylight sources, rules, measuring."""

from __future__ import annotations

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.bright_rooms.const import (
    CONF_BRIGHTNESS_MODE,
    CONF_DARK_SOURCE,
    CONF_DARK_ZONE,
    CONF_SUN_ELEVATION,
    CONF_TURN_ON,
    DOMAIN,
    SETTINGS_DEFAULTS,
    SUBENTRY_ROOM,
)
from custom_components.bright_rooms.schedule import validate_schedule

from .helpers import (
    CEILING,
    LUX,
    STRIP,
    advance,
    kitchen,
    lux,
    make,
    presence,
    set_light,
    settle,
)
from .test_zones import by_name, make_zones, zone

SUN = "sun.sun"


def _on_calls(lights) -> dict:
    return {tuple(c.data["entity_id"]): dict(c.data) for c in lights.of("turn_on")}


# ------------------------------------------------------------- turn-on modes


async def test_never_turns_on_but_turns_off(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    entry, lights = await make(hass, freezer, **{CONF_TURN_ON: "never"})
    room = kitchen(entry)
    await presence(hass, True)
    await settle(hass)
    assert lights.of("turn_on") == []
    assert room.last_action is None  # nothing recorded: the zone never turns on
    set_light(hass, STRIP, "on")
    await settle(hass)
    await presence(hass, False)
    await advance(hass, freezer, 31)
    assert hass.states.get(STRIP).state == "off"


async def test_always_turns_on_in_daylight(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    _entry, lights = await make(hass, freezer, lux="900", **{CONF_TURN_ON: "always"})
    await presence(hass, True)
    await settle(hass)
    assert hass.states.get(STRIP).state == "on"
    assert lights.of("turn_on")


async def test_legacy_only_when_dark_is_read(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    entry, _ = await make(hass, freezer, only_when_dark=False, turn_on=None)
    assert kitchen(entry).cfg.turn_on == "always"


# ------------------------------------------------------- brightness at turn-on


async def test_keep_sends_no_brightness(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    _entry, lights = await make(hass, freezer, **{CONF_BRIGHTNESS_MODE: "keep"})
    await presence(hass, True)
    await settle(hass)
    (call,) = lights.of("turn_on")
    assert set(call.data["entity_id"]) == {CEILING, STRIP}
    assert "brightness_pct" not in call.data


async def test_rule_brightness_wins(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    rule = {"id": "n", "start": "19:00", "end": "23:00", "brightness": 15}
    _entry, lights = await make(
        hass, freezer, schedule=[rule], **{CONF_BRIGHTNESS_MODE: "keep"}
    )
    await presence(hass, True)
    await settle(hass)
    assert _on_calls(lights)[(CEILING,)]["brightness_pct"] == 15


# --------------------------------------------------------------------- rules


async def test_rule_blocks_turning_on(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    rule = {
        "id": "s",
        "entity": "input_boolean.sleep",
        "entity_state": "on",
        "block_on": True,
    }
    hass.states.async_set("input_boolean.sleep", "off")
    entry, lights = await make(hass, freezer, schedule=[rule])
    room = kitchen(entry)
    hass.states.async_set("input_boolean.sleep", "on")
    await settle(hass)
    assert room.active_band().id == "s"
    assert room.effective()["block_on"] is True
    await presence(hass, True)
    await settle(hass)
    assert lights.of("turn_on") == []
    assert room.last_action.reason.value == "blocked"
    await presence(hass, False)
    hass.states.async_set("input_boolean.sleep", "off")
    await settle(hass)
    assert room.active_band() is None
    await presence(hass, True)
    await settle(hass)
    assert hass.states.get(STRIP).state == "on"


def test_rule_validation() -> None:
    ok = {"entity": "input_boolean.guests", "entity_state": " on ", "brightness": 40}
    bands, errors = validate_schedule([ok])
    assert errors == {}
    assert bands[0]["entity_state"] == "on" and bands[0]["block_on"] is None
    for bad in (
        {"entity": "input_boolean.guests", "empty_wait": 5},  # half condition
        {"entity": "nope", "entity_state": "on", "empty_wait": 5},
        {"start": "10:00", "end": "11:00", "brightness": 0},
        {"start": "10:00", "end": "11:00", "block_on": "yes"},
        {"start": "10:00", "end": "11:00", "block_on": False},  # no override
    ):
        assert validate_schedule([bad])[1], bad


# ----------------------------------------------------------- daylight sources


async def test_dark_from_another_zone(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    entry, _ = await make_zones(
        hass,
        freezer,
        zone("Desk", "Study", "binary_sensor.desk", "light.desk", id="desk"),
        zone(
            "Balcony",
            "Balcony",
            "binary_sensor.balcony",
            "light.balcony",
            id="balcony",
            dark_source="zone",
            dark_zone="desk",
            turn_on="when_dark",
        ),
    )
    desk, balcony = by_name(entry, "Desk"), by_name(entry, "Balcony")
    assert balcony.dark is True and balcony.ambient == desk.ambient == 10
    assert balcony.raw_lux is None
    await lux(hass, 500)
    assert desk.dark is False and balcony.dark is False and balcony.ambient == 500
    hass.states.async_set("binary_sensor.balcony", "on")
    await settle(hass)
    assert hass.states.get("light.balcony").state == "off"
    hass.states.async_set("binary_sensor.balcony", "off")
    await lux(hass, 5)
    hass.states.async_set("binary_sensor.balcony", "on")
    await settle(hass)
    assert hass.states.get("light.balcony").state == "on"


async def test_dark_from_the_sun(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    hass.states.async_set(SUN, "above_horizon", {"elevation": 20})
    entry, _ = await make(
        hass, freezer, **{CONF_DARK_SOURCE: "sun", CONF_SUN_ELEVATION: 3}
    )
    room = kitchen(entry)
    assert room.dark is False and room.ambient is None
    hass.states.async_set(SUN, "above_horizon", {"elevation": 3.5})
    await settle(hass)
    assert room.dark is False  # hysteresis
    hass.states.async_set(SUN, "above_horizon", {"elevation": 2})
    await settle(hass)
    assert room.dark is True
    hass.states.async_set(SUN, "above_horizon", {"elevation": 3.5})
    await settle(hass)
    assert room.dark is True
    await presence(hass, True)
    await settle(hass)
    assert hass.states.get(STRIP).state == "on"


async def test_dark_zone_validation(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, hass_ws_client
) -> None:
    client = await hass_ws_client(hass)
    await make_zones(
        hass,
        freezer,
        zone("Desk", "Study", "binary_sensor.desk", "light.desk", id="desk"),
        zone(
            "Balcony",
            "Balcony",
            "binary_sensor.balcony",
            "light.balcony",
            id="balcony",
            dark_source="zone",
            dark_zone="desk",
        ),
    )
    area = ar.async_get(hass).async_create("Hall")

    async def save(**data):
        await client.send_json_auto_id(
            {
                "type": "bright_rooms/room/save",
                "data": {
                    "name": "Hall",
                    "area": area.id,
                    "presence_sensors": ["binary_sensor.hall"],
                    "lights": ["light.hall"],
                    **data,
                },
            }
        )
        return await client.receive_json()

    for target in ("balcony", "nope", None):  # a follower, unknown, missing
        res = await save(**{CONF_DARK_SOURCE: "zone", CONF_DARK_ZONE: target})
        assert res["result"]["errors"] == {CONF_DARK_ZONE: "dark_zone_invalid"}
    res = await save(**{CONF_DARK_SOURCE: "zone", CONF_DARK_ZONE: "desk"})
    assert "room_id" in res["result"]


# ----------------------------------------------------------------- migration


async def test_migration_to_1_2(hass: HomeAssistant) -> None:
    area = ar.async_get(hass).async_create("Kitchen")
    base = {
        "area": area.id,
        "presence_sensors": ["binary_sensor.a"],
        "lights": ["light.a"],
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        minor_version=1,
        data={},
        options=dict(SETTINGS_DEFAULTS),
        subentries_data=[
            ConfigSubentryData(
                subentry_type=SUBENTRY_ROOM,
                title=title,
                unique_id=None,
                data={**base, "name": title, **extra},
            )
            for title, extra in (
                ("Dark", {"only_when_dark": True}),
                ("Always", {"only_when_dark": False}),
                ("Old", {}),
            )
        ],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.minor_version == 2
    data = {sub.title: dict(sub.data) for sub in entry.subentries.values()}
    assert data["Dark"][CONF_TURN_ON] == "when_dark"
    assert data["Always"][CONF_TURN_ON] == "always"
    assert data["Old"][CONF_TURN_ON] == "when_dark"
    assert all(d[CONF_BRIGHTNESS_MODE] == "ambient" for d in data.values())
    assert all("only_when_dark" not in d for d in data.values())


# ----------------------------------------------------------------- measuring


async def test_measure_every_light(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    entry, _ = await make(hass, freezer, lux="10", options={"settle_seconds": 20})
    room = kitchen(entry)
    set_light(hass, STRIP, "on")  # on before: back on at the end
    await settle(hass)
    assert room.start_measure() is None
    assert room.start_measure() == "busy"
    await settle(hass)
    assert hass.states.get(STRIP).state == "off"
    await advance(hass, freezer, 20)  # before = 10, ceiling on
    assert room.measure_snapshot()["light"] == CEILING
    assert hass.states.get(CEILING).state == "on"
    assert hass.states.get(CEILING).attributes["brightness"] == 255
    await lux(hass, 90)
    await advance(hass, freezer, 20)  # after = 90: 80 lx; ceiling off
    assert room.contribution(CEILING).value == 80
    await lux(hass, 10)
    await advance(hass, freezer, 20)  # strip on
    await lux(hass, 13)
    await advance(hass, freezer, 20)  # 3 lx: stored as measured
    assert room.contribution(STRIP).value == 3
    await lux(hass, 10)
    await advance(hass, freezer, 20)
    await settle(hass)
    snap = room.measure_snapshot()
    assert snap["running"] is False and snap["result"] == "done"
    assert hass.states.get(STRIP).state == "on"  # restored
    assert hass.states.get(CEILING).state == "off"


async def test_measure_stops_when_someone_changes_a_light(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    entry, _ = await make(hass, freezer, options={"settle_seconds": 20})
    room = kitchen(entry)
    room.start_measure()
    await advance(hass, freezer, 20)
    set_light(hass, STRIP, "on")
    await settle(hass)
    assert room.measure_snapshot() == {
        "running": False,
        "light": None,
        "result": "stopped",
        "at": room.measure_snapshot()["at"],
    }


async def test_measure_too_bright_and_not_supported(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    entry, _ = await make(hass, freezer, lux="500", options={"settle_seconds": 20})
    room = kitchen(entry)
    room.start_measure()
    await advance(hass, freezer, 20)
    assert room.measure_snapshot()["result"] == "too_bright"
    hass.config_entries.async_update_subentry(
        entry,
        entry.subentries[room.subentry_id],
        data={**entry.subentries[room.subentry_id].data, CONF_DARK_SOURCE: "sun"},
    )
    await hass.async_block_till_done()
    assert kitchen(entry).start_measure() == "not_supported"


async def test_blocked_by_and_last_rejection(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    entry, _ = await make(hass, freezer)
    room = kitchen(entry)
    await presence(hass, True)
    await settle(hass)
    await lux(hass, 100)
    # Both lights switched together, neither known: not measurable, ambient held.
    assert set(room.blocked_by()) == {CEILING, STRIP}
    await advance(hass, freezer, 80)
    snap = room.snapshot()
    assert {light["last_rejection"] for light in snap["lights"]} == {"too_many_unknown"}
    assert LUX  # the kitchen's sensor
