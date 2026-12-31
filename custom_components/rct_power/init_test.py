"""Test RCT Power setup process."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, Mock, patch
from zoneinfo import ZoneInfo

import aiohttp
import pytest
from homeassistant.const import CONF_PORT, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.rct_power import (
    RctData,
    _async_send_restart_request,
    object_ids_for_update_priority,
)
from custom_components.rct_power.const import (
    BATTERY_MODULE_COUNT,
    CONF_CONFIG_ENTRY_ID,
    CONF_ENTITY_PREFIX,
    CONF_HOSTNAME,
    CONF_RESTART_SERIAL_NUMBER,
    DEFAULT_ENTITY_PREFIX,
    DEFAULT_PORT,
    DOMAIN,
    RESTART_WAIT_SECONDS,
    SERVICE_RESTART_COMMUNICATION,
    SERVICE_SET_INVERTER_TIME,
    SERVICE_SET_POLLING_INTERVAL,
    ConfMissedResponseTolerance,
    ConfScanInterval,
    EntityUpdatePriority,
)
from custom_components.rct_power.lib.api import ValidApiResponse
from custom_components.rct_power.lib.entities import all_entity_descriptions
from custom_components.rct_power.lib.entity import resolve_object_infos
from custom_components.rct_power.lib.registry import REGISTRY


def test_object_ids_excludes_registry_disabled_entity(monkeypatch) -> None:
    """Object IDs used only by a disabled entity are not polled."""
    entity_description = next(
        description
        for description in all_entity_descriptions
        if description.unique_id is not None
    )
    monkeypatch.setattr(
        "custom_components.rct_power.all_entity_descriptions", [entity_description]
    )

    assert (
        object_ids_for_update_priority(
            entity_description.update_priority,
            "test-entry",
            {f"test-entry-{entity_description.unique_id}": False},
        )
        == []
    )


def test_object_ids_excludes_default_disabled_entity(monkeypatch) -> None:
    """Object IDs for entities disabled by default are not polled."""
    entity_description = next(
        description
        for description in all_entity_descriptions
        if description.entity_registry_enabled_default is False
    )
    monkeypatch.setattr(
        "custom_components.rct_power.all_entity_descriptions", [entity_description]
    )

    assert (
        object_ids_for_update_priority(
            entity_description.update_priority, "test-entry", {}
        )
        == []
    )


def test_object_ids_includes_user_enabled_default_disabled_entity(
    monkeypatch,
) -> None:
    """An explicit registry enablement overrides the default-disabled setting."""
    entity_description = next(
        description
        for description in all_entity_descriptions
        if description.entity_registry_enabled_default is False
    )
    monkeypatch.setattr(
        "custom_components.rct_power.all_entity_descriptions", [entity_description]
    )
    unique_id = (
        f"test-entry-{entity_description.unique_id}"
        if entity_description.unique_id
        else "-".join(
            [
                "test-entry",
                *(
                    str(object_info.object_id)
                    for object_info in resolve_object_infos(entity_description)
                ),
            ]
        )
    )

    assert set(
        object_ids_for_update_priority(
            entity_description.update_priority,
            "test-entry",
            {unique_id: True},
        )
    ) == {
        object_info.object_id
        for object_info in resolve_object_infos(entity_description)
    }


def test_energy_production_periods_are_disabled_by_default() -> None:
    """Only total energy production entities are enabled by default."""
    production_descriptions = [
        description
        for description in all_entity_descriptions
        if "Energy Production" in description.name
    ]

    assert len(production_descriptions) == 22
    for description in production_descriptions:
        if (
            description.name == "Grid Energy Production Total"
            or description.name.endswith((" Day", " Month", " Year"))
        ):
            assert description.entity_registry_enabled_default is False
        else:
            assert description.entity_registry_enabled_default is not False


def test_grid_energy_periods_are_disabled_by_default() -> None:
    """Grid periods and the non-absolute production total are disabled."""
    grid_descriptions = [
        description
        for description in all_entity_descriptions
        if description.name.startswith("Grid Energy")
    ]

    assert len(grid_descriptions) == 9
    for description in grid_descriptions:
        if (
            description.name == "Grid Energy Production Total"
            or description.name.endswith((" Day", " Month", " Year"))
        ):
            assert description.entity_registry_enabled_default is False
        else:
            assert description.entity_registry_enabled_default is not False


def test_external_sensor_grid_power_is_disabled_by_default() -> None:
    """The RCT App's external-sensor Grid Power entity is disabled by default."""
    [description] = [
        description
        for description in all_entity_descriptions
        if description.name == "Grid Power (External Sensors)"
    ]

    assert description.key == "g_sync.p_ac_sc_sum"
    assert description.entity_registry_enabled_default is False
    [grid_power] = [
        description
        for description in all_entity_descriptions
        if description.name == "Grid Power"
    ]
    assert grid_power.entity_registry_enabled_default is not False


