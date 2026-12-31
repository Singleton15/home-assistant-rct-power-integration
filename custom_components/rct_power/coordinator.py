from __future__ import annotations

from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN, EVENT_UPDATE_COMPLETE, LOGGER
from .lib.api import (
    ApiResponseValue,
    InvalidApiResponse,
    RctPowerApiClient,
    RctPowerData,
    ValidApiResponse,
)


class RctPowerDataUpdateCoordinator(DataUpdateCoordinator[RctPowerData]):
    """Class to manage fetching data from the rct power inverter API."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        *,
        client: RctPowerApiClient,
        name_suffix: str,
        object_ids: list[int],
        update_interval: int,  # in seconds
        missed_response_tolerance: int = 0,
        slave_workaround_object_id: int | None = None,
    ) -> None:
        self.client = client
        self.object_ids = object_ids
        self.update_priority = name_suffix
        self.missed_response_tolerance = missed_response_tolerance
        self.slave_workaround_object_id = slave_workaround_object_id
        self._missed_responses: dict[int, int] = {}
        self._last_valid_responses: dict[int, ValidApiResponse] = {}
        self.last_update_had_valid_response = False
        self._update_completed = False
        super().__init__(
            hass=hass,
            config_entry=entry,
            logger=LOGGER,
            name=f"{DOMAIN} {entry.unique_id} {name_suffix}",
            update_interval=timedelta(seconds=update_interval),
        )

    def get_latest_response(
        self, object_id: int
    ) -> ValidApiResponse | InvalidApiResponse | None:
        return (self.data or {}).get(object_id)

    def get_valid_value_or(
        self, object_id: int, default_value: ApiResponseValue
    ) -> ApiResponseValue:
        latest_response = self.get_latest_response(object_id)

        if isinstance(latest_response, ValidApiResponse):
            return latest_response.value
        return default_value

    def has_valid_value(self, object_id: int) -> bool:
        return isinstance(self.get_latest_response(object_id), ValidApiResponse)

    @property
    def has_available_values(self) -> bool:
        return self.last_update_success and any(
            self.has_valid_value(object_id) for object_id in self.object_ids
        )

    def record_valid_response(self, response: ValidApiResponse) -> None:
        """Track a successful write as the latest valid response."""
        self._missed_responses[response.object_id] = 0
        self._last_valid_responses[response.object_id] = response

    async def _async_update_data(self) -> RctPowerData:
        self.last_update_had_valid_response = False
        if not self.object_ids:
            self._update_completed = True
            return {}
        retries = 1
        pending_object_ids = self.object_ids
        responses: RctPowerData = {}
        while pending_object_ids:
            try:
                attempt_responses = await self.client.async_get_data(
                    object_ids=pending_object_ids
                )
            except (OSError, TimeoutError, UpdateFailed) as err:
                LOGGER.debug("Polling %s failed: %s", self.update_priority, err)
                attempt_responses = {}

            failed_object_ids = []
            for object_id in pending_object_ids:
                response = attempt_responses.get(object_id)
                if isinstance(response, ValidApiResponse):
                    responses[object_id] = response
                else:
                    failed_object_ids.append(object_id)
                    if response is not None:
                        responses[object_id] = response

            if not failed_object_ids or retries == 0:
                break

            LOGGER.debug(
                "Retrying %d failed object reads for %s",
                len(failed_object_ids),
                self.update_priority,
            )
            retries -= 1
            pending_object_ids = failed_object_ids

        self.last_update_had_valid_response = any(
            isinstance(response, ValidApiResponse) for response in responses.values()
        )
        data: RctPowerData = {}
        for object_id in self.object_ids:
            response = responses.get(object_id)
            last_valid_response = self._last_valid_responses.get(object_id)
            if (
                object_id == self.slave_workaround_object_id
                and isinstance(response, ValidApiResponse)
                and last_valid_response is not None
                and response.value != last_valid_response.value
            ):
                LOGGER.debug(
                    "Slave workaround: %s (%x) changed from %s to %s; "
                    "requesting it again",
                    self.update_priority,
                    object_id,
                    last_valid_response.value,
                    response.value,
                )
                try:
                    repeated_responses = await self.client.async_get_data(
                        object_ids=[object_id]
                    )
                except (OSError, TimeoutError, UpdateFailed) as err:
                    LOGGER.debug(
                        "Slave workaround: repeated read of object %x failed: %s",
                        object_id,
                        err,
                    )
                    response = None
                else:
                    response = repeated_responses.get(object_id)
                    LOGGER.debug(
                        "Slave workaround: repeated read of object %x returned %s",
                        object_id,
                        response,
                    )
            if isinstance(response, ValidApiResponse):
                self._missed_responses[object_id] = 0
                self._last_valid_responses[object_id] = response
                data[object_id] = response
                continue

            missed_responses = self._missed_responses.get(object_id, 0) + 1
            self._missed_responses[object_id] = missed_responses
            if (
                missed_responses <= self.missed_response_tolerance
                and object_id in self._last_valid_responses
            ):
                data[object_id] = self._last_valid_responses[object_id]
            elif response is not None:
                data[object_id] = response

        self._update_completed = True
        return data

    async def _async_refresh(
        self,
        log_failures: bool = True,
        raise_on_auth_failed: bool = False,
        scheduled: bool = False,
        raise_on_entry_error: bool = False,
    ) -> None:
        """Refresh data and fire an event after coordinator listeners are updated."""
        self._update_completed = False
        await super()._async_refresh(
            log_failures=log_failures,
            raise_on_auth_failed=raise_on_auth_failed,
            scheduled=scheduled,
            raise_on_entry_error=raise_on_entry_error,
        )
        if self._update_completed:
            self.hass.bus.async_fire(
                EVENT_UPDATE_COMPLETE,
                {
                    "config_entry_id": self.config_entry.entry_id,
                    "update_priority": self.update_priority,
                },
            )
