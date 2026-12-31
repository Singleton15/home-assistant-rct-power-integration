"""Test the battery tower and module sensors."""

from __future__ import annotations

import struct
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import CONF_PORT, EntityCategory, UnitOfTime
from homeassistant.core import Event, HomeAssistant, State
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry
from rctclient.utils import decode_value

from custom_components.rct_power import async_remove_config_entry_device
from custom_components.rct_power.const import (
    CONF_ENTITY_PREFIX,
    CONF_GOD_MODE,
    CONF_HOSTNAME,
    DEFAULT_PORT,
    DOMAIN,
    EVENT_UPDATE_COMPLETE,
    ConfScanInterval,
    EntityUpdatePriority,
)
from custom_components.rct_power.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.rct_power.lib.api import (
    ApiResponseValue,
    RctPowerData,
    ValidApiResponse,
    get_response_data_type,
)
from custom_components.rct_power.lib.battery_module_helpers_test import (
    encode_module_resistance,
    encode_module_status,
)
from custom_components.rct_power.lib.entities import all_entity_descriptions
from custom_components.rct_power.lib.entity import resolve_object_infos
from custom_components.rct_power.lib.registry import REGISTRY
from custom_components.rct_power.lib.state_helpers import is_battery_calibrating
from custom_components.rct_power.switch import switch_entity_descriptions

RAW_VALUES: dict[str, ApiResponseValue | bytes] = {
    "inverter_sn": "INV1",
    "android_description": "Master",
    "wifi.sockb_protocol": 2,
    "wifi.sockb_ip": "192.168.1.10",
    "prim_sm.state": 13,
    "prim_sm.island_flag": 2,
    "power_mng.use_grid_power_enable": True,
    "battery.bms_sn": "BMS1",
    # an inverter without an external generator reports inf here
    "energy.e_ext_total": float("inf"),
    "energy.e_ext_day": -5995.6,
    "battery_placeholder[0].bms_sn": "BMS2",
    "battery_placeholder[0].max_cell_voltage": 3.312,
    "battery_placeholder[0].soc": 0.42,
    "battery_placeholder[0].voltage": 463.9,
    "phase_power_offset[0]": struct.pack(">f", 0.5),
    "phase_power_offset[1]": struct.pack(">f", -1.5),
    "phase_power_offset[2]": struct.pack(">f", 2.5),
    "power_mng.soc_charge_power": struct.pack(">f", 1500.5),
    "power_mng.soc_charge": struct.pack(">f", 0.05),
    "power_mng.calib_charge_power": struct.pack(">f", 3000.0),
    "p_rec_lim[1]": struct.pack(">f", 3000.0),
    "p_rec_lim[0]": struct.pack(">f", 5000.0),
    "p_rec_req[0]": struct.pack(">f", 1200.0),
    "p_rec_available[0]": struct.pack(">f", 4000.0),
    "dc_conv.dc_conv_struct[0].p_dc_lp": 1234.5,
    "dc_conv.dc_conv_struct[1].p_dc_lp": 2345.5,
    "g_sync.p_ac_sum_lp": 4567.8,
    "g_sync.p_ac_lp[0]": 1111.1,
    "g_sync.p_ac_lp[1]": 2222.2,
    "g_sync.p_ac_lp[2]": 3333.3,
    "g_sync.p_ac_sc_sum": 6789.0,
    "acc_conv.i_charge_max": struct.pack(">f", 25.0),
    "acc_conv.i_discharge_max": struct.pack(">f", 25.0),
    "csc[0].gain": struct.pack(">f", 0.999758),
    "csc[1].gain": struct.pack(">f", 1.000246),
    "csc[2].gain": struct.pack(">f", 0.998765),
    # tower 2 is disconnected from the DC bus, tower 1 is balancing
    "adc.u_acc": 479.4,
    "battery.voltage": 479.3,
    "battery.bat_status": 2**11,
    "battery.cells[0]": encode_module_status([(21, 3301, 0), (24, 3312, 0)]),
    "battery_placeholder[0].cells[5]": encode_module_status([(30, 3280, 0)]),
    **{
        f"battery_placeholder[0].cells_resist[{index}]": encode_module_resistance(
            [0.75, 0.75]
        )
        for index in range(5)
    },
    "battery_placeholder[0].cells_resist[5]": encode_module_resistance([0.5, 1.0]),
}


def get_value(name: str) -> ApiResponseValue:
    object_id = REGISTRY.get_by_name(name).object_id
    value = RAW_VALUES[name]
    if isinstance(value, bytes):
        return decode_value(get_response_data_type(object_id), value)  # type: ignore
    return value


