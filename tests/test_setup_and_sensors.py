"""Tests for entry setup, sensor availability, 5-module layouts, and update entities."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from bydhvs import BYDHVSConnectionError, BYDHVSTimeoutError
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from custom_components.byd_hvs import (
    PLATFORMS,
    async_setup_entry,
    async_unload_entry,
)
from custom_components.byd_hvs.coordinator import BYDHVSDataUpdateCoordinator
from custom_components.byd_hvs.sensor import (
    BYDBatterySensor,
    BYDModuleAggregateSensor,
)
from custom_components.byd_hvs.sensor import async_setup_entry as async_setup_sensors
from custom_components.byd_hvs.update import (
    BYDFirmwareCoordinator,
    BYDFirmwareUpdateEntity,
)

from .conftest import FakeBYDHVS, make_battery_data, make_config_entry


@pytest.mark.asyncio
async def test_setup_entry_stores_runtime_data_and_unloads(
    hass: HomeAssistant,
) -> None:
    """async_setup_entry populates entry.runtime_data and forwards platforms."""
    fake = FakeBYDHVS()
    entry = make_config_entry()
    hass.config_entries.async_forward_entry_setups = AsyncMock(return_value=None)
    hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)

    with patch("custom_components.byd_hvs.coordinator.bydhvs.BYDHVS", return_value=fake):
        assert await async_setup_entry(hass, entry) is True

    assert isinstance(entry.runtime_data, BYDHVSDataUpdateCoordinator)
    assert entry.runtime_data.battery is fake
    assert entry.runtime_data.data["soc"] == 80
    hass.config_entries.async_forward_entry_setups.assert_awaited_once_with(
        entry, PLATFORMS
    )

    assert await async_unload_entry(hass, entry) is True
    hass.config_entries.async_unload_platforms.assert_awaited_once_with(entry, PLATFORMS)


@pytest.mark.asyncio
async def test_setup_entry_raises_not_ready_when_serial_missing(
    hass: HomeAssistant,
) -> None:
    """Setup fails with ConfigEntryNotReady if no serial number can be determined."""
    fake = FakeBYDHVS(data=make_battery_data(serial=""))
    entry = make_config_entry(unique_id=None)

    with (
        patch("custom_components.byd_hvs.coordinator.bydhvs.BYDHVS", return_value=fake),
        pytest.raises(ConfigEntryNotReady),
    ):
        await async_setup_entry(hass, entry)


@pytest.mark.asyncio
async def test_sensor_availability_on_error_and_recovery(hass: HomeAssistant) -> None:
    """Sensors keep values for isolated errors and become unavailable after three."""
    fake = FakeBYDHVS(data=make_battery_data(soc=85, power=900))
    entry = make_config_entry()

    with patch(
        "custom_components.byd_hvs.coordinator.bydhvs.BYDHVS", return_value=fake
    ):
        coordinator = BYDHVSDataUpdateCoordinator(hass, entry)
        await coordinator.async_config_entry_first_refresh()

    soc_sensor = BYDBatterySensor(coordinator, "soc", fake)
    state_sensor = BYDBatterySensor(coordinator, "state", fake, 0, 0, "tower")
    cell_sensor = BYDBatterySensor(
        coordinator, "cell_voltage_1_1", fake, 0, 0, "cell_voltage", 2, 0, 1
    )
    module_sensor = BYDModuleAggregateSensor(coordinator, 0, 0, fake)

    sensors = [soc_sensor, state_sensor, cell_sensor, module_sensor]
    assert all(s.available for s in sensors)
    assert soc_sensor.native_value == 85
    assert state_sensor.native_value == "0000"
    assert cell_sensor.native_value == 3250

    # First two failed polls -> sensors stay available with the last values.
    fake.error = BYDHVSTimeoutError("battery did not reply")
    for _ in range(2):
        await coordinator.async_refresh()
        assert coordinator.last_update_success is True
        assert all(s.available for s in sensors)
        assert soc_sensor.native_value == 85
        assert state_sensor.native_value == "0000"
        assert cell_sensor.native_value == 3250

    # Third consecutive failed poll -> every sensor becomes unavailable.
    await coordinator.async_refresh()
    assert coordinator.last_update_success is False
    assert all(not s.available for s in sensors)

    # Connection error keeps sensors unavailable.
    fake.error = BYDHVSConnectionError("connection closed")
    await coordinator.async_refresh()
    assert coordinator.last_update_success is False
    assert all(not s.available for s in sensors)

    # Recovery -> sensors become available again with updated values.
    fake.error = None
    fake.set_data(make_battery_data(soc=79, power=-450, state="0100", state_code=0x0100))
    await coordinator.async_refresh()
    assert coordinator.last_update_success is True
    assert all(s.available for s in sensors)
    assert soc_sensor.native_value == 79
    assert state_sensor.native_value == "0100"


@pytest.mark.asyncio
async def test_five_module_160_cells_and_4_digit_hex_state(hass: HomeAssistant) -> None:
    """5-module HVS 12.8 (160 cells, 60 temps) and 4-digit hex state work cleanly."""
    data = make_battery_data(
        modules=5,
        state="0000",
        state_code=0,
        state_string="Normal",
    )
    fake = FakeBYDHVS(data=data)
    entry = make_config_entry()

    with patch("custom_components.byd_hvs.coordinator.bydhvs.BYDHVS", return_value=fake):
        coordinator = BYDHVSDataUpdateCoordinator(hass, entry)
        await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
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

    cell_voltages = [
        e for e in added_entities if getattr(e, "_sensor_category", None) == "cell_voltage"
    ]
    cell_temps = [
        e
        for e in added_entities
        if getattr(e, "_sensor_category", None) == "cell_temperature"
    ]
    tower_state = next(
        e
        for e in added_entities
        if getattr(e, "_sensor_category", None) == "tower"
        and getattr(e, "_sensor_type", None) == "state"
    )

    assert len(cell_voltages) == 160
    assert len(cell_temps) == 60
    assert cell_voltages[159].native_value == data["tower_attributes"][0]["cell_voltages"][159]
    assert cell_temps[59].native_value == data["tower_attributes"][0]["cell_temperatures"][59]
    assert tower_state.native_value == "0000"

    # Update to a non-zero 4-digit hex warning code (bit 8 = 0x0100).
    fake.set_data(
        make_battery_data(
            modules=5,
            state="0100",
            state_code=0x0100,
            state_string="DisCharging Low Temperature",
        )
    )
    await coordinator.async_refresh()
    assert tower_state.native_value == "0100"


@pytest.mark.asyncio
async def test_firmware_update_entity_reads_version_from_runtime_data(
    hass: HomeAssistant,
) -> None:
    """BYDFirmwareUpdateEntity reads installed BMU/BMS firmware via entry.runtime_data."""
    fake = FakeBYDHVS(
        data=make_battery_data(bmu_firmware="3.27-A", bms_firmware="3.32-B")
    )
    entry = make_config_entry()

    with patch("custom_components.byd_hvs.coordinator.bydhvs.BYDHVS", return_value=fake):
        battery_coordinator = BYDHVSDataUpdateCoordinator(hass, entry)
        await battery_coordinator.async_config_entry_first_refresh()

    entry.runtime_data = battery_coordinator
    with patch("custom_components.byd_hvs.update.async_get_clientsession"):
        firmware_coordinator = BYDFirmwareCoordinator(hass, entry)

    bmu_entity = BYDFirmwareUpdateEntity(
        firmware_coordinator, entry, fake.hvs_serial, "bmu"
    )
    bms_entity = BYDFirmwareUpdateEntity(
        firmware_coordinator, entry, fake.hvs_serial, "bms"
    )

    assert bmu_entity.installed_version == "3.27"
    assert bms_entity.installed_version == "3.32"