def test_consumer_energy_periods_are_disabled_by_default() -> None:
    """Only total consumer energy is enabled by default."""
    consumer_descriptions = [
        description
        for description in all_entity_descriptions
        if description.name.startswith("Consumer Energy Consumption")
    ]

    assert len(consumer_descriptions) == 4
    for description in consumer_descriptions:
        if description.name.endswith((" Day", " Month", " Year")):
            assert description.entity_registry_enabled_default is False
        else:
            assert description.entity_registry_enabled_default is not False


def test_generator_voltages_are_disabled_by_default() -> None:
    """Generator A and B voltage entities are disabled by default."""
    voltage_descriptions = [
        description
        for description in all_entity_descriptions
        if description.name in {"Generator A Voltage", "Generator B Voltage"}
    ]

    assert {description.name for description in voltage_descriptions} == {
        "Generator A Voltage",
        "Generator B Voltage",
    }
    assert all(
        description.entity_registry_enabled_default is False
        for description in voltage_descriptions
    )


def test_battery_voltage_entities_are_disabled_by_default() -> None:
    """Battery and inverter battery voltage entities are disabled by default."""
    voltage_descriptions = [
        description
        for description in all_entity_descriptions
        if description.name in {"Battery Voltage", "Inverter Battery Voltage"}
    ]

    assert {description.name for description in voltage_descriptions} == {
        "Battery Voltage",
        "Inverter Battery Voltage",
    }
    assert all(
        description.entity_registry_enabled_default is False
        for description in voltage_descriptions
    )


def test_generator_diagnostic_entities_are_disabled_by_default() -> None:
    """Generator A and B diagnostic entities are disabled by default."""
    diagnostic_descriptions = [
        description
        for description in all_entity_descriptions
        if description.entity_category == EntityCategory.DIAGNOSTIC
        and description.name.startswith(("Generator A ", "Generator B "))
    ]

    assert {description.name for description in diagnostic_descriptions} == {
        "Generator A Connected",
        "Generator A MPP Fixed Voltage",
        "Generator A MPP Search Step",
        "Generator A MPP Rescan Correction",
        "Generator B Connected",
        "Generator B MPP Fixed Voltage",
        "Generator B MPP Search Step",
        "Generator B MPP Rescan Correction",
    }
    assert all(
        description.entity_registry_enabled_default is False
        for description in diagnostic_descriptions
    )


def test_selected_diagnostic_entities_are_disabled_by_default() -> None:
    """Selected diagnostic sensors are disabled by default."""
    expected_names = {
        "Battery State of Charge High Target",
        "Battery State of Charge Low Target",
        "Date of Last Update",
        "Insulation Resistance",
        "Insulation Resistance Negative Input",
        "Insulation Resistance Positive Input",
        "Inverter DC Start Voltage",
        "Minimum Insulation Resistance",
    }
    descriptions = [
        description
        for description in all_entity_descriptions
        if description.name in expected_names
    ]

    assert {description.name for description in descriptions} == expected_names
    assert all(
        description.entity_registry_enabled_default is False
        for description in descriptions
    )


def test_requested_battery_entities_are_diagnostic() -> None:
    """Requested battery summaries and every module entity are diagnostic."""
    diagnostic_names = {
        "Battery Management System Serial Number",
        "Battery Management System Software Version",
        "Battery Charge Total",
        "Battery Discharge Total",
        "Battery Charge Capacity",
        "Battery Cycles",
        "Battery Efficiency",
        "Battery State of Health",
        "Battery Cell Voltage Spread",
        "Battery Weakest Cell Deviation",
        "Battery Max Cell Resistance",
        "Battery Max Cell Resistance Deviation",
        "Battery Flagged Cells",
        "Battery Tower 2 Battery Management System Serial Number",
        "Battery Tower 2 Battery Management System Software Version",
        "Battery Tower 2 Charge Capacity",
        "Battery Tower 2 State of Health",
        "Battery Tower 2 Cell Voltage Spread",
        "Battery Tower 2 Weakest Cell Deviation",
        "Battery Tower 2 Max Cell Resistance",
        "Battery Tower 2 Max Cell Resistance Deviation",
        "Battery Tower 2 Flagged Cells",
        "Battery Connection",
        "Battery Tower 2 Connection",
    }
    descriptions = [
        description
        for description in all_entity_descriptions
        if description.name in diagnostic_names
    ]
    module_descriptions = [
        description
        for description in all_entity_descriptions
        if description.name.startswith(("Battery Module ", "Battery Tower 2 Module "))
    ]

    assert {description.name for description in descriptions} == diagnostic_names
    assert len(module_descriptions) == BATTERY_MODULE_COUNT * 10 * 2
    assert all(
        description.entity_category == EntityCategory.DIAGNOSTIC
        for description in [*descriptions, *module_descriptions]
    )


