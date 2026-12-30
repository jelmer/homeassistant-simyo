"""DataUpdateCoordinator for the Simyo integration."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import SimyoApiError, SimyoAuthError, SimyoClient, redact
from .const import (
    CONF_RELOGIN_BLOCKED,
    CONF_SESSION_TOKEN,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


class SimyoCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinates polling of the Simyo API."""

    def __init__(
        self, hass: HomeAssistant, client: SimyoClient, entry: ConfigEntry
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}-{client.phone_number}",
            update_interval=DEFAULT_SCAN_INTERVAL,
        )
        self.client = client
        self._entry = entry

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            data = await self.client.fetch_all()
        except SimyoAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except SimyoApiError as err:
            raise UpdateFailed(str(err)) from err
        finally:
            self._save_session()
        _LOGGER.debug("Fetched %s", redact(data))
        return data

    def _save_session(self) -> None:
        """Keep the entry in step with the client's session.

        Restoring the session after a restart avoids a new login, which may
        need a new verification code. Restoring the block on automatic logins
        avoids one that is known to need the user.
        """
        data = {
            **self._entry.data,
            CONF_SESSION_TOKEN: self.client.session_token,
            CONF_RELOGIN_BLOCKED: self.client.relogin_blocked,
        }
        if data != self._entry.data:
            self.hass.config_entries.async_update_entry(self._entry, data=data)
