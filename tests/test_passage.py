"""Passage sensors (doors and windows) and lights turned on by hand."""

from __future__ import annotations

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.bright_rooms.const import (
    CONF_DIM_WAIT,
    CONF_EMPTY_WAIT,
    CONF_KEEP_MANUAL,
    CONF_ONLY_WHEN_DARK,
    CONF_PASSAGE_CLOSE_ENDS,
    CONF_PASSAGE_SENSORS,
    CONF_PASSAGE_WAIT,
    CONF_PRESENCE_SENSORS,
)

from .helpers import CEILING, PRESENCE, STRIP, advance, kitchen, make, set_light, settle

DOOR = "binary_sensor.door"


async def _door(hass: HomeAssistant, opened: bool) -> None:
    hass.states.async_set(DOOR, "on" if opened else "off")
    await hass.async_block_till_done()


async def _make(hass, freezer, **room):
    hass.states.async_set(DOOR, "off")
    return await make(
        hass,
        freezer,
        **{
            CONF_PRESENCE_SENSORS: [],
            CONF_PASSAGE_SENSORS: [DOOR],
            CONF_PASSAGE_WAIT: 300,
            CONF_EMPTY_WAIT: 0,
            CONF_DIM_WAIT: 0,
            **room,
        },
    )


def _on(hass: HomeAssistant) -> bool:
    return hass.states.get(STRIP).state == "on"


async def test_opening_turns_on_closing_turns_off(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    entry, _ = await _make(hass, freezer)
    room = kitchen(entry)
    assert room.occupied is False
    await _door(hass, True)
    await settle(hass)
    assert room.occupied is True and _on(hass)
    assert room.snapshot()["passage_until"] is not None
    await _door(hass, False)
    await settle(hass)
    assert room.occupied is False and not _on(hass)
    assert room.last_action.reason.value == "empty"


async def test_door_left_open_turns_off_after_the_window_once(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    entry, _ = await _make(hass, freezer, **{CONF_KEEP_MANUAL: True})
    room = kitchen(entry)
    await _door(hass, True)
    await settle(hass)
    assert _on(hass)
    await advance(hass, freezer, 299)
    assert _on(hass)
    await advance(hass, freezer, 2)
    assert room.occupied is False and not _on(hass)
    # Back on from the wall switch, door still open: stays on.
    await advance(hass, freezer, 10)
    set_light(hass, STRIP, "on")
    set_light(hass, CEILING, "on")
    await settle(hass)
    await advance(hass, freezer, 600)
    assert _on(hass)
    # Until the door closes.
    await _door(hass, False)
    await settle(hass)
    assert not _on(hass)


async def test_without_keep_manual_a_light_on_by_hand_goes_off(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    await _make(hass, freezer, **{CONF_EMPTY_WAIT: 30})
    set_light(hass, STRIP, "on")
    await settle(hass)
    await advance(hass, freezer, 31)
    assert not _on(hass)


async def test_keep_manual_with_the_door_closed(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    await _make(hass, freezer, **{CONF_KEEP_MANUAL: True, CONF_EMPTY_WAIT: 30})
    set_light(hass, STRIP, "on")
    await settle(hass)
    await advance(hass, freezer, 600)
    assert _on(hass)


async def test_closing_keeps_the_window_without_close_ends(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    entry, _ = await _make(hass, freezer, **{CONF_PASSAGE_CLOSE_ENDS: False})
    room = kitchen(entry)
    await _door(hass, True)
    await settle(hass)
    await advance(hass, freezer, 5)
    await _door(hass, False)  # went out and closed the door behind
    await settle(hass)
    assert room.occupied is True and _on(hass)
    await advance(hass, freezer, 296)
    assert room.occupied is False and not _on(hass)


async def test_reopening_restarts_the_window(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    await _make(hass, freezer, **{CONF_PASSAGE_CLOSE_ENDS: False})
    await _door(hass, True)
    await settle(hass)
    await advance(hass, freezer, 200)
    await _door(hass, False)
    await advance(hass, freezer, 50)
    await _door(hass, True)
    await advance(hass, freezer, 200)
    assert _on(hass)  # 450 s after the first opening, 200 after the second
    await advance(hass, freezer, 101)
    assert not _on(hass)


async def test_presence_sensor_keeps_the_light_after_the_window(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    await _make(
        hass,
        freezer,
        **{CONF_PRESENCE_SENSORS: [PRESENCE], CONF_PASSAGE_CLOSE_ENDS: False},
    )
    await _door(hass, True)
    await settle(hass)
    hass.states.async_set(PRESENCE, "on")
    await advance(hass, freezer, 400)
    assert _on(hass)
    hass.states.async_set(PRESENCE, "off")
    await settle(hass)
    await advance(hass, freezer, 1)
    assert not _on(hass)


async def test_only_when_dark(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    entry, _ = await _make(hass, freezer, lux="500", **{CONF_ONLY_WHEN_DARK: True})
    await _door(hass, True)
    await settle(hass)
    assert not _on(hass)
    assert kitchen(entry).last_action.reason.value == "not_dark"


async def test_door_open_at_start_is_not_an_opening(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    hass.states.async_set(DOOR, "on")
    entry, _ = await make(
        hass,
        freezer,
        **{CONF_PRESENCE_SENSORS: [], CONF_PASSAGE_SENSORS: [DOOR]},
    )
    room = kitchen(entry)
    assert room.occupied is False and not _on(hass)


async def test_door_unavailable_is_unknown_occupancy(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    entry, _ = await _make(hass, freezer)
    hass.states.async_set(DOOR, "unavailable")
    await settle(hass)
    assert kitchen(entry).occupied is None
    # Back closed: not an edge, nothing happens.
    await _door(hass, False)
    assert kitchen(entry).occupied is False and not _on(hass)


async def test_passage_sensors_are_not_nearby_presence(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    entry, _ = await _make(hass, freezer, **{CONF_PRESENCE_SENSORS: [PRESENCE]})
    assert DOOR not in kitchen(entry).neighbors()["effective"]


async def test_opening_with_presence_sensors_unavailable_is_an_arrival(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    entry, _ = await _make(hass, freezer, **{CONF_PRESENCE_SENSORS: [PRESENCE]})
    hass.states.async_set(PRESENCE, "unavailable")
    await settle(hass)
    assert kitchen(entry).occupied is None
    await _door(hass, True)
    await settle(hass)
    assert _on(hass)


async def test_restart_keeps_a_light_on_with_keep_manual(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    set_light(hass, STRIP, "on")
    await _make(hass, freezer, **{CONF_KEEP_MANUAL: True, CONF_EMPTY_WAIT: 30})
    await advance(hass, freezer, 120)
    assert _on(hass)
    # The next departure turns it off.
    await _door(hass, True)
    await _door(hass, False)
    await settle(hass)
    await advance(hass, freezer, 31)
    assert not _on(hass)


async def test_restart_turns_off_without_keep_manual(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    set_light(hass, STRIP, "on")
    await _make(hass, freezer)
    await advance(hass, freezer, 31)
    assert not _on(hass)


async def test_deadline_is_the_end_of_the_window(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    entry, _ = await _make(hass, freezer)
    await _door(hass, True)
    await settle(hass)
    snap = kitchen(entry).snapshot()
    assert snap["deadline"] == snap["passage_until"] is not None
