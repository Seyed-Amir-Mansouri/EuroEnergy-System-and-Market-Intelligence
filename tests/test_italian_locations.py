import json

import pandas as pd
import pytest

from euroenergy.italian_boundaries import evidence
from euroenergy.italian_locations import identify, locate, march_records, summarize


ZONE = "IT-North"
CODE = "003015146"
CURRENT = {CODE, "020112050"}
OLD = {"020090064": "020112050"}


def test_only_exact_current_region_and_municipality_codes_are_primary():
    assert identify(CODE, CURRENT, OLD) == ("current", CODE)
    assert identify(CODE.lstrip("0"), CURRENT, OLD) == ("padded", CODE)
    assert identify("020090064", CURRENT, OLD) == ("superseded", "020112050")
    assert identify("004015146", CURRENT, OLD) == ("unknown", None)
    for value in (None, "0", "003015146 ", "015146", "00301514６", "00301514X"):
        assert identify(value, CURRENT, OLD) == ("missing_or_malformed", None)


def link(*, location=CODE, child=CODE, capacity=200, general=("a", "b"), detail=None, voltage=380, units=True):
    unit = dict(capacity_mw=capacity, location=child, technology="B04")
    record = dict(zone=ZONE, zone_eic="zone", resource_eic="plant", technology="B04", capacity_mw=200,
                  effective_date="2026-01-01", location=location, voltage_kv=voltage, units={"u": unit} if units else {})
    buses = pd.DataFrame(dict(zone=[ZONE, ZONE, ZONE, "IT-South"], voltage=[380, 220, 380, 380]),
                         index=["a", "b", "c", "d"])
    key = identify(location, CURRENT, OLD)[1]
    return locate(record, {ZONE: "ITN1"}, CURRENT, OLD, buses, {key: list(general)},
                  {key: list(general if detail is None else detail)})


def test_one_exact_voltage_and_zone_candidate_never_moves_dispatch():
    record = link()
    assert record["bus_id"] == "a" and record["bus_basis"] == "geographic_candidate"
    assert not record["operator_confirmed"] and not record["dispatch_eligible"]
    assert not record["unique_without_voltage"]
    assert summarize([record])["resolved_by_voltage"]["reconciled_mw"] == 200
    mismatch = link(general=["b"])
    assert mismatch["unique_without_voltage"] and not mismatch["bus_id"]
    assert summarize([mismatch])["wrong_voltage_if_ignored"]["facilities"] == 1


@pytest.mark.parametrize("reason,kwargs", [
    ("boundary_disagreement", {"detail": ["a"]}),
    ("multiple_buses", {"general": ["a", "c"]}),
    ("no_ac_substation", {"general": []}),
    ("other_market_zone", {"general": ["d"]}),
    ("no_matching_voltage", {"voltage": 132}),
    ("unit_location_disagreement", {"child": "0"}),
    ("capacity_or_technology", {"capacity": 201}),
    ("capacity_or_technology", {"units": False}),
    ("padded", {"location": CODE.lstrip("0")}),
    ("superseded", {"location": "020090064", "child": "020112050"}),
])
def test_ambiguous_stale_or_inconsistent_evidence_remains_unresolved(reason, kwargs):
    row = link(**kwargs)
    assert row["result"] == reason and row["bus_id"] is None
    assert row["bus_basis"] == "unresolved"
    if reason in {"padded", "superseded"}:
        assert row["unique_with_normalization"]


def test_reject_substituted_source_or_asset_list(tmp_path):
    file = tmp_path/"receipt.json"
    file.write_text(json.dumps({}))
    with pytest.raises(ValueError, match="Istat evidence"):
        evidence(tmp_path)
    with pytest.raises(ValueError, match="March A95"):
        march_records(file)
