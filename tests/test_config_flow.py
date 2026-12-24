"""Tests for BYDHVSConfigFlow error handling."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from bydhvs import BYDHVSConnectionError, BYDHVSError, BYDHVSTimeoutError
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.byd_hvs.config_flow import BYDHVSConfigFlow
from custom_components.byd_hvs.const import DEFAULT_IP_ADDRESS, DEFAULT_PORT

from .conftest import FakeBYDHVS, make_battery_data


def _user_input() -> dict:
    return {
        "ip_address": DEFAULT_IP_ADDRESS,
        "port": DEFAULT_PORT,
        "scan_interval": 60,
    }


@pytest.mark.asyncio
async def test_user_flow_success(hass: HomeAssistant) -> None:
    """Successful poll creates a config entry keyed by the battery serial."""
    fake = FakeBYDHVS()
    flow = BYDHVSConfigFlow()
    flow.hass = hass
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = lambda: None

    with patch("custom_components.byd_hvs.config_flow.bydhvs.BYDHVS", return_value=fake):
        result = await flow.async_step_user(_user_input())

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == f"BYD Battery {fake.hvs_serial}"
    flow.async_set_unique_id.assert_awaited_once_with(fake.hvs_serial)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "expected_error_key"),
    [
        (BYDHVSTimeoutError("timeout"), "timeout"),
        (BYDHVSConnectionError("refused"), "cannot_connect"),
        (BYDHVSError("generic protocol failure"), "unknown"),
    ],
)
async def test_user_flow_handles_bydhvs_errors(
    hass: HomeAssistant, error: Exception, expected_error_key: str
) -> None:
    """BYDHVS exceptions map cleanly to form errors without unhandled tracebacks."""
    fake = FakeBYDHVS(error=error)
    flow = BYDHVSConfigFlow()
    flow.hass = hass

    with patch("custom_components.byd_hvs.config_flow.bydhvs.BYDHVS", return_value=fake):
        result = await flow.async_step_user(_user_input())

    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {"base": expected_error_key}


@pytest.mark.asyncio
async def test_user_flow_missing_serial_returns_unknown_error(
    hass: HomeAssistant,
) -> None:
    """A poll that succeeds without a serial number shows 'unknown' error."""
    fake = FakeBYDHVS(data=make_battery_data(serial=""))
    flow = BYDHVSConfigFlow()
    flow.hass = hass

    with patch("custom_components.byd_hvs.config_flow.bydhvs.BYDHVS", return_value=fake):
        result = await flow.async_step_user(_user_input())

    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {"base": "unknown"}
