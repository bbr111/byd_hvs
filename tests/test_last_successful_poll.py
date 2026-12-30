"""Tests for the Last Successful Poll diagnostic sensor."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from bydhvs import BYDHVSTimeoutError
from homeassistant.components.sensor.const import SensorDeviceClass
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import PlatformData

from custom_components.byd_hvs.const import (
    SHOW_CELL_TEMPERATURE,
    SHOW_CELL_VOLTAGE,
    SHOW_TOWERS,
)
from custom_components.byd_hvs.coordinator import BYDHVSDataUpdateCoordinator
from custom_components.byd_hvs.sensor import BYDLastSuccessfulPollSensor
from custom_components.byd_hvs.sensor import async_setup_entry as async_setup_sensors

from .conftest import FakeBYDHVS, make_battery_data, make_config_entry

FIRST_POLL = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)
SECOND_POLL = FIRST_POLL + timedelta(minutes=10)


def _data(timestamp: datetime | None) -> dict:
    """Build battery data containing the timestamp provided by bydhvs."""
    data = make_battery_data()
    data["last_successful_poll"] = timestamp
    return data


async def _setup(hass: HomeAssistant, fake: FakeBYDHVS, entry=None):
    """Create a coordinator and run its first successful refresh."""
    entry = entry or make_config_entry()
    with patch(
        "custom_components.byd_hvs.coordinator.bydhvs.BYDHVS", return_value=fake
    ):
        coordinator = BYDHVSDataUpdateCoordinator(hass, entry)
        await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    return coordinator


@pytest.mark.asyncio
async def test_sensor_metadata(hass: HomeAssistant) -> None:
    """The sensor is an enabled diagnostic timestamp sensor for one battery."""
    fake = FakeBYDHVS(data=_data(FIRST_POLL))
    coordinator = await _setup(hass, fake)
    sensor = BYDLastSuccessfulPollSensor(coordinator, fake)

    assert sensor.unique_id == f"byd_{fake.hvs_serial}_last_successful_poll"
    assert sensor.entity_category == EntityCategory.DIAGNOSTIC
    assert sensor.device_class == SensorDeviceClass.TIMESTAMP
    assert sensor.state_class is None
    assert sensor.icon == "mdi:clock-check-outline"
    assert sensor.entity_registry_enabled_default is True
    assert sensor.entity_id == "sensor.byd_last_successful_poll"
    assert sensor.translation_key == "last_successful_poll"
    assert sensor.name == "Last Successful Poll"


@pytest.mark.asyncio
async def test_sensor_displays_library_timestamp(hass: HomeAssistant) -> None:
    """The sensor shows the unchanged timestamp and a failure count of zero."""
    fake = FakeBYDHVS(data=_data(FIRST_POLL))
    coordinator = await _setup(hass, fake)
    sensor = BYDLastSuccessfulPollSensor(coordinator, fake)

    assert sensor.native_value == FIRST_POLL
    # Attach platform data as Home Assistant does before writing the state.
    sensor.hass = hass
    sensor.platform_data = PlatformData(hass, domain="sensor", platform_name="byd_hvs")
    assert sensor.state == FIRST_POLL.isoformat()
    assert sensor.extra_state_attributes == {"consecutive_poll_failures": 0}

    # Expose the public property as read-only.
    with pytest.raises(AttributeError):
        coordinator.consecutive_poll_failures = 5


@pytest.mark.asyncio
async def test_sensor_is_unknown_before_first_successful_poll(
    hass: HomeAssistant,
) -> None:
    """Without coordinator data or without a library timestamp, the value is None."""
    fake = FakeBYDHVS(data=_data(None))
    with patch(
        "custom_components.byd_hvs.coordinator.bydhvs.BYDHVS", return_value=fake
    ):
        coordinator = BYDHVSDataUpdateCoordinator(hass, make_config_entry())

    sensor = BYDLastSuccessfulPollSensor(coordinator, fake)
    assert coordinator.data is None
    assert sensor.native_value is None
    assert sensor.extra_state_attributes == {"consecutive_poll_failures": 0}

    # The library itself returns None until its first complete poll.
    coordinator.data = fake.get_data()
    assert sensor.native_value is None


@pytest.mark.asyncio
async def test_sensor_keeps_timestamp_during_failures_and_updates_on_recovery(
    hass: HomeAssistant,
) -> None:
    """Failed polls increase the counter; a successful poll resets it."""
    fake = FakeBYDHVS(data=_data(FIRST_POLL))
    coordinator = await _setup(hass, fake)
    sensor = BYDLastSuccessfulPollSensor(coordinator, fake)

    fake.error = BYDHVSTimeoutError("battery did not reply")
    for count in (1, 2):
        await coordinator.async_refresh()
        assert sensor.available is True
        assert sensor.native_value == FIRST_POLL
        assert sensor.extra_state_attributes == {"consecutive_poll_failures": count}

    # The third consecutive failure follows the normal availability rules.
    await coordinator.async_refresh()
    assert sensor.available is False
    assert sensor.native_value == FIRST_POLL
    assert sensor.extra_state_attributes == {"consecutive_poll_failures": 3}

    # A successful poll publishes the new library timestamp.
    fake.error = None
    fake.set_data(_data(SECOND_POLL))
    await coordinator.async_refresh()
    assert sensor.available is True
    assert sensor.native_value == SECOND_POLL
    assert sensor.extra_state_attributes == {"consecutive_poll_failures": 0}


@pytest.mark.asyncio
@pytest.mark.parametrize("optional_sensors", [True, False])
async def test_setup_adds_one_sensor(
    hass: HomeAssistant, optional_sensors: bool
) -> None:
    """Sensor setup adds exactly one Last Successful Poll sensor."""
    fake = FakeBYDHVS(data=_data(FIRST_POLL))
    entry = make_config_entry(
        data={
            SHOW_CELL_TEMPERATURE: optional_sensors,
            SHOW_CELL_VOLTAGE: optional_sensors,
            SHOW_TOWERS: optional_sensors,
        }
    )
    coordinator = await _setup(hass, fake, entry)
    added_entities = []

    # Patch registry migration helpers that require full HA entity/device registries.
    with (
        patch("custom_components.byd_hvs.sensor._async_migrate_orphan_entities"),
        patch("custom_components.byd_hvs.sensor._async_migrate_cell_entities"),
        patch(
            "custom_components.byd_hvs.sensor._async_repair_device_disabled_entities"
        ),
        patch("custom_components.byd_hvs.sensor._async_restore_historic_entity_ids"),
    ):
        await async_setup_sensors(hass, entry, added_entities.extend)

    sensors = [e for e in added_entities if isinstance(e, BYDLastSuccessfulPollSensor)]
    assert len(sensors) == 1
    assert sensors[0].coordinator is coordinator


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("language", "expected"),
    [("en", "Last Successful Poll"), ("de", "Letzte erfolgreiche Abfrage")],
)
async def test_sensor_name_is_translated(
    hass: HomeAssistant, language: str, expected: str
) -> None:
    """Every translation file names the sensor and the entity uses that name."""
    path = (
        Path(__file__).resolve().parent.parent
        / "custom_components/byd_hvs/translations"
        / f"{language}.json"
    )
    translations = json.loads(path.read_text(encoding="utf-8"))
    name = translations["entity"]["sensor"]["last_successful_poll"]["name"]
    assert name == expected

    fake = FakeBYDHVS(data=_data(FIRST_POLL))
    coordinator = await _setup(hass, fake)
    sensor = BYDLastSuccessfulPollSensor(coordinator, fake)

    # Simulate the platform data Home Assistant provides when adding the entity.
    platform_data = SimpleNamespace(
        platform_translations={
            "component.byd_hvs.entity.sensor.last_successful_poll.name": name
        }
    )
    sensor.platform_data = platform_data  # type: ignore[assignment]
    assert sensor.name == expected
    # The suggested entity ID stays the same in every language.
    assert sensor.entity_id == "sensor.byd_last_successful_poll"