async def fake_get_data(object_ids: list[int]) -> RctPowerData:
    names = {REGISTRY.get_by_name(name).object_id: name for name in RAW_VALUES}
    return {
        object_id: ValidApiResponse(
            object_id=object_id,
            time=datetime.now(tz=UTC),
            value=get_value(names[object_id]),
            raw=raw if isinstance(raw := RAW_VALUES[names[object_id]], bytes) else None,
        )
        for object_id in object_ids
        if object_id in names
    }


def get_state(hass: HomeAssistant, entity_id_suffix: str) -> State:
    """Find a state by the end of its entity id, which is prefixed by the device name."""
    [state] = [
        state
        for state in hass.states.async_all("sensor")
        if state.entity_id.endswith(f"_{entity_id_suffix}")
    ]
    return state


def test_requested_inverter_entities_are_diagnostic() -> None:
    diagnostic_names = {
        "Allow External Power",
        "Battery Balancing",
        "Battery Calibration",
        "Battery Converter Maximum Charging Current",
        "Battery Converter Maximum Discharging Current",
        "Battery External Power",
        "Battery State of Charge High Target",
        "Battery State of Charge Low Target",
        "Battery Status",
        "Core Temperature",
        "Date of Last Update",
        "External Power Reduction",
        "Faults",
        "Generator A Connected",
        "Generator A MPP Fixed Voltage",
        "Generator A MPP Rescan Correction",
        "Generator A MPP Search Step",
        "Generator B Connected",
        "Generator B MPP Fixed Voltage",
        "Generator B MPP Rescan Correction",
        "Generator B MPP Search Step",
        "Generator Maximum Power",
        "Grid Maximum Feed Power",
        "Heat Sink Temperature",
        "Heat Sink (battery actuator) Temperature",
        "Insulation Resistance",
        "Insulation Resistance Negative Input",
        "Insulation Resistance Positive Input",
        "Inverter DC Start Voltage",
        "Inverter Device Name",
        "Inverter Status",
        "Inverter Serial Number",
        "Inverter Software Version",
        "Max. Battery to Grid Power",
        "Minimum Insulation Resistance",
        "Master IP Address",
        "Network Mode",
        "Next Battery Calibration Date",
    }
    selected_descriptions = [
        description
        for description in all_entity_descriptions
        if description.name in diagnostic_names
    ]

    assert (
        {description.name for description in selected_descriptions} == diagnostic_names
    )
    assert all(
        description.entity_category == EntityCategory.DIAGNOSTIC
        for description in selected_descriptions
    )
    allow_external_power_switch = next(
        description
        for description in switch_entity_descriptions
        if description.name == "Allow External Power"
    )
    assert allow_external_power_switch.entity_category == EntityCategory.CONFIG


def test_external_energy_sensors_use_signed_total_state_class() -> None:
    external_energy_descriptions = [
        description
        for description in all_entity_descriptions
        if description.name.startswith("External Energy Production ")
    ]

    assert len(external_energy_descriptions) == 4
    assert all(
        description.state_class == SensorStateClass.TOTAL
        for description in external_energy_descriptions
    )


def test_consumer_energy_sensors_use_signed_total_state_class() -> None:
    consumer_energy_descriptions = [
        description
        for description in all_entity_descriptions
        if description.name.startswith("Consumer Energy Consumption ")
    ]

    assert len(consumer_energy_descriptions) == 4
    assert all(
        description.state_class == SensorStateClass.TOTAL
        for description in consumer_energy_descriptions
    )