def test_requested_battery_details_are_disabled_by_default() -> None:
    """Selected voltage, health, and module entities are disabled by default."""
    expected_names = {
        "Battery Maximum Charging Voltage",
        "Battery Minimum Discharging Voltage",
        "Battery State of Health",
        "Battery Tower 2 State of Health",
        "Battery Cell Voltage Spread",
        "Battery Tower 2 Cell Voltage Spread",
        "Battery Max Cell Resistance",
        "Battery Tower 2 Max Cell Resistance",
        "Battery Max Cell Resistance Deviation",
        "Battery Tower 2 Max Cell Resistance Deviation",
        "Battery Weakest Cell Deviation",
        "Battery Tower 2 Weakest Cell Deviation",
    }
    descriptions = [
        description
        for description in all_entity_descriptions
        if description.name in expected_names
    ]
    module_descriptions = [
        description
        for description in all_entity_descriptions
        if description.name.startswith(("Battery Module ", "Battery Tower 2 Module "))
    ]

    assert {description.name for description in descriptions} == expected_names
    assert len(module_descriptions) == BATTERY_MODULE_COUNT * 10 * 2
    assert all(
        description.entity_registry_enabled_default is False
        for description in [*descriptions, *module_descriptions]
    )


def test_god_mode_object_ids_are_only_polled_when_enabled(monkeypatch) -> None:
    """God mode correction values are excluded from polling by default."""
    descriptions = [
        description
        for description in all_entity_descriptions
        if description.requires_god_mode
        and description.update_priority == EntityUpdatePriority.STATIC
    ]
    assert len(descriptions) == 7
    monkeypatch.setattr(
        "custom_components.rct_power.all_entity_descriptions", descriptions
    )

    assert (
        object_ids_for_update_priority(
            EntityUpdatePriority.STATIC, "test-entry", {}, god_mode_enabled=False
        )
        == []
    )
    assert set(
        object_ids_for_update_priority(
            EntityUpdatePriority.STATIC, "test-entry", {}, god_mode_enabled=True
        )
    ) == {
        object_info.object_id
        for description in descriptions
        for object_info in resolve_object_infos(description)
    }


