"""Tests for BYDHVSDataUpdateCoordinator."""

from __future__ import annotations

from unittest.mock import patch

import bydhvs
import pytest
from bydhvs import BYDHVSConnectionError, BYDHVSError, BYDHVSTimeoutError
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from custom_components.byd_hvs.coordinator import BYDHVSDataUpdateCoordinator

from .conftest import FakeBYDHVS, make_battery_data, make_config_entry

# Include BYDHVSProtocolError when running against python-bydhvs PR #23+,
# while staying compatible with released bydhvs 0.4.14.
POLL_ERRORS: list[Exception] = [
    BYDHVSTimeoutError("timed out"),
    BYDHVSConnectionError("connection reset"),
    BYDHVSError("generic battery error"),
    TimeoutError("asyncio timeout"),
]
if hasattr(bydhvs, "BYDHVSProtocolError"):
    POLL_ERRORS.append(bydhvs.BYDHVSProtocolError("bad crc"))


@pytest.mark.asyncio
async def test_first_refresh_succeeds(hass: HomeAssistant) -> None:
    """First refresh populates coordinator.data and marks update successful."""
    fake = FakeBYDHVS()
    entry = make_config_entry()

    with patch("custom_components.byd_hvs.coordinator.bydhvs.BYDHVS", return_value=fake):
        coordinator = BYDHVSDataUpdateCoordinator(hass, entry)
        await coordinator.async_config_entry_first_refresh()

    assert coordinator.last_update_success is True
    assert coordinator.data["soc"] == 80
    assert fake.poll_calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("error", POLL_ERRORS, ids=lambda e: type(e).__name__)
async def test_first_refresh_error_raises_config_entry_not_ready(
    hass: HomeAssistant, error: Exception
) -> None:
    """Startup polling failure raises ConfigEntryNotReady so HA retries setup."""
    fake = FakeBYDHVS(error=error)
    entry = make_config_entry()

    with patch("custom_components.byd_hvs.coordinator.bydhvs.BYDHVS", return_value=fake):
        coordinator = BYDHVSDataUpdateCoordinator(hass, entry)
        with pytest.raises(ConfigEntryNotReady):
            await coordinator.async_config_entry_first_refresh()

    assert coordinator.last_update_success is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_data",
    [
        {},
        {"serial_number": "P030T020Z2112060928"},
        {"serial_number": "P030T020Z2112060928", "tower_attributes": []},
        {"serial_number": "P030T020Z2112060928", "tower_attributes": "invalid"},
    ],
)
async def test_first_refresh_incomplete_data_raises_config_entry_not_ready(
    hass: HomeAssistant, bad_data: dict
) -> None:
    """Empty or malformed battery data fails startup cleanly with ConfigEntryNotReady."""
    fake = FakeBYDHVS(data=bad_data)
    entry = make_config_entry()

    with patch("custom_components.byd_hvs.coordinator.bydhvs.BYDHVS", return_value=fake):
        coordinator = BYDHVSDataUpdateCoordinator(hass, entry)
        with pytest.raises(ConfigEntryNotReady):
            await coordinator.async_config_entry_first_refresh()


@pytest.mark.asyncio
@pytest.mark.parametrize("error", POLL_ERRORS, ids=lambda e: type(e).__name__)
async def test_mid_operation_error_sets_unavailable_and_recovers(
    hass: HomeAssistant, error: Exception
) -> None:
    """Polling failure sets last_update_success=False and recovers on next success."""
    fake = FakeBYDHVS(data=make_battery_data(soc=80, power=500))
    entry = make_config_entry()

    with patch("custom_components.byd_hvs.coordinator.bydhvs.BYDHVS", return_value=fake):
        coordinator = BYDHVSDataUpdateCoordinator(hass, entry)
        await coordinator.async_config_entry_first_refresh()
        assert coordinator.last_update_success is True
        assert coordinator.data["soc"] == 80

        # Simulate battery outage mid-operation.
        fake.error = error
        await coordinator.async_refresh()
        assert coordinator.last_update_success is False

        # Simulate battery coming back online with fresh data.
        fake.error = None
        fake.set_data(make_battery_data(soc=72, power=-1200))
        await coordinator.async_refresh()
        assert coordinator.last_update_success is True
        assert coordinator.data["soc"] == 72
        assert coordinator.data["power"] == -1200
