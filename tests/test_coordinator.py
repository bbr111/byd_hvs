"""Tests for BYDHVSDataUpdateCoordinator."""

from __future__ import annotations

import logging
from unittest.mock import patch

import bydhvs
import pytest
from bydhvs import BYDHVSConnectionError, BYDHVSError, BYDHVSTimeoutError
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from custom_components.byd_hvs.const import (
    DEFAULT_IP_ADDRESS,
    DEFAULT_PORT,
    MAX_CONSECUTIVE_POLL_FAILURES,
)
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

    # There is no previous data to keep, so the first failure must stop setup.
    assert coordinator.last_update_success is False
    assert coordinator.data is None
    assert coordinator._consecutive_poll_failures == 1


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


INCOMPLETE_DATA: list[dict] = [
    {},
    {"serial_number": "P030T020Z2112060928"},
    {"serial_number": "P030T020Z2112060928", "tower_attributes": []},
    {"serial_number": "P030T020Z2112060928", "tower_attributes": "invalid"},
]


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Return the coordinator's warnings about tolerated failed polls."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "custom_components.byd_hvs.coordinator"
        and record.levelno == logging.WARNING
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("error", POLL_ERRORS, ids=lambda e: type(e).__name__)
async def test_mid_operation_error_sets_unavailable_and_recovers(
    hass: HomeAssistant, error: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    """Two consecutive errors keep data; the third makes sensors unavailable."""
    fake = FakeBYDHVS(data=make_battery_data(soc=80, power=500))
    entry = make_config_entry()
    caplog.set_level(logging.INFO, logger="custom_components.byd_hvs.coordinator")

    with patch("custom_components.byd_hvs.coordinator.bydhvs.BYDHVS", return_value=fake):
        coordinator = BYDHVSDataUpdateCoordinator(hass, entry)
        await coordinator.async_config_entry_first_refresh()
        assert coordinator.last_update_success is True
        assert coordinator.data["soc"] == 80
        previous = coordinator.data

        # Simulate a battery outage mid-operation.
        fake.error = error
        assert MAX_CONSECUTIVE_POLL_FAILURES == 3

        # Failures 1 and 2: keep the previous data and stay available.
        for count in (1, 2):
            await coordinator.async_refresh()
            assert coordinator.last_update_success is True
            assert coordinator.data is previous
            assert coordinator._consecutive_poll_failures == count

        # Each tolerated failure logs exactly one warning with its count.
        assert _warnings(caplog) == [
            f"Polling BYD HVS @ {DEFAULT_IP_ADDRESS}:{DEFAULT_PORT} failed "
            f"({count}/3), keeping last values: {error}"
            for count in (1, 2)
        ]

        # Failure 3 and every further failure: unavailable.
        for count in (3, 4):
            await coordinator.async_refresh()
            assert coordinator.last_update_success is False
            assert coordinator._consecutive_poll_failures == count
        assert len(_warnings(caplog)) == 2

        # Simulate battery coming back online with fresh data.
        fake.error = None
        fake.set_data(make_battery_data(soc=72, power=-1200))
        await coordinator.async_refresh()
        assert coordinator.last_update_success is True
        assert coordinator.data["soc"] == 72
        assert coordinator.data["power"] == -1200
        assert coordinator._consecutive_poll_failures == 0
        assert "recovered after 4 failed poll(s)" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_data", INCOMPLETE_DATA)
async def test_mid_operation_incomplete_data_keeps_previous_until_threshold(
    hass: HomeAssistant, bad_data: dict
) -> None:
    """Missing or incomplete data is tolerated twice and never published."""
    fake = FakeBYDHVS(data=make_battery_data(soc=80))
    entry = make_config_entry()

    with patch("custom_components.byd_hvs.coordinator.bydhvs.BYDHVS", return_value=fake):
        coordinator = BYDHVSDataUpdateCoordinator(hass, entry)
        await coordinator.async_config_entry_first_refresh()
        previous = coordinator.data

        fake.set_data(bad_data)
        for count in (1, 2):
            await coordinator.async_refresh()
            assert coordinator.last_update_success is True
            assert coordinator.data is previous
            assert coordinator._consecutive_poll_failures == count

        # The third consecutive incomplete poll marks the update as failed.
        await coordinator.async_refresh()
        assert coordinator.last_update_success is False

        # A complete poll restores availability and resets the counter.
        fake.set_data(make_battery_data(soc=70))
        await coordinator.async_refresh()
        assert coordinator.last_update_success is True
        assert coordinator.data["soc"] == 70
        assert coordinator._consecutive_poll_failures == 0


@pytest.mark.asyncio
async def test_successful_poll_resets_consecutive_failure_counter(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Failures separated by a successful poll are not added together."""
    fake = FakeBYDHVS()
    entry = make_config_entry()
    caplog.set_level(logging.INFO, logger="custom_components.byd_hvs.coordinator")

    with patch("custom_components.byd_hvs.coordinator.bydhvs.BYDHVS", return_value=fake):
        coordinator = BYDHVSDataUpdateCoordinator(hass, entry)
        await coordinator.async_config_entry_first_refresh()

        # Repeat two mixed failures followed by a success several times.
        for _ in range(3):
            fake.error = BYDHVSConnectionError("Modbus exception 0x04")
            await coordinator.async_refresh()
            assert coordinator._consecutive_poll_failures == 1

            fake.error = None
            fake.set_data({})
            await coordinator.async_refresh()
            assert coordinator._consecutive_poll_failures == 2
            assert coordinator.last_update_success is True

            fake.set_data(make_battery_data(soc=75))
            await coordinator.async_refresh()
            assert coordinator.last_update_success is True
            assert coordinator._consecutive_poll_failures == 0

        # Recovery is logged only after failed polls, not after normal polls.
        assert caplog.text.count("recovered after 2 failed poll(s)") == 3
        await coordinator.async_refresh()
        assert caplog.text.count("recovered after") == 3


@pytest.mark.asyncio
async def test_repeated_failures_without_previous_data_raise(
    hass: HomeAssistant,
) -> None:
    """Without any successful poll, every failure raises ConfigEntryNotReady."""
    fake = FakeBYDHVS(error=BYDHVSConnectionError("connection reset"))
    entry = make_config_entry()

    with patch("custom_components.byd_hvs.coordinator.bydhvs.BYDHVS", return_value=fake):
        coordinator = BYDHVSDataUpdateCoordinator(hass, entry)
        for count in (1, 2):
            with pytest.raises(ConfigEntryNotReady):
                await coordinator.async_config_entry_first_refresh()
            assert coordinator.last_update_success is False
            assert coordinator.data is None
            assert coordinator._consecutive_poll_failures == count

        # Setup succeeds once the battery responds.
        fake.error = None
        await coordinator.async_config_entry_first_refresh()
        assert coordinator.last_update_success is True
        assert coordinator._consecutive_poll_failures == 0
