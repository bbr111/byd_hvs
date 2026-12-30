"""DataUpdateCoordinator for the BYD HVS Battery integration."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

import bydhvs
from bydhvs import BYDHVSConnectionError, BYDHVSError, BYDHVSTimeoutError
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)

from .const import (
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_CONSECUTIVE_POLL_FAILURES,
)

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

        # Number of failed polls since the last successful one (per battery).
        self._consecutive_poll_failures = 0

        # Single bydhvs client shared with the sensor and update platforms.
        self.battery = bydhvs.BYDHVS(self.ip_address, self.port)

        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=entry,
            update_interval=timedelta(seconds=scan_interval),
        )

    @property
    def consecutive_poll_failures(self) -> int:
        """Return the number of failed polls since the last successful poll."""
        # Read-only access for sensors; only the polling logic changes the counter.
        return self._consecutive_poll_failures

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch fresh data from the BYD HVS battery.

        Isolated failures keep the data of the last complete poll, so sensors
        stay available. Raises UpdateFailed if there is no previous data yet or
        if MAX_CONSECUTIVE_POLL_FAILURES polls failed in a row.
        Home Assistant handles UpdateFailed in two ways:
        - During setup (async_config_entry_first_refresh), it converts it to
          ConfigEntryNotReady and retries setup automatically.
        - During normal polling, it sets last_update_success = False, logs the
          outage once, marks all CoordinatorEntity sensors unavailable, and
          recovers automatically on the next successful poll.
        """
        # Step 1: Fetch and validate a complete set of battery data.
        try:
            data = await self._async_fetch_data()
        except UpdateFailed as failure:
            # Step 2a: Count the failure. Only consecutive failures add up.
            self._consecutive_poll_failures += 1

            # Step 2b: Tolerate one or two isolated failures if we already have
            # complete data. Without previous data (first refresh during setup),
            # or after too many consecutive failures, raise so HA marks the
            # update as failed.
            if (
                self.data
                and self._consecutive_poll_failures < MAX_CONSECUTIVE_POLL_FAILURES
            ):
                _LOGGER.warning(
                    "Polling BYD HVS @ %s:%s failed (%d/%d), keeping last values: %s",
                    self.ip_address,
                    self.port,
                    self._consecutive_poll_failures,
                    MAX_CONSECUTIVE_POLL_FAILURES,
                    failure.__cause__ if failure.__cause__ is not None else failure,
                )
                # self.data is the last complete snapshot; incomplete or missing
                # data from this failed poll is never published.
                return self.data
            raise

        # Step 3: The poll succeeded. Reset the counter and log the recovery
        # if the previous poll had failed.
        if self._consecutive_poll_failures > 0:
            _LOGGER.info(
                "Polling BYD HVS @ %s:%s recovered after %d failed poll(s)",
                self.ip_address,
                self.port,
                self._consecutive_poll_failures,
            )
            self._consecutive_poll_failures = 0
        return data

    async def _async_fetch_data(self) -> dict[str, Any]:
        """Poll the battery and return its data after checking completeness."""
        _LOGGER.debug(
            "Starting data retrieval from BYD HVS @ %s:%s",
            self.ip_address,
            self.port,
        )

        try:
            await self.battery.poll()
        except BYDHVSTimeoutError as err:
            raise UpdateFailed(
                f"Timeout polling BYD HVS @ {self.ip_address}:{self.port}: {err}"
            ) from err
        except BYDHVSConnectionError as err:
            # Also covers BYDHVSProtocolError (a subclass of BYDHVSConnectionError)
            # in newer python-bydhvs versions.
            raise UpdateFailed(
                f"Connection error polling BYD HVS @ {self.ip_address}:{self.port}: {err}"
            ) from err
        except BYDHVSError as err:
            raise UpdateFailed(
                f"Error polling BYD HVS @ {self.ip_address}:{self.port}: {err}"
            ) from err
        except TimeoutError as err:
            raise UpdateFailed(
                f"Async timeout polling BYD HVS @ {self.ip_address}:{self.port}: {err}"
            ) from err

        data = self.battery.get_data()
        if not data:
            raise UpdateFailed(
                f"No data received from BYD HVS @ {self.ip_address}:{self.port}"
            )

        towers = data.get("tower_attributes")
        if not isinstance(towers, list) or not towers:
            raise UpdateFailed(
                f"Incomplete data from BYD HVS @ {self.ip_address}:{self.port}: "
                "tower_attributes missing or empty"
            )

        _LOGGER.debug("Data block: %s", data)
        _LOGGER.debug("Data retrieval successfully completed")
        return data
