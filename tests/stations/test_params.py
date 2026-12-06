import re

from co2.stations.params import STAGE, StationParams


def test_stage():
    assert STAGE == "station"


def test_hash_stable():
    h = StationParams().hash()
    assert h == StationParams().hash()
    assert re.fullmatch(r"[0-9a-f]{12}", h)


def test_hash_changes_with_tz_and_threshold():
    base = StationParams().hash()
    assert StationParams(tz="UTC").hash() != base
    assert StationParams(co_unit_threshold=10.0).hash() != base


def test_hash_covers_rules_version():
    assert StationParams(rules_version="2").hash() != StationParams().hash()


def test_to_dict_includes_tables():
    d = StationParams().to_dict()
    assert d["tz"] == "Asia/Ho_Chi_Minh"
    assert {"parameter_columns", "qc_ranges", "met_group", "missing_tokens"} <= d.keys()
    assert d["parameter_columns"]["RH"] == "humidity"
    assert d["qc_ranges"]["co"][0] == "ug/m3"
