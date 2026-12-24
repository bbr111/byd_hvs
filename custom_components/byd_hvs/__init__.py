"""BYD HVS Battery Integration for Home Assistant."""

from __future__ import annotations

import logging

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from .coordinator import BYDHVSConfigEntry, BYDHVSDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS = ["sensor", "update"]


async def async_setup_entry(hass: HomeAssistant, entry: BYDHVSConfigEntry) -> bool:
    """Set up BYD HVS Battery from a config entry."""
    coordinator = BYDHVSDataUpdateCoordinator(hass, entry)

    # Fetch initial data before setting up platforms. If the first poll fails,
    # Home Assistant raises ConfigEntryNotReady and retries setup automatically.
    await coordinator.async_config_entry_first_refresh()

    # The serial number is part of every entity unique_id. Without a stable
    # fallback, an incomplete first poll would register orphaned "byd__<sensor>"
    # entities. The config entry unique_id is set to the serial during setup.
    serial = (
        getattr(coordinator.battery, "hvs_serial", "")
        or entry.unique_id
        or entry.data.get("serial_number")
        or ""
    )
    if not serial or not (coordinator.data or {}).get("tower_attributes"):
        raise ConfigEntryNotReady(
            "BYD HVS did not return complete data during setup "
            "(serial number or tower data missing)"
        )
    coordinator.battery.hvs_serial = serial

    # Expose the coordinator to all platforms via entry.runtime_data.
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: BYDHVSConfigEntry) -> bool:
    """Unload BYD HVS Battery config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_reload_entry(hass: HomeAssistant, entry: BYDHVSConfigEntry) -> None:
    """Reload BYD HVS Battery config entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)
