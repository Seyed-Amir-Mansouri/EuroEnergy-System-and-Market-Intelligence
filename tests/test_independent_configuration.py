import json

import pytest

from euroenergy import independent_configuration as dated
from euroenergy import independent_configuration_sources as acquisition
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256


def test_frozen_query_set_is_complete_and_excludes_sealed_period():
    queries = acquisition.requests()
    assert len(queries) == 252
    assert len(dated.days()) == 14 and dated.days()[0] == "2026-05-11"
    assert set(acquisition.boundaries()) == {"may", "july", "summer_trade", "august", "november"}
    for query in queries.values():
        assert query["documentType"] == "A95" and query["businessType"] == "B11"
        assert query["implementation_DateAndOrTime"] in dated.days()
        assert query["biddingZone_Domain"] != dated.BIDDING_ZONE_EIC["DE-LU"]


def test_capture_retries_only_the_unresolved_part_of_the_original_schedule(tmp_path):
    pending = acquisition.requests()
    first, second = list(pending)[:2]
    prior = []
    for attempt in (1, 2):
        folder = tmp_path/f"capture-{attempt:02}"
        folder.mkdir()
        entries = {}
        for name in ([first, second] if attempt == 1 else [second]):
            row = dict(source=acquisition.API_URL, terms=acquisition.TERMS, request=pending[name])
            if name == second and attempt == 1:
                row.update(status=599, issue="HTTP 599")
            else:
                file = folder/name
                file.write_bytes(b"test")
                row.update(status=200, series=1, bytes=4, sha256=_sha256(file))
            entries[name] = row
        receipt = folder/"receipt.json"
        report = dict(acquisition.header(), prior_receipts=list(prior), files=entries)
        receipt.write_text(json.dumps(report))
        prior.append(_sha256(receipt))
    remaining, verified, receipts, failed = acquisition.captures(tmp_path, 2)
    assert len(remaining) == 250 and set(verified) == {first, second} and prior == receipts
    assert list(failed) == [second] and failed[second][0]["attempt"] == 1
    receipt.write_text(json.dumps(report | {"prior_receipts": []}))
    with pytest.raises(ValueError, match="retry chain"):
        acquisition.captures(tmp_path, 2)
    receipt.write_text(json.dumps(report))
    (folder/second).write_bytes(b"edit")
    with pytest.raises(ValueError, match="document"):
        acquisition.captures(tmp_path, 2)


def test_dated_source_digest_binds_area_day_and_receipt(monkeypatch):
    item = dict(areas=["NO1"], implementation_date="2026-05-18", receipt_sha256="b"*64,
                independent_registry_sha256=dated.INDEX_SHA)
    proof = dict(receipts=["b"*64], records={"NO1-A95-2026-05-18.xml": digest(item)})
    monkeypatch.setattr(dated, "approved", lambda: proof)
    dated.validate_source(item)
    for change in (dict(areas=["NO3"]), dict(implementation_date="2026-11-02"),
                   dict(receipt_sha256="c"*64), dict(forecast_eligible=True)):
        with pytest.raises(ValueError, match="dated register"):
            dated.validate_source(item | change)


def test_direct_comparison_catches_lost_future_version_and_calibration_conflict():
    period = acquisition.boundaries()["november"]
    first, start, end = period
    row = dict(resource_eic="x", effective_date="2025-12-01", capacity_mw=10)
    panels = {day: {"NO1": {"x": row}} for day in period}
    history = {day: {"NO1": [row]} for day in period}
    assert dated.stable_zone(*period, panels, history, "NO1")[0] == {"x": row}
    history[first]["NO1"].append(row | dict(effective_date="2026-11-10"))
    stable, flags = dated.stable_zone(*period, panels, history, "NO1")
    assert stable == {} and flags["other_boundary_changes"] == ["x"]
    history[first]["NO1"] = [row | dict(capacity_mw=15)]
    stable, flags = dated.stable_zone(*period, panels, history, "NO1")
    assert not stable and flags["opening_projection_disagreements"] == ["x"]
    history[start]["NO1"].append(row | dict(effective_date=end))
    assert dated.stable_zone(*period, panels, history, "NO1")[1]["changed_in_interval"] == ["x"]
    with pytest.raises(ValueError, match="week"):
        dated.stable_period({}, {}, [], start=first, end=end)


def test_unchanged_mw_does_not_hide_unit_or_zone_changes():
    def plant(key, zone="NO1"):
        return dict(resource_eic=key, zone=zone, capacity_mw=100., technology="B12", voltage_kv=300.,
                    units={key: dict(capacity_mw=100., technology="B12")}, duplicate_unit_rows=0)

    old = {"NO1": {"a": plant("a"), "b": plant("b"), "c": plant("c")}}
    updated = {"NO1": {"b": plant("b"), "d": plant("d")}, "NO2": {"a": plant("a", "NO2")}}
    result = dated.changes(old, updated)
    assert result["identical"]["facilities"] == 1
    assert result["unsupported_carryover"]["reconciled_mw"] == 200.
    assert result["changed_fields"] == {"zone": 1}
    assert result["new_to_set"]["facilities"] == result["absent_from_new_set"]["facilities"] == 1


def test_rating_comparison_holds_the_population_fixed():
    def panel(capacities):
        rows = {k: dict(resource_eic=k, effective_date="2026-03-01", technology="B04", capacity_mw=v,
                        units={k: dict(capacity_mw=v, technology="B04")}) for k, v in capacities.items()}
        return {"IT-North": rows}

    march = panel(dict(a=200, b=100, c=0))
    week = panel(dict(a=120, c=100, d=90))
    today = panel(dict(a=100, b=200, c=100))
    scores = dated.opening_comparison(march, week, today)
    assert scores["common_ratings"] == dict(reconciled_in_all_three=1, march_absolute_change_mw=100,
                                             preceding_week_absolute_change_mw=20)
    assert scores["march"]["revised_same_effective_date"] == 3
    assert scores["march"]["absolute_change_mw"] == 200
    assert scores["preceding_week"]["missing"] == scores["preceding_week"]["extra"] == 1
    assert scores["preceding_week"]["identical"] == 1
