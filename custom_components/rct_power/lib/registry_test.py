"""Tests for the extended RCT object registry."""

from rctclient.registry import REGISTRY as RCT_REGISTRY

from .registry import _ADDITIONAL_OBJECTS


def test_additional_objects_are_unique_and_not_in_rctclient() -> None:
    additional_names = [object_info.name for object_info in _ADDITIONAL_OBJECTS]
    additional_ids = [object_info.object_id for object_info in _ADDITIONAL_OBJECTS]
    rct_names = {object_info.name for object_info in RCT_REGISTRY.all()}
    rct_ids = {object_info.object_id for object_info in RCT_REGISTRY.all()}

    assert len(additional_names) == len(set(additional_names))
    assert len(additional_ids) == len(set(additional_ids))
    assert set(additional_names).isdisjoint(rct_names)
    assert set(additional_ids).isdisjoint(rct_ids)
