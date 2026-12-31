"""
Custom integration to integrate RCT Power with Home Assistant.

For more details about this integration, please refer to
https://github.com/Singleton15/home-assistant-rct-power-integration
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, timedelta
from typing import Any, cast

import aiohttp
import homeassistant.helpers.config_validation as cv
import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_PORT
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassEntryKey

from .const import (
    CONF_ALLOW_WRITES,
    CONF_CONFIG_ENTRY_ID,
    CONF_GOD_MODE,
    CONF_HOSTNAME,
    CONF_RESTART_SERIAL_NUMBER,
    DOMAIN,
    LOGGER,
    PLATFORMS,
    RESTART_WAIT_SECONDS,
    SERVICE_RESTART_COMMUNICATION,
    SERVICE_SET_INVERTER_TIME,
    SERVICE_SET_POLLING_INTERVAL,
    ConfMissedResponseTolerance,
    ConfScanInterval,
    EntityUpdatePriority,
    MissedResponseToleranceDefault,
    ScanIntervalDefault,
)
from .coordinator import RctPowerDataUpdateCoordinator
from .lib.api import RctPowerApiClient, ValidApiResponse
from .lib.entities import all_entity_descriptions
from .lib.entity import RctPowerEntityDescription, resolve_object_infos
from .lib.registry import REGISTRY
from .models import RctConfEntryData, RctConfEntryOptions

RCT_DATA_KEY: HassEntryKey[RctData] = HassEntryKey(DOMAIN)

type RctConfigEntry = ConfigEntry[RctData]


@dataclass
class RctData:
    update_coordinators: dict[EntityUpdatePriority, RctPowerDataUpdateCoordinator]
    options: dict[str, Any]
    polling_interval_listeners: set[Callable[[], None]] = field(default_factory=set)


_SCAN_INTERVAL_OPTIONS: dict[
    EntityUpdatePriority, tuple[ConfScanInterval, ScanIntervalDefault]
] = {
    EntityUpdatePriority.VERY_FREQUENT: (
        ConfScanInterval.VERY_FREQUENT,
        ScanIntervalDefault.VERY_FREQUENT,
    ),
    EntityUpdatePriority.FREQUENT: (
        ConfScanInterval.FREQUENT,
        ScanIntervalDefault.FREQUENT,
    ),
    EntityUpdatePriority.INFREQUENT: (
        ConfScanInterval.INFREQUENT,
        ScanIntervalDefault.INFREQUENT,
    ),
    EntityUpdatePriority.STATIC: (
        ConfScanInterval.STATIC,
        ScanIntervalDefault.STATIC,
    ),
}
_SCAN_INTERVAL_OPTION_KEYS = {
    option.value for option, _ in _SCAN_INTERVAL_OPTIONS.values()
}
_MISSED_RESPONSE_TOLERANCE_OPTIONS = {
    ConfMissedResponseTolerance.VERY_FREQUENT: MissedResponseToleranceDefault.VERY_FREQUENT,
    ConfMissedResponseTolerance.FREQUENT: MissedResponseToleranceDefault.FREQUENT,
    ConfMissedResponseTolerance.INFREQUENT: MissedResponseToleranceDefault.INFREQUENT,
    ConfMissedResponseTolerance.STATIC: MissedResponseToleranceDefault.STATIC,
}


def _scan_interval(options: RctConfEntryOptions, priority: EntityUpdatePriority) -> int:
    option, default = _SCAN_INTERVAL_OPTIONS[priority]
    return options.get(option, default)


def _validate_interval_seconds(value: Any) -> int:
    if isinstance(value, bool):
        raise vol.Invalid("Polling interval must be a positive whole number of seconds")
    try:
        interval_seconds = int(value)
    except (TypeError, ValueError, OverflowError) as err:
        raise vol.Invalid(
            "Polling interval must be a positive whole number of seconds"
        ) from err
    if interval_seconds < 1 or interval_seconds != value:
        raise vol.Invalid("Polling interval must be a positive whole number of seconds")
    return interval_seconds


def _normalized_options(
    entry: RctConfigEntry, options: RctConfEntryOptions
) -> dict[str, Any]:
    """Treat omitted defaults as unchanged when comparing config entry options."""
    normalized_options = dict(options)
    for option, default in _SCAN_INTERVAL_OPTIONS.values():
        normalized_options.setdefault(option.value, default)
    for option, default in _MISSED_RESPONSE_TOLERANCE_OPTIONS.items():
        normalized_options.setdefault(option.value, default)
    normalized_options.setdefault(CONF_ALLOW_WRITES, False)
    normalized_options.setdefault(CONF_GOD_MODE, False)
    normalized_options.setdefault(CONF_RESTART_SERIAL_NUMBER, entry.unique_id)
    return normalized_options


def _apply_polling_intervals(
    entry: RctConfigEntry, options: RctConfEntryOptions
) -> None:
    """Apply configured polling intervals to the running coordinators."""
    data = entry.runtime_data
    for priority, coordinator in data.update_coordinators.items():
        coordinator.update_interval = timedelta(
            seconds=_scan_interval(options, priority)
        )
    data.options = _normalized_options(entry, options)
    for listener in tuple(data.polling_interval_listeners):
        listener()


def object_ids_for_update_priority(
    update_priority: EntityUpdatePriority,
    entry_id: str,
    entity_enabled_by_unique_id: dict[str, bool],
    god_mode_enabled: bool = False,
) -> list[int]:
    """Collect object IDs needed by enabled entities for an update priority."""
    return list(
        {
            object_info.object_id
            for entity_description in all_entity_descriptions
            if entity_description.update_priority == update_priority
            and (god_mode_enabled or not entity_description.requires_god_mode)
            and entity_enabled_by_unique_id.get(
                _entity_unique_id(entry_id, entity_description),
                entity_description.entity_registry_enabled_default is not False,
            )
            for object_info in resolve_object_infos(entity_description)
        }
    )


def _entity_unique_id(
    entry_id: str, entity_description: RctPowerEntityDescription
) -> str:
    if entity_description.unique_id:
        return f"{entry_id}-{entity_description.unique_id}"

    object_ids = [
        str(object_info.object_id)
        for object_info in resolve_object_infos(entity_description)
    ]
    return "-".join([entry_id, *object_ids])


async def _async_send_restart_request(
    hass: HomeAssistant, entry: RctConfigEntry, serial_number: str
) -> None:
    session = async_get_clientsession(hass)
    async with session.get(
        f"http://{entry.data[CONF_HOSTNAME]}/EN/restart.html",
        headers={"Authorization": aiohttp.encode_basic_auth("admin", serial_number)},
        timeout=aiohttp.ClientTimeout(total=10),
    ) as response:
        response.raise_for_status()
        body = await response.read()
        if b"rebooting" not in body.lower():
            raise HomeAssistantError(
                "The inverter response did not confirm that it is rebooting"
            )
        LOGGER.info(
            "RCT Power inverter %s confirmed that it is rebooting",
            entry.unique_id or entry.entry_id,
        )


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Register integration-wide services."""

    async def async_restart_communication(call: ServiceCall) -> None:
        entry_id = call.data[CONF_CONFIG_ENTRY_ID]
        entry = cast(
            RctConfigEntry | None, hass.config_entries.async_get_entry(entry_id)
        )
        if entry is None or entry.domain != DOMAIN:
            raise HomeAssistantError(f"Unknown RCT Power config entry: {entry_id}")
        options = cast(RctConfEntryOptions, entry.options)
        serial_number = options.get(CONF_RESTART_SERIAL_NUMBER) or entry.unique_id
        if not serial_number:
            raise HomeAssistantError(
                "Configure the inverter serial number in the RCT Power options "
                "before restarting communication"
            )

        restart_locks: dict[str, asyncio.Lock] = hass.data.setdefault(
            f"{DOMAIN}_restart_locks", {}
        )
        lock = restart_locks.setdefault(entry_id, asyncio.Lock())
        async with lock:
            if entry.state is not ConfigEntryState.LOADED:
                raise HomeAssistantError(
                    f"RCT Power config entry {entry_id} is not loaded"
                )
            if not await hass.config_entries.async_unload(entry_id):
                raise HomeAssistantError(
                    f"Failed to stop communication for RCT Power config entry {entry_id}"
                )

            try:
                await _async_send_restart_request(hass, entry, serial_number)
            except (aiohttp.ClientError, TimeoutError) as err:
                raise HomeAssistantError(
                    f"Failed to restart communication for RCT Power config entry {entry_id}"
                ) from err
            finally:
                await asyncio.sleep(RESTART_WAIT_SECONDS)
                if not await hass.config_entries.async_setup(entry_id):
                    raise HomeAssistantError(
                        f"Failed to resume communication for RCT Power config entry {entry_id}"
                    )

    async def async_set_inverter_time(call: ServiceCall) -> None:
        entry_id = call.data[CONF_CONFIG_ENTRY_ID]
        entry = cast(
            RctConfigEntry | None, hass.config_entries.async_get_entry(entry_id)
        )
        if entry is None or entry.domain != DOMAIN:
            raise HomeAssistantError(f"Unknown RCT Power config entry: {entry_id}")
        if entry.state is not ConfigEntryState.LOADED:
            raise HomeAssistantError(
                f"RCT Power config entry {entry_id} is not loaded"
            )

        requested_time = call.data["timestamp"]
        if requested_time.tzinfo is None or requested_time.utcoffset() is None:
            requested_time = requested_time.replace(
                tzinfo=dt_util.get_default_time_zone()
            )
        local_time = dt_util.as_local(requested_time)
        requested_timestamp = int(
            local_time.replace(tzinfo=UTC).timestamp()
        )
        if not 0 <= requested_timestamp <= 0xFFFFFFFF:
            raise HomeAssistantError(
                "The inverter timestamp must fit in an unsigned 32-bit integer"
            )

        coordinator = entry.runtime_data.update_coordinators[
            EntityUpdatePriority.VERY_FREQUENT
        ]
        client = coordinator.client
        set_object_id = REGISTRY.get_by_name("flash_rtc.time_stamp_set").object_id

        try:
            write_response = await client.async_write_value(
                set_object_id, requested_timestamp
            )
            if (
                not isinstance(write_response, ValidApiResponse)
                or write_response.object_id != set_object_id
                or not isinstance(write_response.value, int)
                or isinstance(write_response.value, bool)
                or write_response.value != requested_timestamp
            ):
                raise HomeAssistantError(
                    "The inverter did not confirm the requested clock-setting value"
                )
        except (OSError, TimeoutError) as err:
            raise HomeAssistantError(
                f"Failed to write the RCT Power inverter time: {err}"
            ) from err

        LOGGER.info(
            "Set RCT Power inverter %s clock to %s; setter echoed the requested value",
            entry.unique_id or entry.entry_id,
            requested_timestamp,
        )

    async def async_set_polling_interval(call: ServiceCall) -> None:
        entry_id = call.data[CONF_CONFIG_ENTRY_ID]
        entry = cast(
            RctConfigEntry | None, hass.config_entries.async_get_entry(entry_id)
        )
        if entry is None or entry.domain != DOMAIN:
            raise HomeAssistantError(f"Unknown RCT Power config entry: {entry_id}")
        if entry.state is not ConfigEntryState.LOADED:
            raise HomeAssistantError(f"RCT Power config entry {entry_id} is not loaded")

        priority = EntityUpdatePriority[call.data["polling_group"].upper()]
        option, _ = _SCAN_INTERVAL_OPTIONS[priority]
        interval_seconds = call.data["interval_seconds"]
        updated_options = {
            **entry.options,
            option: interval_seconds,
        }
        hass.config_entries.async_update_entry(entry, options=updated_options)
        _apply_polling_intervals(entry, cast(RctConfEntryOptions, updated_options))

        LOGGER.info(
            "Set RCT Power inverter %s %s polling interval to %s seconds",
            entry.unique_id or entry.entry_id,
            priority.name.lower(),
            interval_seconds,
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_RESTART_COMMUNICATION,
        async_restart_communication,
        schema=vol.Schema({vol.Required(CONF_CONFIG_ENTRY_ID): cv.string}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_INVERTER_TIME,
        async_set_inverter_time,
        schema=vol.Schema(
            {
                vol.Required(CONF_CONFIG_ENTRY_ID): cv.string,
                vol.Required("timestamp"): cv.datetime,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_POLLING_INTERVAL,
        async_set_polling_interval,
        schema=vol.Schema(
            {
                vol.Required(CONF_CONFIG_ENTRY_ID): cv.string,
                vol.Required("polling_group"): vol.In(
                    [priority.name.lower() for priority in EntityUpdatePriority]
                ),
                vol.Required("interval_seconds"): _validate_interval_seconds,
            }
        ),
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: RctConfigEntry) -> bool:
    """Set up this integration using UI."""
    data = cast(RctConfEntryData, entry.data)
    options = cast(RctConfEntryOptions, entry.options)

    client = RctPowerApiClient(
        hostname=data[CONF_HOSTNAME],
        port=data[CONF_PORT],
    )
    entity_registry = er.async_get(hass)
    entity_enabled_by_unique_id = {
        entity_entry.unique_id: entity_entry.disabled_by is None
        for entity_entry in er.async_entries_for_config_entry(
            entity_registry, entry.entry_id
        )
    }
    god_mode_enabled = options.get(CONF_GOD_MODE, False)

    very_frequent_update_coordinator = RctPowerDataUpdateCoordinator(
        hass=hass,
        entry=entry,
        client=client,
        name_suffix="very_frequent",
        object_ids=object_ids_for_update_priority(
            EntityUpdatePriority.VERY_FREQUENT,
            entry.entry_id,
            entity_enabled_by_unique_id,
            god_mode_enabled,
        ),
        update_interval=_scan_interval(options, EntityUpdatePriority.VERY_FREQUENT),
        missed_response_tolerance=options.get(
            ConfMissedResponseTolerance.VERY_FREQUENT,
            MissedResponseToleranceDefault.VERY_FREQUENT,
        ),
    )

    frequent_update_coordinator = RctPowerDataUpdateCoordinator(
        hass=hass,
        entry=entry,
        client=client,
        name_suffix="frequent",
        object_ids=object_ids_for_update_priority(
            EntityUpdatePriority.FREQUENT,
            entry.entry_id,
            entity_enabled_by_unique_id,
            god_mode_enabled,
        ),
        update_interval=_scan_interval(options, EntityUpdatePriority.FREQUENT),
        missed_response_tolerance=options.get(
            ConfMissedResponseTolerance.FREQUENT,
            MissedResponseToleranceDefault.FREQUENT,
        ),
    )

    infrequent_update_coordinator = RctPowerDataUpdateCoordinator(
        hass=hass,
        entry=entry,
        client=client,
        name_suffix="infrequent",
        object_ids=object_ids_for_update_priority(
            EntityUpdatePriority.INFREQUENT,
            entry.entry_id,
            entity_enabled_by_unique_id,
            god_mode_enabled,
        ),
        update_interval=_scan_interval(options, EntityUpdatePriority.INFREQUENT),
        missed_response_tolerance=options.get(
            ConfMissedResponseTolerance.INFREQUENT,
            MissedResponseToleranceDefault.INFREQUENT,
        ),
    )

    static_update_coordinator = RctPowerDataUpdateCoordinator(
        hass=hass,
        entry=entry,
        client=client,
        name_suffix="static",
        object_ids=object_ids_for_update_priority(
            EntityUpdatePriority.STATIC,
            entry.entry_id,
            entity_enabled_by_unique_id,
            god_mode_enabled,
        ),
        update_interval=_scan_interval(options, EntityUpdatePriority.STATIC),
        missed_response_tolerance=options.get(
            ConfMissedResponseTolerance.STATIC,
            MissedResponseToleranceDefault.STATIC,
        ),
    )

    def update_slave_workaround() -> None:
        network_mode = static_update_coordinator.get_valid_value_or(
            REGISTRY.get_by_name("wifi.sockb_protocol").object_id, -1
        )
        frequent_update_coordinator.slave_workaround_object_id = (
            REGISTRY.get_by_name("battery.soc_target").object_id
            if network_mode == 2
            else None
        )

    entry.async_on_unload(
        static_update_coordinator.async_add_listener(update_slave_workaround)
    )

    for coordinator in (
        static_update_coordinator,
        very_frequent_update_coordinator,
        frequent_update_coordinator,
        infrequent_update_coordinator,
    ):
        try:
            await coordinator.async_config_entry_first_refresh()
        except ConfigEntryNotReady as err:
            LOGGER.warning(
                "Initial %s polling failed; continuing setup and retrying in the "
                "background: %s",
                coordinator.update_priority,
                err,
            )

    entry.runtime_data = RctData(
        {
            EntityUpdatePriority.VERY_FREQUENT: very_frequent_update_coordinator,
            EntityUpdatePriority.FREQUENT: frequent_update_coordinator,
            EntityUpdatePriority.INFREQUENT: infrequent_update_coordinator,
            EntityUpdatePriority.STATIC: static_update_coordinator,
        },
        _normalized_options(entry, options),
    )

    entry.async_on_unload(entry.add_update_listener(async_update_listener))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: RctConfigEntry) -> bool:
    """Handle removal of an entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_reload_entry(hass: HomeAssistant, entry: RctConfigEntry) -> None:
    """Reload config entry."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_update_listener(hass: HomeAssistant, entry: RctConfigEntry) -> None:
    """Apply polling interval changes without reloading the config entry."""
    data = entry.runtime_data
    current_options = _normalized_options(
        entry, cast(RctConfEntryOptions, entry.options)
    )
    changed_options = {
        key
        for key in data.options.keys() | current_options.keys()
        if data.options.get(key) != current_options.get(key)
    }

    if changed_options <= _SCAN_INTERVAL_OPTION_KEYS:
        if changed_options:
            _apply_polling_intervals(entry, cast(RctConfEntryOptions, current_options))
        return

    await async_reload_entry(hass, entry)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: RctConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Allow removing a device only if none of its entities is available.

    Devices can be orphaned when a serial number changes or could not be read.
    """
    entity_registry = er.async_get(hass)
    for entity_entry in er.async_entries_for_device(
        entity_registry, device_entry.id, include_disabled_entities=True
    ):
        state = hass.states.get(entity_entry.entity_id)
        if state is not None and state.state != "unavailable":
            return False
    return True
