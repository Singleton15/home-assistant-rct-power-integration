"""Test polling coordinator response tolerance."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, call

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant.common import MockConfigEntry

from custom_components.rct_power.coordinator import RctPowerDataUpdateCoordinator
from custom_components.rct_power.lib.api import InvalidApiResponse, ValidApiResponse

OBJECT_ID = 1


def valid_response(value: int, object_id: int = OBJECT_ID) -> ValidApiResponse:
    return ValidApiResponse(
        object_id=object_id,
        time=datetime.now(tz=UTC),
        value=value,
    )


def invalid_response(object_id: int = OBJECT_ID) -> InvalidApiResponse:
    return InvalidApiResponse(
        object_id=object_id,
        time=datetime.now(tz=UTC),
        cause="OBJECT_READ_TIMEOUT",
    )


async def refresh(
    coordinator: RctPowerDataUpdateCoordinator,
) -> dict[int, ValidApiResponse | InvalidApiResponse]:
    data = await coordinator._async_update_data()
    coordinator.async_set_updated_data(data)
    return data


async def test_tolerated_misses_keep_last_value_until_limit(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    client.async_get_data.side_effect = [
        {OBJECT_ID: valid_response(42)},
        {OBJECT_ID: invalid_response()},
        {OBJECT_ID: invalid_response()},
        {OBJECT_ID: invalid_response()},
        {OBJECT_ID: invalid_response()},
        {},
        {OBJECT_ID: invalid_response()},
        {OBJECT_ID: invalid_response()},
        {OBJECT_ID: invalid_response()},
        {OBJECT_ID: valid_response(99)},
        {OBJECT_ID: invalid_response()},
        {OBJECT_ID: invalid_response()},
    ]
    coordinator = RctPowerDataUpdateCoordinator(
        hass,
        MockConfigEntry(domain="rct_power", data={}),
        client=client,
        name_suffix="frequent",
        object_ids=[OBJECT_ID],
        update_interval=30,
        missed_response_tolerance=3,
    )

    assert (await refresh(coordinator))[OBJECT_ID].value == 42
    for _ in range(3):
        assert (await refresh(coordinator))[OBJECT_ID].value == 42
        assert coordinator.has_valid_value(OBJECT_ID)

    assert isinstance((await refresh(coordinator))[OBJECT_ID], InvalidApiResponse)
    assert not coordinator.has_valid_value(OBJECT_ID)

    assert (await refresh(coordinator))[OBJECT_ID].value == 99
    assert (await refresh(coordinator))[OBJECT_ID].value == 99


async def test_zero_tolerance_preserves_immediate_unavailability(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    client.async_get_data.side_effect = [
        {OBJECT_ID: valid_response(42)},
        {OBJECT_ID: invalid_response()},
        {OBJECT_ID: invalid_response()},
    ]
    coordinator = RctPowerDataUpdateCoordinator(
        hass,
        MockConfigEntry(domain="rct_power", data={}),
        client=client,
        name_suffix="frequent",
        object_ids=[OBJECT_ID],
        update_interval=30,
    )

    await refresh(coordinator)
    assert isinstance((await refresh(coordinator))[OBJECT_ID], InvalidApiResponse)
    assert not coordinator.has_valid_value(OBJECT_ID)


async def test_slave_workaround_uses_repeated_read_after_value_change(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    client.async_get_data.side_effect = [
        {OBJECT_ID: valid_response(42)},
        {OBJECT_ID: valid_response(99)},
        {OBJECT_ID: valid_response(43)},
    ]
    coordinator = RctPowerDataUpdateCoordinator(
        hass,
        MockConfigEntry(domain="rct_power", data={}),
        client=client,
        name_suffix="frequent",
        object_ids=[OBJECT_ID],
        update_interval=30,
        slave_workaround_object_id=OBJECT_ID,
    )

    assert (await refresh(coordinator))[OBJECT_ID].value == 42
    assert (await refresh(coordinator))[OBJECT_ID].value == 43
    assert client.async_get_data.await_args_list == [
        call(object_ids=[OBJECT_ID]),
        call(object_ids=[OBJECT_ID]),
        call(object_ids=[OBJECT_ID]),
    ]


async def test_slave_workaround_does_not_repeat_unchanged_value(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    client.async_get_data.side_effect = [
        {OBJECT_ID: valid_response(42)},
        {OBJECT_ID: valid_response(42)},
    ]
    coordinator = RctPowerDataUpdateCoordinator(
        hass,
        MockConfigEntry(domain="rct_power", data={}),
        client=client,
        name_suffix="frequent",
        object_ids=[OBJECT_ID],
        update_interval=30,
        slave_workaround_object_id=OBJECT_ID,
    )

    await refresh(coordinator)
    await refresh(coordinator)

    assert client.async_get_data.await_count == 2


async def test_slave_workaround_does_not_use_changed_first_read_when_repeat_fails(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    client.async_get_data.side_effect = [
        {OBJECT_ID: valid_response(42)},
        {OBJECT_ID: valid_response(99)},
        {OBJECT_ID: invalid_response()},
        {OBJECT_ID: invalid_response()},
    ]
    coordinator = RctPowerDataUpdateCoordinator(
        hass,
        MockConfigEntry(domain="rct_power", data={}),
        client=client,
        name_suffix="frequent",
        object_ids=[OBJECT_ID],
        update_interval=30,
        slave_workaround_object_id=OBJECT_ID,
        missed_response_tolerance=1,
    )

    assert (await refresh(coordinator))[OBJECT_ID].value == 42
    assert (await refresh(coordinator))[OBJECT_ID].value == 42
    assert coordinator.has_valid_value(OBJECT_ID)


async def test_polling_errors_obey_missed_response_tolerance(
    hass: HomeAssistant,
) -> None:
    """Whole-request failures must not bypass configured per-object tolerance."""
    client = AsyncMock()
    client.async_get_data.side_effect = [
        {OBJECT_ID: valid_response(42)},
        *[UpdateFailed("Read stream closed") for _ in range(12)],
    ]
    coordinator = RctPowerDataUpdateCoordinator(
        hass,
        MockConfigEntry(domain="rct_power", data={}),
        client=client,
        name_suffix="frequent",
        object_ids=[OBJECT_ID],
        update_interval=30,
        missed_response_tolerance=5,
    )

    assert (await refresh(coordinator))[OBJECT_ID].value == 42
    for _ in range(5):
        assert (await refresh(coordinator))[OBJECT_ID].value == 42
        assert coordinator.has_available_values

    assert OBJECT_ID not in await refresh(coordinator)
    assert not coordinator.has_valid_value(OBJECT_ID)
    assert not coordinator.has_available_values


async def test_failed_response_is_retried_once_before_counting_miss(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    client.async_get_data.side_effect = [
        {OBJECT_ID: invalid_response()},
        {OBJECT_ID: valid_response(42)},
    ]
    coordinator = RctPowerDataUpdateCoordinator(
        hass,
        MockConfigEntry(domain="rct_power", data={}),
        client=client,
        name_suffix="frequent",
        object_ids=[OBJECT_ID],
        update_interval=30,
    )

    data = await refresh(coordinator)

    assert data[OBJECT_ID].value == 42
    assert coordinator._missed_responses[OBJECT_ID] == 0
    assert coordinator.last_update_had_valid_response
    assert client.async_get_data.await_args_list == [
        call(object_ids=[OBJECT_ID]),
        call(object_ids=[OBJECT_ID]),
    ]


async def test_retry_requests_only_failed_objects_as_a_batch(
    hass: HomeAssistant,
) -> None:
    second_object_id = 2
    third_object_id = 3
    client = AsyncMock()
    client.async_get_data.side_effect = [
        {
            OBJECT_ID: valid_response(10),
            second_object_id: invalid_response(second_object_id),
            third_object_id: invalid_response(third_object_id),
        },
        {
            second_object_id: valid_response(20, second_object_id),
            third_object_id: invalid_response(third_object_id),
        },
    ]
    coordinator = RctPowerDataUpdateCoordinator(
        hass,
        MockConfigEntry(domain="rct_power", data={}),
        client=client,
        name_suffix="frequent",
        object_ids=[OBJECT_ID, second_object_id, third_object_id],
        update_interval=30,
    )

    data = await refresh(coordinator)

    assert data[OBJECT_ID].value == 10
    assert data[second_object_id].value == 20
    assert isinstance(data[third_object_id], InvalidApiResponse)
    assert client.async_get_data.await_args_list == [
        call(object_ids=[OBJECT_ID, second_object_id, third_object_id]),
        call(object_ids=[second_object_id, third_object_id]),
    ]


async def test_failed_retry_counts_only_one_missed_response(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    client.async_get_data.side_effect = [
        {OBJECT_ID: valid_response(42)},
        {OBJECT_ID: invalid_response()},
        {OBJECT_ID: invalid_response()},
        {OBJECT_ID: invalid_response()},
        {OBJECT_ID: invalid_response()},
    ]
    coordinator = RctPowerDataUpdateCoordinator(
        hass,
        MockConfigEntry(domain="rct_power", data={}),
        client=client,
        name_suffix="frequent",
        object_ids=[OBJECT_ID],
        update_interval=30,
        missed_response_tolerance=1,
    )

    await refresh(coordinator)
    assert (await refresh(coordinator))[OBJECT_ID].value == 42
    assert coordinator._missed_responses[OBJECT_ID] == 1
    assert isinstance((await refresh(coordinator))[OBJECT_ID], InvalidApiResponse)
    assert coordinator._missed_responses[OBJECT_ID] == 2