# We can pass fixtures as defined in conftest.py to tell pytest to use the fixture
# for a given test. We can also leverage fixtures and mocks that are available in
# Home Assistant using the pytest_homeassistant plugin.
# Assertions allow you to verify that the return value of whatever is on the left
# side of the assertion matches with the right side.
@pytest.mark.usefixtures("bypass_get_data")
@pytest.mark.parametrize(
    ("network_mode", "has_slave_workaround"),
    [(2, True), (1, False)],
)
async def test_setup_unload_and_reload_entry(
    hass: HomeAssistant, network_mode: int, has_slave_workaround: bool
) -> None:
    """Test entry setup and unload."""
    # Create a mock entry so we don't have to go through config flow
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: DEFAULT_ENTITY_PREFIX,
        },
        options={
            ConfMissedResponseTolerance.VERY_FREQUENT: 1,
            ConfMissedResponseTolerance.FREQUENT: 2,
            ConfMissedResponseTolerance.INFREQUENT: 3,
            ConfMissedResponseTolerance.STATIC: 4,
        },
        entry_id="test",
    )

    config_entry.add_to_hass(hass)
    network_mode_id = REGISTRY.get_by_name("wifi.sockb_protocol").object_id

    async def get_data(object_ids: list[int]) -> dict[int, ValidApiResponse]:
        if network_mode_id not in object_ids:
            return {}
        return {
            network_mode_id: ValidApiResponse(
                object_id=network_mode_id,
                time=datetime.now(tz=UTC),
                value=network_mode,
            )
        }

    # Return only the network mode so setup can detect the workaround without
    # requiring an inverter connection.
    with patch(
        "custom_components.rct_power.RctPowerApiClient.async_get_data",
        side_effect=get_data,
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
        assert isinstance(config_entry.runtime_data, RctData)
        assert {
            priority: coordinator.missed_response_tolerance
            for priority, coordinator in config_entry.runtime_data.update_coordinators.items()
        } == {
            EntityUpdatePriority.VERY_FREQUENT: 1,
            EntityUpdatePriority.FREQUENT: 2,
            EntityUpdatePriority.INFREQUENT: 3,
            EntityUpdatePriority.STATIC: 4,
        }
        assert (
            config_entry.runtime_data.update_coordinators[
                EntityUpdatePriority.FREQUENT
            ].slave_workaround_object_id
            == (
                REGISTRY.get_by_name("battery.soc_target").object_id
                if has_slave_workaround
                else None
            )
        )

        # Reload the entry and assert that the data from above is still there.
        assert await hass.config_entries.async_reload(config_entry.entry_id)
        await hass.async_block_till_done()
        assert isinstance(config_entry.runtime_data, RctData)


async def test_slave_workaround_activates_when_mode_is_later_detected(
    hass: HomeAssistant,
) -> None:
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: DEFAULT_ENTITY_PREFIX,
        },
        entry_id="test-late-slave-detection",
    )
    config_entry.add_to_hass(hass)
    network_mode_id = REGISTRY.get_by_name("wifi.sockb_protocol").object_id
    mode_reads = 0

    async def get_data(object_ids: list[int]) -> dict[int, ValidApiResponse]:
        nonlocal mode_reads
        if network_mode_id not in object_ids:
            return {}
        mode_reads += 1
        if mode_reads == 1:
            return {}
        return {
            network_mode_id: ValidApiResponse(
                object_id=network_mode_id,
                time=datetime.now(tz=UTC),
                value=2,
            )
        }

    with patch(
        "custom_components.rct_power.RctPowerApiClient.async_get_data",
        side_effect=get_data,
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

        frequent_coordinator = config_entry.runtime_data.update_coordinators[
            EntityUpdatePriority.FREQUENT
        ]
        assert frequent_coordinator.slave_workaround_object_id is None

        await config_entry.runtime_data.update_coordinators[
            EntityUpdatePriority.STATIC
        ].async_request_refresh()

        assert (
            frequent_coordinator.slave_workaround_object_id
            == REGISTRY.get_by_name("battery.soc_target").object_id
        )


@pytest.mark.usefixtures("bypass_get_data")
async def test_polling_interval_option_change_updates_coordinator_without_reload(
    hass: HomeAssistant,
) -> None:
    """Apply interval-only option changes to running coordinators."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: DEFAULT_ENTITY_PREFIX,
        },
        entry_id="test",
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)

    original_coordinators = config_entry.runtime_data.update_coordinators.copy()
    hass.config_entries.async_update_entry(
        config_entry,
        options={
            ConfScanInterval.VERY_FREQUENT: 5,
            ConfScanInterval.FREQUENT: 7,
            ConfScanInterval.INFREQUENT: 90,
            ConfScanInterval.STATIC: 600,
            ConfMissedResponseTolerance.VERY_FREQUENT: 0,
            ConfMissedResponseTolerance.FREQUENT: 0,
            ConfMissedResponseTolerance.INFREQUENT: 0,
            ConfMissedResponseTolerance.STATIC: 0,
        },
    )
    await hass.async_block_till_done()

    assert config_entry.runtime_data.update_coordinators == original_coordinators
    assert {
        priority: coordinator.update_interval
        for priority, coordinator in config_entry.runtime_data.update_coordinators.items()
    } == {
        EntityUpdatePriority.VERY_FREQUENT: timedelta(seconds=5),
        EntityUpdatePriority.FREQUENT: timedelta(seconds=7),
        EntityUpdatePriority.INFREQUENT: timedelta(seconds=90),
        EntityUpdatePriority.STATIC: timedelta(seconds=600),
    }


@pytest.mark.usefixtures("bypass_get_data")
async def test_other_option_change_still_reloads_entry(hass: HomeAssistant) -> None:
    """Continue reloading when options besides polling intervals change."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: DEFAULT_ENTITY_PREFIX,
        },
        entry_id="test",
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    original_coordinator = config_entry.runtime_data.update_coordinators[
        EntityUpdatePriority.VERY_FREQUENT
    ]

    hass.config_entries.async_update_entry(
        config_entry,
        options={CONF_RESTART_SERIAL_NUMBER: "new-serial"},
    )
    await hass.async_block_till_done()

    assert (
        config_entry.runtime_data.update_coordinators[
            EntityUpdatePriority.VERY_FREQUENT
        ]
        is not original_coordinator
    )


