"""Test writing the SOC strategy and the external battery power."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, call, patch

import pytest
from homeassistant.components.number import (
    ATTR_VALUE,
    SERVICE_SET_VALUE,
)
from homeassistant.components.number import (
    DOMAIN as NUMBER_DOMAIN,
)
from homeassistant.components.select import (
    ATTR_OPTION,
    SERVICE_SELECT_OPTION,
)
from homeassistant.components.select import (
    DOMAIN as SELECT_DOMAIN,
)
from homeassistant.const import ATTR_ENTITY_ID, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.rct_power.const import (
    CONF_ALLOW_WRITES,
    CONF_ENTITY_PREFIX,
    CONF_HOSTNAME,
    DEFAULT_PORT,
    DOMAIN,
)
from custom_components.rct_power.lib.api import RctPowerData, ValidApiResponse
from custom_components.rct_power.lib.registry import REGISTRY

STRATEGY_ID = REGISTRY.get_by_name("power_mng.soc_strategy").object_id
TARGET_ID = REGISTRY.get_by_name("power_mng.soc_target_set").object_id
MIN_SOC_ID = REGISTRY.get_by_name("power_mng.soc_min").object_id
MAX_SOC_ID = REGISTRY.get_by_name("power_mng.soc_max").object_id
POWER_ID = REGISTRY.get_by_name("power_mng.battery_power_extern").object_id
MODBUS_MODE_ID = REGISTRY.get_by_name("modbus.mode").object_id
SELECT_ENTITY_ID = "select.master_battery_state_of_charge_strategy"
MODBUS_MODE_SELECT_ENTITY_ID = "select.master_rs485_modbus_mode"
MODBUS_MODE_SENSOR_ENTITY_ID = "sensor.master_rs485_modbus_mode"
SOC_STRATEGY_SENSOR_ENTITY_ID = "sensor.master_battery_state_of_charge_strategy"
NUMBER_ENTITY_ID = "number.master_battery_external_power"
MIN_SOC_ENTITY_ID = "number.master_battery_minimum_state_of_charge"
MAX_SOC_ENTITY_ID = "number.master_battery_maximum_state_of_charge"


def response(object_id: int, value: float) -> ValidApiResponse:
    return ValidApiResponse(
        object_id=object_id, time=datetime.now(tz=UTC), value=value, raw=None
    )


async def fake_get_data(
    object_ids: list[int], soc_strategy_value: int = 4
) -> RctPowerData:
    data: RctPowerData = {}
    for object_id in object_ids:
        name = REGISTRY.get_by_id(object_id).name
        if name == "inverter_sn":
            data[object_id] = response(object_id, "INV1")  # type: ignore
        elif name == "android_description":
            data[object_id] = response(object_id, "Master")  # type: ignore
        elif object_id == STRATEGY_ID:
            data[object_id] = response(object_id, soc_strategy_value)
        elif object_id == TARGET_ID:
            data[object_id] = response(object_id, 0.97)
        elif object_id == MIN_SOC_ID:
            data[object_id] = response(object_id, 0.05)
        elif object_id == MAX_SOC_ID:
            data[object_id] = response(object_id, 0.95)
        elif object_id == POWER_ID:
            data[object_id] = response(object_id, 0.0)
        elif object_id == MODBUS_MODE_ID:
            data[object_id] = response(object_id, 0)
    return data


async def setup(
    hass: HomeAssistant, options: dict, soc_strategy_value: int = 4
) -> None:
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOSTNAME: "localhost",
            CONF_PORT: DEFAULT_PORT,
            CONF_ENTITY_PREFIX: "Master",
        },
        options=options,
        entry_id="test",
    )
    config_entry.add_to_hass(hass)

    async def get_data(object_ids: list[int]) -> RctPowerData:
        return await fake_get_data(object_ids, soc_strategy_value)

    with patch(
        "custom_components.rct_power.RctPowerApiClient.async_get_data",
        side_effect=get_data,
    ):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()


async def select_option(
    hass: HomeAssistant, option: str, entity_id: str = SELECT_ENTITY_ID
) -> None:
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: entity_id, ATTR_OPTION: option},
        blocking=True,
    )


async def test_selects_are_disabled_without_allow_writes(hass: HomeAssistant) -> None:
    await setup(hass, {})
    assert hass.states.get(SELECT_ENTITY_ID) is None
    assert hass.states.get(MODBUS_MODE_SELECT_ENTITY_ID) is None


async def test_selects_use_allow_writes(hass: HomeAssistant) -> None:
    """Battery and inverter settings share the inverter write permission."""
    await setup(hass, {CONF_ALLOW_WRITES: True})
    assert hass.states.get(SELECT_ENTITY_ID) is not None
    assert hass.states.get(MODBUS_MODE_SELECT_ENTITY_ID) is not None
    assert hass.states.get(NUMBER_ENTITY_ID) is not None
    assert hass.states.get("number.master_external_power_reduction") is not None


async def test_read_modbus_mode_without_writes(hass: HomeAssistant) -> None:
    await setup(hass, {})

    state = hass.states.get(MODBUS_MODE_SENSOR_ENTITY_ID)
    assert state is not None
    assert state.state == "Modbus slave"
    assert state.attributes["options"] == ["Modbus slave", "Modbus master"]
    assert hass.states.get(MODBUS_MODE_SELECT_ENTITY_ID) is None


async def test_read_soc_strategy_without_writes(hass: HomeAssistant) -> None:
    await setup(hass, {})

    state = hass.states.get(SOC_STRATEGY_SENSOR_ENTITY_ID)
    assert state is not None
    assert state.state == "Internal"
    assert state.attributes["options"] == list(
        (REGISTRY.get_by_name("power_mng.soc_strategy").enum_map or {}).values()
    )
    assert hass.states.get(SELECT_ENTITY_ID) is None


async def test_read_soc_strategy_not_offered_by_select(hass: HomeAssistant) -> None:
    await setup(hass, {CONF_ALLOW_WRITES: True}, soc_strategy_value=3)

    sensor_state = hass.states.get(SOC_STRATEGY_SENSOR_ENTITY_ID)
    assert sensor_state is not None
    assert sensor_state.state == "Middle battery voltage"

    select_state = hass.states.get(SELECT_ENTITY_ID)
    assert select_state is not None
    assert "Middle battery voltage" not in select_state.attributes["options"]


async def test_write_modbus_mode(hass: HomeAssistant) -> None:
    await setup(hass, {CONF_ALLOW_WRITES: True})

    state = hass.states.get(MODBUS_MODE_SELECT_ENTITY_ID)
    assert state is not None
    assert state.state == "Modbus slave"
    assert "Modbus master" in state.attributes["options"]

    with patch(
        "custom_components.rct_power.RctPowerApiClient.async_write_value",
        new=AsyncMock(side_effect=response),
    ) as write:
        await select_option(hass, "Modbus master", MODBUS_MODE_SELECT_ENTITY_ID)
        write.assert_awaited_once_with(MODBUS_MODE_ID, 1)

    assert hass.states.get(MODBUS_MODE_SELECT_ENTITY_ID).state == "Modbus master"  # type: ignore


async def test_write_soc_strategy(hass: HomeAssistant) -> None:
    await setup(hass, {CONF_ALLOW_WRITES: True})

    assert hass.states.get("number.master_external_power_reduction") is not None

    state = hass.states.get(SELECT_ENTITY_ID)
    assert state is not None
    assert state.state == "Internal"
    assert "External" in state.attributes["options"]

    with patch(
        "custom_components.rct_power.RctPowerApiClient.async_write_value",
        new=AsyncMock(side_effect=response),
    ) as write:
        # an unchanged option is not written
        await select_option(hass, "Internal")
        write.assert_not_called()

        await select_option(hass, "External")
        write.assert_awaited_once_with(STRATEGY_ID, 2)

    assert hass.states.get(SELECT_ENTITY_ID).state == "External"  # type: ignore

    with pytest.raises(ServiceValidationError):
        await select_option(hass, "Middle battery voltage")


async def test_soc_strategy_not_accepted(hass: HomeAssistant) -> None:
    await setup(hass, {CONF_ALLOW_WRITES: True})

    with (
        patch(
            "custom_components.rct_power.RctPowerApiClient.async_write_value",
            new=AsyncMock(return_value=response(STRATEGY_ID, 4)),
        ),
        pytest.raises(HomeAssistantError),
    ):
        await select_option(hass, "Constant")

    assert hass.states.get(SELECT_ENTITY_ID).state == "Internal"  # type: ignore


async def test_write_battery_external_power(hass: HomeAssistant) -> None:
    """Negative values charge the battery, positive values discharge it."""
    await setup(hass, {CONF_ALLOW_WRITES: True})

    state = hass.states.get(NUMBER_ENTITY_ID)
    assert state is not None
    assert state.state == "0.0"
    assert state.attributes["unit_of_measurement"] == "W"
    assert state.attributes["step"] == 1

    with patch(
        "custom_components.rct_power.RctPowerApiClient.async_write_value",
        new=AsyncMock(side_effect=response),
    ) as write:
        await hass.services.async_call(
            NUMBER_DOMAIN,
            SERVICE_SET_VALUE,
            {ATTR_ENTITY_ID: NUMBER_ENTITY_ID, ATTR_VALUE: -3000},
            blocking=True,
        )
        write.assert_awaited_once_with(POWER_ID, -3000)

    assert hass.states.get(NUMBER_ENTITY_ID).state == "-3000.0"  # type: ignore
    # the read-only sensor follows the written value
    assert (
        hass.states.get("sensor.master_battery_external_power").state
        == "-3000.0"
    )  # type: ignore


async def test_write_constant_soc_target(hass: HomeAssistant) -> None:
    """The inverter takes a fraction, Home Assistant shows percent."""
    await setup(hass, {CONF_ALLOW_WRITES: True})

    entity_id = "number.master_battery_state_of_charge_constant_target"
    state = hass.states.get(entity_id)
    assert state is not None and state.state == "97.0"
    assert state.attributes["min"] == 5

    with patch(
        "custom_components.rct_power.RctPowerApiClient.async_write_value",
        new=AsyncMock(side_effect=response),
    ) as write:
        await hass.services.async_call(
            NUMBER_DOMAIN,
            SERVICE_SET_VALUE,
            {ATTR_ENTITY_ID: entity_id, ATTR_VALUE: 96.5},
            blocking=True,
        )
        write.assert_awaited_once_with(TARGET_ID, 0.965)

    assert hass.states.get(entity_id).state == "96.5"  # type: ignore


async def test_write_min_and_max_soc(hass: HomeAssistant) -> None:
    await setup(hass, {CONF_ALLOW_WRITES: True})

    min_state = hass.states.get(MIN_SOC_ENTITY_ID)
    max_state = hass.states.get(MAX_SOC_ENTITY_ID)
    assert min_state is not None and min_state.state == "5.0"
    assert max_state is not None and max_state.state == "95.0"
    assert min_state.attributes["unit_of_measurement"] == "%"
    assert max_state.attributes["unit_of_measurement"] == "%"
    assert min_state.attributes["min"] == 5
    assert max_state.attributes["min"] == 5

    with patch(
        "custom_components.rct_power.RctPowerApiClient.async_write_value",
        new=AsyncMock(side_effect=response),
    ) as write:
        await hass.services.async_call(
            NUMBER_DOMAIN,
            SERVICE_SET_VALUE,
            {ATTR_ENTITY_ID: MIN_SOC_ENTITY_ID, ATTR_VALUE: 5.5},
            blocking=True,
        )
        await hass.services.async_call(
            NUMBER_DOMAIN,
            SERVICE_SET_VALUE,
            {ATTR_ENTITY_ID: MAX_SOC_ENTITY_ID, ATTR_VALUE: 95.5},
            blocking=True,
        )

        write.assert_has_awaits([call(MIN_SOC_ID, 0.055), call(MAX_SOC_ID, 0.955)])

    assert hass.states.get(MIN_SOC_ENTITY_ID).state == "5.5"  # type: ignore
    assert hass.states.get(MAX_SOC_ENTITY_ID).state == "95.5"  # type: ignore
