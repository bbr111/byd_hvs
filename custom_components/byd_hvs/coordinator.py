"""DataUpdateCoordinator for the BYD HVS Battery integration."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

import bydhvs
from bydhvs import BYDHVSConnectionError, BYDHVSError, BYDHVSTimeoutError
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import DEFAULT_PORT, DEFAULT_SCAN_INTERVAL, DOMAIN

_LOGGER = logging.getLogger(__name__)

# Typed config entry alias: Home Assistant stores the battery coordinator on
# entry.runtime_data during async_setup_entry so all platforms (sensor, update)
# can access it directly without hass.data lookups or dispatcher signals.
BYDHVSConfigEntry = ConfigEntry["BYDHVSDataUpdateCoordinator"]


class BYDHVSDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinate periodic polling of a single BYD HVS battery."""

    def __init__(self, hass: HomeAssistant, entry: BYDHVSConfigEntry) -> None:
        """Initialize the battery client and Home Assistant update coordinator."""
        self.ip_address: str = entry.data["ip_address"]
        self.port: int = entry.data.get("port", DEFAULT_PORT)
        scan_interval: int = entry.data.get("scan_interval", DEFAULT_SCAN_INTERVAL)

        # Single bydhvs client shared with the sensor and update platforms.
        self.battery = bydhvs.BYDHVS(self.ip_address, self.port)

        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=entry,
            update_interval=timedelta(seconds=scan_interval),
        )

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch fresh data from the BYD HVS battery."""
        _LOGGER.debug("Starting data retrieval from the BYD HVS Battery")

        try:
            await self.battery.poll()
            data = self.battery.get_data()

            if not data:
                _LOGGER.warning(
                    "No data received from BYD HVS, keeping previous values"
                )
                return self.data or {}

            # Validate structure
            if "tower_attributes" not in data or not isinstance(
                data["tower_attributes"], list
            ):
                _LOGGER.warning(
                    "Malformed data: tower_attributes missing or invalid → %s", data
                )
                return self.data or {}

            _LOGGER.debug("Data block: %s", data)
            _LOGGER.debug("Data retrieval successfully completed")

            return data

        except (BYDHVSConnectionError, BYDHVSTimeoutError) as err:
            _LOGGER.warning(
                "Connection/timeout issue with BYD HVS @ %s:%s – %s",
                self.ip_address,
                self.port,
                err,
            )
            return self.data or {}

        except BYDHVSError as err:
            _LOGGER.error(
                "General BYD HVS error @ %s:%s – %s",
                self.ip_address,
                self.port,
                err,
            )
            return self.data or {}

        except TimeoutError as err:
            _LOGGER.warning(
                "Async timeout while polling BYD HVS @ %s:%s – %s",
                self.ip_address,
                self.port,
                err,
            )
            return self.data or {}

        except (ValueError, AttributeError, TypeError):
            _LOGGER.exception(
                "Data processing error from BYD HVS @ %s:%s",
                self.ip_address,
                self.port,
            )
            return self.data or {}