@pytest.mark.usefixtures("bypass_get_data")
async def test_set_polling_interval_action_persists_without_reload(
    hass: HomeAssistant,
) -> None:
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: DEFAULT_ENTITY_PREFIX,
        },
        options={
            ConfMissedResponseTolerance.FREQUENT: 2,
            CONF_RESTART_SERIAL_NUMBER: "configured-serial",
        },
        entry_id="test",
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    original_coordinators = config_entry.runtime_data.update_coordinators.copy()

    await hass.services.async_call(
        DOMAIN,
        SERVICE_SET_POLLING_INTERVAL,
        {
            CONF_CONFIG_ENTRY_ID: config_entry.entry_id,
            "polling_group": "very_frequent",
            "interval_seconds": 5,
        },
        blocking=True,
    )
    await hass.async_block_till_done()

    assert config_entry.options[ConfScanInterval.VERY_FREQUENT] == 5
    assert config_entry.options[CONF_RESTART_SERIAL_NUMBER] == "configured-serial"
    assert config_entry.options[ConfMissedResponseTolerance.FREQUENT] == 2
    assert config_entry.runtime_data.update_coordinators == original_coordinators
    assert original_coordinators[
        EntityUpdatePriority.VERY_FREQUENT
    ].update_interval == timedelta(seconds=5)


@pytest.mark.usefixtures("error_on_get_data")
@pytest.mark.parametrize(
    ("http_reachable", "expected_state"),
    [(False, "offline"), (True, "stale")],
)
async def test_setup_entry_reports_offline_if_first_api_refresh_fails(
    hass: HomeAssistant, http_reachable: bool, expected_state: str
) -> None:
    """Keep the entry loaded and classify an outage before any API response."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: DEFAULT_ENTITY_PREFIX,
        },
        entry_id="test",
    )
    config_entry.add_to_hass(hass)

    with patch(
        "custom_components.rct_power.sensor.RctPowerCommunicationStatusSensor._async_http_probe",
        return_value=http_reachable,
    ) as http_probe:
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    http_probe.assert_awaited_once()
    assert (
        hass.states.get("sensor.rct_power_storage_communication_status").state
        == expected_state
    )


@pytest.mark.usefixtures("bypass_get_data")
async def test_restart_service_stops_restarts_waits_and_resumes(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Restart communication using the configured serial and restore the entry."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "192.0.2.10",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: DEFAULT_ENTITY_PREFIX,
        },
        options={CONF_RESTART_SERIAL_NUMBER: "configured-serial"},
        entry_id="test",
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)

    events: list[tuple[str, object]] = []
    original_unload = hass.config_entries.async_unload

    async def unload(entry_id: str) -> bool:
        events.append(("unload", entry_id))
        return True

    async def send_restart_request(
        hass: HomeAssistant, entry: MockConfigEntry, serial_number: str
    ) -> None:
        events.append(("restart", serial_number))

    async def wait(seconds: int) -> None:
        events.append(("wait", seconds))

    async def setup(entry_id: str) -> bool:
        events.append(("setup", entry_id))
        return True

    monkeypatch.setattr(hass.config_entries, "async_unload", unload)
    monkeypatch.setattr(hass.config_entries, "async_setup", setup)
    monkeypatch.setattr(
        "custom_components.rct_power._async_send_restart_request",
        send_restart_request,
    )
    monkeypatch.setattr("custom_components.rct_power.asyncio.sleep", wait)

    await hass.services.async_call(
        DOMAIN,
        SERVICE_RESTART_COMMUNICATION,
        {CONF_CONFIG_ENTRY_ID: config_entry.entry_id},
        blocking=True,
    )

    assert events == [
        ("unload", config_entry.entry_id),
        ("restart", "configured-serial"),
        ("wait", RESTART_WAIT_SECONDS),
        ("setup", config_entry.entry_id),
    ]
    assert await original_unload(config_entry.entry_id)


@pytest.mark.usefixtures("bypass_get_data")
@pytest.mark.parametrize(("write_offset", "success"), [(0, True), (1, False)])
async def test_set_inverter_time_service_checks_exact_write_response(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    write_offset: int,
    success: bool,
) -> None:
    """Require the setter to echo the exact requested Unix timestamp."""
    monkeypatch.setattr(
        "custom_components.rct_power.dt_util.as_local",
        lambda value: value.astimezone(UTC),
    )
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: DEFAULT_ENTITY_PREFIX,
        },
        entry_id="test",
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)

    timestamp = datetime(2026, 12, 25, 13, 41, 20, tzinfo=UTC)
    expected_unix_timestamp = int(timestamp.timestamp())
    set_object_id = REGISTRY.get_by_name("flash_rtc.time_stamp_set").object_id
    client = config_entry.runtime_data.update_coordinators[
        EntityUpdatePriority.VERY_FREQUENT
    ].client
    client.async_write_value = AsyncMock(
        return_value=ValidApiResponse(
            object_id=set_object_id,
            time=datetime.now(tz=UTC),
            value=expected_unix_timestamp + write_offset,
        )
    )
    client.async_get_data.reset_mock()
    call = hass.services.async_call(
        DOMAIN,
        SERVICE_SET_INVERTER_TIME,
        {
            CONF_CONFIG_ENTRY_ID: config_entry.entry_id,
            "timestamp": timestamp,
        },
        blocking=True,
    )

    if success:
        await call
    else:
        with pytest.raises(
            HomeAssistantError, match="did not confirm the requested clock-setting"
        ):
            await call

    client.async_write_value.assert_awaited_once_with(
        set_object_id, expected_unix_timestamp
    )
    client.async_get_data.assert_not_awaited()


@pytest.mark.usefixtures("bypass_get_data")
async def test_set_inverter_time_encodes_home_assistant_local_time_as_utc(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Preserve local wall-clock fields when encoding the timezone-free RTC."""
    monkeypatch.setattr(
        "custom_components.rct_power.dt_util.as_local",
        lambda value: value.astimezone(ZoneInfo("Europe/Berlin")),
    )
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: DEFAULT_ENTITY_PREFIX,
        },
        entry_id="test",
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)

    timestamp = datetime.fromisoformat("2026-12-25T15:08:46+01:00")
    expected_timestamp = int(
        datetime(2026, 12, 25, 15, 8, 46, tzinfo=UTC).timestamp()
    )
    set_object_id = REGISTRY.get_by_name("flash_rtc.time_stamp_set").object_id
    client = config_entry.runtime_data.update_coordinators[
        EntityUpdatePriority.VERY_FREQUENT
    ].client
    client.async_write_value = AsyncMock(
        return_value=ValidApiResponse(
            object_id=set_object_id,
            time=datetime.now(tz=UTC),
            value=expected_timestamp,
        )
    )

    await hass.services.async_call(
        DOMAIN,
        SERVICE_SET_INVERTER_TIME,
        {
            CONF_CONFIG_ENTRY_ID: config_entry.entry_id,
            "timestamp": timestamp,
        },
        blocking=True,
    )

    client.async_write_value.assert_awaited_once_with(
        set_object_id, expected_timestamp
    )


