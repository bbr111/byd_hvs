"""Shared fixtures and helpers for BYD HVS integration tests."""

from __future__ import annotations

import sys
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest_asyncio
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import frame

# Allow importing custom_components.byd_hvs when pytest is run from the repo root.
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from custom_components.byd_hvs.const import (
    AGGREGATE_MODULES,
    DEFAULT_IP_ADDRESS,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    SHOW_CELL_TEMPERATURE,
    SHOW_CELL_VOLTAGE,
    SHOW_MODULES,
    SHOW_RESET_COUNTER,
    SHOW_TOWERS,
)


def make_battery_data(
    *,
    serial: str = "P030T020Z2112060928",
    modules: int = 3,
    soc: int = 80,
    power: int = 500,
    state: str = "0000",
    state_code: int = 0,
    state_string: str = "Normal",
    bmu_firmware: str = "3.27-A",
    bms_firmware: str = "3.32-A",
) -> dict[str, Any]:
    """Build a realistic bydhvs.BYDHVS.get_data() dictionary.

    Supports both 3-module HVS (96 cells, 36 temps) and 5-module HVS 12.8
    (160 cells, 60 temps) layouts, including the 4-digit hex tower state
    introduced in python-bydhvs PR #23.
    """
    cells_per_module = 32
    temps_per_module = 12
    total_cells = modules * cells_per_module
    total_temps = modules * temps_per_module

    # Distinct values per cell so tests can verify exact indexing (e.g. cell 160).
    cell_voltages = [3250 + (i % 50) for i in range(total_cells)]
    cell_temperatures = [20 + (i % 10) for i in range(total_temps)]
    balancing_hex = "0" * (total_cells // 4)

    return {
        "serial_number": serial,
        "bmu_firmware": bmu_firmware,
        "bmu_firmware_a": "3.27",
        "bmu_firmware_b": "3.26",
        "bms_firmware": bms_firmware,
        "modules": modules,
        "module_cell_count": cells_per_module,
        "module_cell_temp_count": temps_per_module,
        "towers": 1,
        "grid_type": "OnGrid",
        "soc": soc,
        "max_voltage": 3.31,
        "min_voltage": 3.25,
        "soh": 99,
        "current": 1.5,
        "battery_voltage": 315.2,
        "max_temperature": 29,
        "min_temperature": 20,
        "battery_temperature": 24,
        "voltage_difference": 0.06,
        "power": power,
        "eta": 95.0,
        "battery_type_from_serial": "HVS",
        "battery_type": "HVS",
        "battery_type_string": "HVS",
        "inverter_type": "SMA STP",
        "number_of_cells": total_cells,
        "number_of_temperatures": total_temps,
        "update_interval": DEFAULT_SCAN_INTERVAL,
        "charge_total": 1234.5,
        "discharge_total": 1100.2,
        "tower_attributes": [
            {
                "balancing_status": balancing_hex,
                "balancing_count": 0,
                "max_cell_voltage_mv": max(cell_voltages),
                "min_cell_voltage_mv": min(cell_voltages),
                "max_cell_voltage_cell": 1,
                "min_cell_voltage_cell": 2,
                "max_cell_temp": max(cell_temperatures),
                "min_cell_temp": min(cell_temperatures),
                "max_cell_temp_cell": 1,
                "min_cell_temp_cell": 2,
                "charge_total": 1234.5,
                "discharge_total": 1100.2,
                "eta": 95.0,
                "battery_volt": 315.2,
                "out_volt": 315.0,
                "hvs_soc_diagnosis": float(soc),
                "soh": 99,
                "state": state,
                "state_code": state_code,
                "state_string": state_string,
                "cell_voltages": cell_voltages,
                "cell_temperatures": cell_temperatures,
            }
        ],
    }


class FakeBYDHVS:
    """Controllable test double for bydhvs.BYDHVS."""

    def __init__(
        self,
        ip_address: str = DEFAULT_IP_ADDRESS,
        port: int = DEFAULT_PORT,
        *,
        data: dict[str, Any] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.ip_address = ip_address
        self.port = port
        self._data: dict[str, Any] = (
            make_battery_data() if data is None else data
        )
        self.error: Exception | None = error
        self.poll_calls = 0

        self.hvs_serial: str = self._data.get("serial_number", "")
        self.hvs_batt_type_string: str = self._data.get("battery_type_string", "HVS")
        self.hvs_bms: str = self._data.get("bms_firmware", "3.32-A")

    def set_data(self, data: dict[str, Any]) -> None:
        """Replace the data returned by get_data() and sync device attributes."""
        self._data = data
        self.hvs_serial = data.get("serial_number", "")
        self.hvs_batt_type_string = data.get("battery_type_string", "HVS")
        self.hvs_bms = data.get("bms_firmware", "")

    async def poll(self) -> None:
        """Simulate a battery poll: raise self.error if set, else succeed."""
        self.poll_calls += 1
        if self.error is not None:
            raise self.error

    def get_data(self) -> dict[str, Any]:
        """Return the configured battery data dictionary."""
        return self._data


def make_config_entry(
    hass: HomeAssistant | None = None,
    *,
    entry_id: str = "test_entry_id",
    unique_id: str | None = "P030T020Z2112060928",
    data: dict[str, Any] | None = None,
) -> ConfigEntry:
    """Create a real Home Assistant ConfigEntry for byd_hvs."""
    entry_data: dict[str, Any] = {
        "ip_address": DEFAULT_IP_ADDRESS,
        "port": DEFAULT_PORT,
        "scan_interval": DEFAULT_SCAN_INTERVAL,
        SHOW_CELL_VOLTAGE: True,
        SHOW_CELL_TEMPERATURE: True,
        SHOW_MODULES: False,
        SHOW_RESET_COUNTER: False,
        SHOW_TOWERS: True,
        AGGREGATE_MODULES: False,
    }
    if data:
        entry_data.update(data)

    entry = ConfigEntry(
        version=1,
        minor_version=1,
        domain=DOMAIN,
        title="BYD Battery Test",
        data=entry_data,
        source="user",
        unique_id=unique_id,
        entry_id=entry_id,
        discovery_keys={},
        options={},
        subentries_data=None,
    )
    # HA 2025.11 requires SETUP_IN_PROGRESS during async_config_entry_first_refresh().
    object.__setattr__(entry, "state", ConfigEntryState.SETUP_IN_PROGRESS)
    return entry


@pytest_asyncio.fixture
async def hass(tmp_path: Path) -> AsyncGenerator[HomeAssistant]:
    """Provide a minimal real Home Assistant instance for unit tests."""
    ha = HomeAssistant(str(tmp_path))
    frame.async_setup(ha)
    ha.config.components.add(DOMAIN)
    # Minimal mock for config_entries platform forwarding/unloading when needed.
    ha.config_entries = MagicMock()
    yield ha
    await ha.async_stop()