async def test_consumer_energy_total_preserves_negative_reading(
    hass: HomeAssistant,
) -> None:
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: "Master",
        },
        entry_id="test",
    )
    config_entry.add_to_hass(hass)
    object_id = REGISTRY.get_by_name("energy.e_load_total").object_id

    async def get_data(object_ids: list[int]) -> RctPowerData:
        if object_id not in object_ids:
            return {}
        return {
            object_id: ValidApiResponse(
                object_id=object_id,
                time=datetime.now(tz=UTC),
                value=-23043908.0,
            )
        }

    with patch(
        "custom_components.rct_power.RctPowerApiClient.async_get_data",
        side_effect=get_data,
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    state = get_state(hass, "consumer_energy_consumption_total")
    assert state.state == "-23043908.0"
    assert state.attributes["state_class"] == SensorStateClass.TOTAL


def test_inverter_energy_sensors_use_signed_total_state_class() -> None:
    inverter_energy_descriptions = [
        description
        for description in all_entity_descriptions
        if description.name.startswith("Inverter Energy Production ")
    ]

    assert len(inverter_energy_descriptions) == 4
    assert all(
        description.state_class == SensorStateClass.TOTAL
        for description in inverter_energy_descriptions
    )


async def test_inverter_energy_day_preserves_negative_reading(
    hass: HomeAssistant,
) -> None:
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: "Master",
        },
        entry_id="test",
    )
    config_entry.add_to_hass(hass)
    object_id = REGISTRY.get_by_name("energy.e_ac_day").object_id
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        f"{config_entry.entry_id}-{object_id}",
        config_entry=config_entry,
        suggested_object_id="master_inverter_energy_production_day",
    )

    async def get_data(object_ids: list[int]) -> RctPowerData:
        if object_id not in object_ids:
            return {}
        return {
            object_id: ValidApiResponse(
                object_id=object_id,
                time=datetime.now(tz=UTC),
                value=-1766.0,
            )
        }

    with patch(
        "custom_components.rct_power.RctPowerApiClient.async_get_data",
        side_effect=get_data,
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    state = get_state(hass, "inverter_energy_production_day")
    assert state.state == "-1766.0"
    assert state.attributes["state_class"] == SensorStateClass.TOTAL


async def test_polling_interval_sensors_follow_live_option_updates(
    hass: HomeAssistant,
) -> None:
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: "Master",
        },
        options={
            ConfScanInterval.VERY_FREQUENT: 5,
            ConfScanInterval.FREQUENT: 7,
            ConfScanInterval.INFREQUENT: 90,
            ConfScanInterval.STATIC: 600,
        },
        entry_id="test",
    )
    config_entry.add_to_hass(hass)

    with patch(
        "custom_components.rct_power.RctPowerApiClient.async_get_data",
        side_effect=fake_get_data,
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    entity_registry = er.async_get(hass)
    for priority, value in (
        ("very_frequent", "5"),
        ("frequent", "7"),
        ("infrequent", "90"),
        ("static", "600"),
    ):
        entity_id = entity_registry.async_get_entity_id(
            "sensor",
            DOMAIN,
            f"{config_entry.entry_id}-{priority}_polling_interval",
        )
        assert entity_id is not None
        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == value
        assert state.attributes["unit_of_measurement"] == UnitOfTime.SECONDS
        assert state.attributes["device_class"] == SensorDeviceClass.DURATION
        entity_entry = entity_registry.async_get(state.entity_id)
        assert entity_entry is not None
        assert entity_entry.entity_category == EntityCategory.DIAGNOSTIC
        assert entity_entry.options["sensor"]["suggested_display_precision"] == 0

    coordinator = config_entry.runtime_data.update_coordinators[
        EntityUpdatePriority.VERY_FREQUENT
    ]
    hass.config_entries.async_update_entry(
        config_entry,
        options={
            **config_entry.options,
            ConfScanInterval.VERY_FREQUENT: 10,
        },
    )
    await hass.async_block_till_done()

    assert (
        config_entry.runtime_data.update_coordinators[
            EntityUpdatePriority.VERY_FREQUENT
        ]
        is coordinator
    )
    entity_id = entity_registry.async_get_entity_id(
        "sensor",
        DOMAIN,
        f"{config_entry.entry_id}-very_frequent_polling_interval",
    )
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state is not None and state.state == "10"


@pytest.mark.parametrize("status", [2**3, 2**10])
def test_calibration_status_phases(status: int) -> None:
    assert is_battery_calibrating(None, [status]) is True


async def test_power_sensors_use_low_pass_values(hass: HomeAssistant) -> None:
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: "Master",
        },
        entry_id="test",
    )
    config_entry.add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        (
            f"{config_entry.entry_id}-"
            f"{REGISTRY.get_by_name('g_sync.p_ac_sc_sum').object_id}"
        ),
        config_entry=config_entry,
        suggested_object_id="master_grid_power_external_sensors",
    )

    with patch(
        "custom_components.rct_power.RctPowerApiClient.async_get_data",
        side_effect=fake_get_data,
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    for suffix, value, unique_id in (
        ("generator_a_power", "1234.5", "3039918968"),
        ("generator_b_power", "2345.5", "2862260819"),
        ("all_generators_power", "3580.0", "3039918968-2862260819"),
        ("inverter_ac_power", "4567.8", "1313451717"),
        ("inverter_power_p1", "1111.1", "1126529056"),
        ("inverter_power_p2", "2222.2", "343838246"),
        ("inverter_power_p3", "3333.3", "3224658678"),
        (
            "grid_power_external_sensors",
            "6789.0",
            str(REGISTRY.get_by_name("g_sync.p_ac_sc_sum").object_id),
        ),
    ):
        state = get_state(hass, suffix)
        assert state.state == value
        assert state.attributes["unit_of_measurement"] == "W"
        entity_entry = er.async_get(hass).async_get(state.entity_id)
        assert entity_entry is not None
        assert entity_entry.unique_id == f"{config_entry.entry_id}-{unique_id}"


async def test_battery_module_sensors(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: "Master",
        },
        options={CONF_GOD_MODE: True},
        entry_id="test",
    )
    config_entry.add_to_hass(hass)
    explicitly_enabled_entity_names = {
        "External Energy Production Day",
        "Battery Module 1 Max Cell Voltage",
        "Battery Module 1 Cell Voltage Spread",
        "Battery Module 2 Max Cell Voltage",
        "Battery Tower 2 Module 6 Max Cell Temperature",
        "Battery Tower 2 Module 6 Max Cell Resistance",
        "Battery Weakest Cell Deviation",
    }
    entity_registry = er.async_get(hass)
    for description in all_entity_descriptions:
        if description.name not in explicitly_enabled_entity_names:
            continue

        unique_id = (
            f"{config_entry.entry_id}-{description.unique_id}"
            if description.unique_id is not None
            else "-".join(
                [
                    config_entry.entry_id,
                    *(
                        str(object_info.object_id)
                        for object_info in resolve_object_infos(description)
                    ),
                ]
            )
        )
        entity_name = description.name.lower().replace(" ", "_")
        if description.name == "External Energy Production Day":
            suggested_object_id = f"master_{entity_name}"
        elif description.name.startswith("Battery Tower 2 "):
            suggested_object_id = f"battery_tower_2_at_master_master_{entity_name}"
        else:
            suggested_object_id = f"battery_at_master_master_{entity_name}"
        entity_registry.async_get_or_create(
            "sensor",
            DOMAIN,
            unique_id,
            config_entry=config_entry,
            suggested_object_id=suggested_object_id,
        )

    with patch(
        "custom_components.rct_power.RctPowerApiClient.async_get_data",
        side_effect=fake_get_data,
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    module_voltage_entry = entity_registry.async_get(
        "sensor.battery_at_master_master_battery_module_1_max_cell_voltage"
    )
    assert module_voltage_entry is not None
    assert module_voltage_entry.disabled_by is None

    state = get_state(hass, "master_battery_module_1_max_cell_voltage")
    assert state.state == "3.312"
    assert state.attributes["cell_voltages"] == [3.301, 3.312]
    assert state.attributes["cell_temperatures"] == [21, 24]

    state = get_state(hass, "battery_calibration_charge_power")
    assert state.state == "3000.0"
    assert state.attributes["unit_of_measurement"] == "W"

    state = get_state(hass, "master_battery_module_1_cell_voltage_spread")
    assert state.state == "11"

    state = get_state(hass, "master_battery_tower_2_module_6_max_cell_temperature")
    assert state.state == "30"

    state = get_state(hass, "master_battery_tower_2_module_6_max_cell_resistance")
    assert state.state == "1.0"
    assert state.attributes["cell_resistances"] == [0.5, 1.0]

    state = get_state(hass, "master_battery_tower_2_max_cell_voltage")
    assert state.state == "3.312"

    state = get_state(hass, "master_battery_tower_2_max_cell_resistance_deviation")
    assert state.state == "33.3"
    assert state.attributes["max_resistance_cell"] == "M6/C2"

    # modules 2-6 of the first tower have no data, so the tower has no value
    state = get_state(hass, "master_battery_weakest_cell_deviation")
    assert state.state == "unavailable"

    state = get_state(hass, "master_battery_tower_2_state_of_charge")
    assert state.state == "42.0"
    assert state.attributes["unit_of_measurement"] == "%"

    state = get_state(hass, "master_battery_tower_2_voltage")
    assert state.state == "463.9"
    assert state.attributes["unit_of_measurement"] == "V"

    # modules without data are unavailable
    state = get_state(hass, "master_battery_module_2_max_cell_voltage")
    assert state.state == "unavailable"

    # the second tower is a device of its own
    entity_entry = er.async_get(hass).async_get(
        get_state(
            hass, "master_battery_tower_2_module_6_max_cell_temperature"
        ).entity_id
    )
    assert entity_entry is not None and entity_entry.device_id is not None
    device = dr.async_get(hass).async_get(entity_entry.device_id)
    assert device is not None
    assert (DOMAIN, "BMS2") in device.identifiers

    # battery towers hang off the inverter, linked without the deprecated via_device
    inverter = dr.async_get(hass).async_get_device_by_identifier(
        identifier=(DOMAIN, "INV1"),
        config_entry_id=config_entry.entry_id,
    )
    assert inverter is not None
    assert device.via_device_id == inverter.id
    assert "via_device" not in caplog.text

    entity_registry = er.async_get(hass)
    for entity_id in (
        "sensor.master_battery_minimum_state_of_charge_island",
        "sensor.master_battery_state_of_charge_target",
        "sensor.master_battery_state_of_charge_low_target",
        "sensor.master_battery_state_of_charge_high_target",
        "sensor.master_next_battery_calibration_date",
        "sensor.master_battery_calibration_interval",
        "sensor.master_battery_status",
        "binary_sensor.master_battery_balancing",
        "binary_sensor.master_battery_calibration",
    ):
        entity_entry = entity_registry.async_get(entity_id)
        assert entity_entry is not None
        assert entity_entry.device_id == inverter.id

    def get_binary_state(entity_id_suffix: str) -> State:
        [state] = [
            state
            for state in hass.states.async_all("binary_sensor")
            if state.entity_id.endswith(f"_{entity_id_suffix}")
        ]
        return state

    state = get_binary_state("master_battery_tower_2_connection")
    assert state.state == "off"
    assert state.attributes["voltage_difference"] == -15.5
    assert "unit_of_measurement" not in state.attributes
    assert get_binary_state("master_battery_connection").state == "on"
    assert get_binary_state("battery_balancing").state == "on"
    assert get_binary_state("battery_calibration").state == "off"
    assert get_binary_state("allow_external_power").state == "on"
    assert get_state(hass, "island_flag").state == "2"
    island_flag_object_id = REGISTRY.get_by_name("prim_sm.island_flag").object_id
    assert (
        island_flag_object_id
        in config_entry.runtime_data.update_coordinators[
            EntityUpdatePriority.FREQUENT
        ].object_ids
    )

    for phase, object_id, expected_value in (
        (1, 0x8114F393, 0.5),
        (2, 0x9521F6C7, -1.5),
        (3, 0xEED7904F, 2.5),
    ):
        assert (
            REGISTRY.get_by_name(f"phase_power_offset[{phase - 1}]").object_id
            == object_id
        )
        state = get_state(hass, f"power_sensor_phase_{phase}_offset_correction")
        assert float(state.state) == pytest.approx(expected_value)

    charge_power_id = REGISTRY.get_by_name("power_mng.soc_charge_power").object_id
    assert charge_power_id == 0x1D2994EA
    state = hass.states.get("sensor.master_maintenance_charge_power")
    assert state is not None
    assert float(state.state) == pytest.approx(1500.5)
    assert state.attributes["unit_of_measurement"] == "W"
    assert (
        charge_power_id
        in config_entry.runtime_data.update_coordinators[
            EntityUpdatePriority.INFREQUENT
        ].object_ids
    )

    min_soc_charge_id = REGISTRY.get_by_name("power_mng.soc_charge").object_id
    assert min_soc_charge_id == 0xBD3A23C3
    state = hass.states.get("sensor.master_min_soc_for_maintenance_charge_power")
    assert state is not None
    assert float(state.state) == pytest.approx(5.0)
    assert state.attributes["unit_of_measurement"] == "%"
    assert (
        min_soc_charge_id
        in config_entry.runtime_data.update_coordinators[
            EntityUpdatePriority.INFREQUENT
        ].object_ids
    )

    max_battery_to_grid_power_id = REGISTRY.get_by_name("p_rec_lim[1]").object_id
    assert max_battery_to_grid_power_id == 0x54829753
    state = get_state(hass, "max_battery_to_grid_power")
    assert float(state.state) == pytest.approx(3000.0)
    assert state.attributes["unit_of_measurement"] == "W"
    assert (
        max_battery_to_grid_power_id
        in config_entry.runtime_data.update_coordinators[
            EntityUpdatePriority.INFREQUENT
        ].object_ids
    )

    for object_name, object_id, entity_suffix in (
        (
            "acc_conv.i_charge_max",
            0xB0FA4D23,
            "battery_converter_maximum_charging_current",
        ),
        (
            "acc_conv.i_discharge_max",
            0xC642B9D6,
            "battery_converter_maximum_discharging_current",
        ),
    ):
        assert REGISTRY.get_by_name(object_name).object_id == object_id
        state = get_state(hass, entity_suffix)
        assert float(state.state) == pytest.approx(25.0)
        assert state.attributes["unit_of_measurement"] == "A"
        assert (
            object_id
            in config_entry.runtime_data.update_coordinators[
                EntityUpdatePriority.INFREQUENT
            ].object_ids
        )

    for phase, object_id, expected_value in (
        (1, 0x6A9A9FED, 0.999758),
        (2, 0x93FAD04A, 1.000246),
        (3, 0x86ABDAC9, 0.998765),
    ):
        assert REGISTRY.get_by_name(f"csc[{phase - 1}].gain").object_id == object_id
        state = get_state(hass, f"power_sensor_phase_{phase}_gain_correction")
        assert float(state.state) == pytest.approx(expected_value, abs=1e-6)
        assert state.state != "1.0"

    state = get_state(hass, "external_energy_production_total")
    assert state.state == "unknown"
    assert "non-finite" not in caplog.text
    state = get_state(hass, "external_energy_production_day")
    assert state.state == "-5995.6"
    assert state.attributes["state_class"] == SensorStateClass.TOTAL

    # diagnostics expose decoded values and raw payloads
    diagnostics = await async_get_config_entry_diagnostics(hass, config_entry)
    assert diagnostics["entry"]["data"][CONF_HOSTNAME] == "**REDACTED**"
    tower_2_cells = diagnostics["objects"]["battery_placeholder[0].cells[5]"]
    assert tower_2_cells["valid"] is True
    assert tower_2_cells["raw"] == RAW_VALUES["battery_placeholder[0].cells[5]"].hex()  # type: ignore
    assert tower_2_cells["value"]["cells"]["0"]["voltage_mv"] == 3280
    assert diagnostics["objects"]["battery.cells[1]"]["valid"] is False

    # devices with live entities can't be removed, orphaned ones can
    assert not await async_remove_config_entry_device(hass, config_entry, device)
    orphan = dr.async_get(hass).async_get_or_create(
        config_entry_id=config_entry.entry_id, identifiers={(DOMAIN, "None")}
    )
    assert await async_remove_config_entry_device(hass, config_entry, orphan)


async def test_power_sensor_correction_sensors_require_god_mode(
    hass: HomeAssistant,
) -> None:
    """Do not create or poll power sensor correction sensors unless enabled."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: "Master",
        },
        entry_id="test",
    )
    config_entry.add_to_hass(hass)
    requested_object_ids: set[int] = set()

    async def no_data(object_ids: list[int]) -> RctPowerData:
        requested_object_ids.update(object_ids)
        return {}

    with patch(
        "custom_components.rct_power.RctPowerApiClient.async_get_data",
        side_effect=no_data,
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    correction_names = [
        *(f"phase_power_offset[{phase}]" for phase in range(3)),
        *(f"csc[{phase}].gain" for phase in range(3)),
        "power_mng.soc_charge_power",
        "acc_conv.i_charge_max",
        "acc_conv.i_discharge_max",
        "p_rec_lim[0]",
        "p_rec_req[0]",
        "p_rec_available[0]",
    ]
    correction_object_ids = {
        REGISTRY.get_by_name(name).object_id for name in correction_names
    }
    assert requested_object_ids.isdisjoint(correction_object_ids)
    assert not any(
        entity_entry.entity_id.endswith(
            f"power_sensor_phase_{phase}_{correction_type}_correction"
        )
        for entity_entry in er.async_entries_for_config_entry(
            er.async_get(hass), config_entry.entry_id
        )
        for phase in range(1, 4)
        for correction_type in ("offset", "gain")
    )
    assert hass.states.get("sensor.master_maintenance_charge_power") is None
    assert (
        hass.states.get("sensor.master_battery_converter_maximum_charging_current")
        is None
    )
    assert (
        hass.states.get("sensor.master_battery_converter_maximum_discharging_current")
        is None
    )
    assert hass.states.get("sensor.master_max_compensation_power") is None
    assert hass.states.get("sensor.master_required_compensation_power") is None
    assert hass.states.get("sensor.master_available_compensation_power") is None
    max_battery_to_grid_power_id = REGISTRY.get_by_name("p_rec_lim[1]").object_id
    assert max_battery_to_grid_power_id in requested_object_ids
    assert hass.states.get("sensor.master_max_battery_to_grid_power") is not None


async def test_max_compensation_power_sensor_is_static_in_factory_mode(
    hass: HomeAssistant,
) -> None:
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: "Master",
        },
        options={CONF_GOD_MODE: True},
        entry_id="test",
    )
    config_entry.add_to_hass(hass)
    entity_registry = er.async_get(hass)
    for object_name, suggested_object_id in (
        ("p_rec_req[0]", "master_required_compensation_power"),
        ("p_rec_available[0]", "master_available_compensation_power"),
    ):
        object_id = REGISTRY.get_by_name(object_name).object_id
        entity_registry.async_get_or_create(
            "sensor",
            DOMAIN,
            f"{config_entry.entry_id}-{object_id}",
            config_entry=config_entry,
            suggested_object_id=suggested_object_id,
        )

    with patch(
        "custom_components.rct_power.RctPowerApiClient.async_get_data",
        side_effect=fake_get_data,
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    max_compensation_power_id = REGISTRY.get_by_name("p_rec_lim[0]").object_id
    assert max_compensation_power_id == 0x85886E2E
    state = hass.states.get("sensor.master_max_compensation_power")
    assert state is not None
    assert float(state.state) == pytest.approx(5000.0)
    assert state.attributes["unit_of_measurement"] == "W"
    assert (
        max_compensation_power_id
        in config_entry.runtime_data.update_coordinators[EntityUpdatePriority.STATIC]
        .object_ids
    )

    for object_name, expected_id, entity_id, expected_value in (
        (
            "p_rec_req[0]",
            0x1ABA3EE8,
            "sensor.master_required_compensation_power",
            1200.0,
        ),
        (
            "p_rec_available[0]",
            0xB45FE275,
            "sensor.master_available_compensation_power",
            4000.0,
        ),
    ):
        object_id = REGISTRY.get_by_name(object_name).object_id
        assert object_id == expected_id
        state = hass.states.get(entity_id)
        assert state is not None
        assert float(state.state) == pytest.approx(expected_value)
        assert state.attributes["unit_of_measurement"] == "W"
        assert (
            object_id
            in config_entry.runtime_data.update_coordinators[
                EntityUpdatePriority.FREQUENT
            ].object_ids
        )


async def test_compensation_power_sensors_disabled_by_default(
    hass: HomeAssistant,
) -> None:
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: "Master",
        },
        options={CONF_GOD_MODE: True},
        entry_id="test",
    )
    config_entry.add_to_hass(hass)
    with patch(
        "custom_components.rct_power.RctPowerApiClient.async_get_data",
        side_effect=fake_get_data,
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    entity_registry = er.async_get(hass)
    for entity_id in (
        "sensor.master_required_compensation_power",
        "sensor.master_available_compensation_power",
    ):
        entity_entry = entity_registry.async_get(entity_id)
        assert entity_entry is not None
        assert entity_entry.disabled_by is not None
        assert hass.states.get(entity_id) is None


@pytest.mark.parametrize(
    ("network_mode", "expected_network_mode", "expected_master_ip"),
    [(2, "Slave", "192.168.1.10"), (1, "Master", None)],
)
async def test_inverter_status_sensor(
    hass: HomeAssistant,
    network_mode: int,
    expected_network_mode: str,
    expected_master_ip: str | None,
) -> None:
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: "Master",
        },
        entry_id="test",
    )
    config_entry.add_to_hass(hass)

    async def get_data(object_ids: list[int]) -> RctPowerData:
        responses = await fake_get_data(object_ids)
        network_mode_id = REGISTRY.get_by_name("wifi.sockb_protocol").object_id
        if network_mode_id in responses:
            response = responses[network_mode_id]
            assert isinstance(response, ValidApiResponse)
            responses[network_mode_id] = ValidApiResponse(
                object_id=network_mode_id,
                time=response.time,
                value=network_mode,
            )
        return responses

    with patch(
        "custom_components.rct_power.RctPowerApiClient.async_get_data",
        side_effect=get_data,
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    inverter_status_id = REGISTRY.get_by_name("prim_sm.state").object_id
    assert inverter_status_id == 0x5F33284E
    state = hass.states.get("sensor.master_inverter_status")
    assert state is not None
    assert state.state == "Feed in"
    assert state.attributes["options"] == [
        "Standby",
        "Initialization",
        "Efficiency (debug state)",
        "Insulation check",
        "Island check (decide if grid or island mode)",
        "Power check (check if enough energy is available to start)",
        "Symmetry (DC link alignment)",
        "Relais test",
        "Grid passive (inverter has power from the grid, not synchronized",
        "Prepare Bat Passive",
        "Battery Passive (inverter not connected to grid, powered by battery)",
        "H/W check (start-preparation)",
        "Feed in",
    ]
    assert (
        inverter_status_id
        in config_entry.runtime_data.update_coordinators[
            EntityUpdatePriority.FREQUENT
        ].object_ids
    )
    network_mode_id = REGISTRY.get_by_name("wifi.sockb_protocol").object_id
    assert network_mode_id == 0xBA16A10
    network_mode_state = hass.states.get("sensor.master_network_mode")
    assert network_mode_state is not None
    assert network_mode_state.state == expected_network_mode
    assert network_mode_state.attributes["options"] == [
        "Standalone",
        "Master",
        "Slave",
    ]
    assert (
        network_mode_id
        in config_entry.runtime_data.update_coordinators[EntityUpdatePriority.STATIC]
        .object_ids
    )

    master_ip_id = REGISTRY.get_by_name("wifi.sockb_ip").object_id
    assert master_ip_id == 0x7DDE352B
    master_ip_state = hass.states.get("sensor.master_master_ip_address")
    if expected_master_ip is None:
        assert master_ip_state is None
    else:
        assert master_ip_state is not None
        assert master_ip_state.state == expected_master_ip
        assert (
            master_ip_id
            in config_entry.runtime_data.update_coordinators[
                EntityUpdatePriority.STATIC
            ].object_ids
        )


async def test_device_without_serial_numbers(hass: HomeAssistant) -> None:
    """A failed serial number read must not create a device called "None"."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: "Master",
        },
        entry_id="test",
        unique_id="INV-FROM-FLOW",
    )
    config_entry.add_to_hass(hass)

    async def no_data(object_ids: list[int]) -> RctPowerData:
        return {}

    with patch(
        "custom_components.rct_power.RctPowerApiClient.async_get_data",
        side_effect=no_data,
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    identifiers = {
        identifier
        for device in dr.async_entries_for_config_entry(
            dr.async_get(hass), config_entry.entry_id
        )
        for identifier in device.identifiers
    }
    assert (DOMAIN, "None") not in identifiers
    assert (DOMAIN, "INV-FROM-FLOW") in identifiers
    assert (DOMAIN, "INV-FROM-FLOW-tower-1") in identifiers
    assert (DOMAIN, "INV-FROM-FLOW-tower-2") in identifiers


async def test_update_entity_refreshes_its_polling_coordinator(
    hass: HomeAssistant,
) -> None:
    """A manual update refreshes all values in the entity's polling group."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: "Master",
        },
        entry_id="test",
    )
    config_entry.add_to_hass(hass)
    assert await async_setup_component(hass, "homeassistant", {})
    target_object_id = REGISTRY.get_by_name("g_sync.p_ac_grid_sum_lp").object_id
    battery_power_object_id = REGISTRY.get_by_name("g_sync.p_acc_lp").object_id
    requested_object_ids: list[list[int]] = []
    update_events: list[tuple[str, str]] = []
    grid_power_at_event: list[str | None] = []
    should_update = False

    def record_update_event(event: Event) -> None:
        update_events.append(
            (event.data["config_entry_id"], event.data["update_priority"])
        )
        state = hass.states.get("sensor.master_grid_power")
        grid_power_at_event.append(state.state if state else None)

    hass.bus.async_listen(EVENT_UPDATE_COMPLETE, record_update_event)

    async def get_data(object_ids: list[int]) -> RctPowerData:
        data = await fake_get_data(object_ids)
        if should_update:
            requested_object_ids.append(object_ids)
            data[target_object_id] = ValidApiResponse(
                object_id=target_object_id,
                time=datetime.now(tz=UTC),
                value=3,
            )
        return data

    with patch(
        "custom_components.rct_power.RctPowerApiClient.async_get_data",
        side_effect=get_data,
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

        assert update_events == [
            ("test", "very_frequent"),
            ("test", "frequent"),
            ("test", "infrequent"),
            ("test", "static"),
        ]

        coordinator = config_entry.runtime_data.update_coordinators[
            EntityUpdatePriority.VERY_FREQUENT
        ]
        should_update = True
        await hass.services.async_call(
            "homeassistant",
            "update_entity",
            {"entity_id": "sensor.master_grid_power"},
            blocking=True,
        )

    assert len(requested_object_ids) == 1
    assert set(requested_object_ids[0]) == set(coordinator.object_ids)
    assert target_object_id in requested_object_ids[0]
    assert battery_power_object_id in requested_object_ids[0]
    assert hass.states.get("sensor.master_grid_power").state == "3"
    assert update_events[-1] == ("test", "very_frequent")
    assert len(update_events) == 5
    assert grid_power_at_event[-1] == "3"