@pytest.mark.parametrize(
    ("body", "confirmed"),
    [
        (b"<h2>Rebooting...</h2>", True),
        (b"<h2>Restart failed</h2>", False),
    ],
)
async def test_restart_request_checks_inverter_confirmation(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    body: bytes,
    confirmed: bool,
) -> None:
    """Use the configured inverter host and serial for the restart request."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_HOSTNAME: "192.0.2.10"},
        entry_id="test",
    )
    response = Mock()
    response.raise_for_status = Mock()
    response.read = AsyncMock(return_value=body)
    response_context = MagicMock()
    response_context.__aenter__ = AsyncMock(return_value=response)
    response_context.__aexit__ = AsyncMock(return_value=None)
    session = Mock()
    session.get = Mock(return_value=response_context)
    monkeypatch.setattr(
        "custom_components.rct_power.async_get_clientsession",
        Mock(return_value=session),
    )

    if confirmed:
        await _async_send_restart_request(hass, entry, "configured-serial")
    else:
        with pytest.raises(
            HomeAssistantError,
            match="did not confirm that it is rebooting",
        ):
            await _async_send_restart_request(hass, entry, "configured-serial")

    session.get.assert_called_once()
    response.read.assert_awaited_once()
    url = session.get.call_args.args[0]
    request_options = session.get.call_args.kwargs
    assert url == "http://192.0.2.10/EN/restart.html"
    assert request_options["headers"]["Authorization"] == aiohttp.encode_basic_auth(
        "admin", "configured-serial"
    )
    assert request_options["timeout"] == aiohttp.ClientTimeout(total=10)
