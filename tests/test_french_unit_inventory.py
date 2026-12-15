from copy import deepcopy

import pytest

from euroenergy import french_unit_inventory as fr
from euroenergy.source_contract import digest, summarize


def test_french_register_snapshots_are_dated_validation_evidence():
    rows = fr.register_rows(fr._expected())
    assert [r["series_id"] for r in rows] == ["2026-03-23", "2026-03-30"]
    assert summarize(rows)["records_by_field"] == {"registered_generation_capacity": 2}
    for change in ({"areas": ["CH"]}, {"usage": "historical_mapping"}, {"confirmed_injections": 1},
                   {"implementation_date": rows[1]["series_id"]}, {"native_minutes": 15}, {"counts": {}},
                   {"retrieved_utc": rows[1]["retrieved_utc"]}, {"receipt_sha256": "a"*64}):
        with pytest.raises(ValueError):
            summarize([rows[0] | change])


@pytest.fixture
def matrices(monkeypatch):
    # Keep the licensed identities local. Only the two identity hashes are replaced for this fixture.
    evidence = fr._expected()
    links = {f"unit-{i}": f"resource-{i}" for i in range(57)}
    for segment in evidence["segments"]:
        segment["unit_order_sha256"] = digest(list(links))
    monkeypatch.setattr(fr, "LINKS", digest(links))
    monkeypatch.setattr(fr, "_expected", lambda: deepcopy(evidence))
    return fr.records(deepcopy(evidence), links)


def test_french_generation_retains_native_clock_unit_order_and_withdrawals(matrices):
    report = summarize(matrices)
    assert report["records"] == 10 and report["forecast_eligible_records"] == 0
    assert all(r["areas"] == ["FR"] and r["usage"] == "validation_only" for r in matrices)
    daily = matrices[2:]
    assert sum(r["quarters"] for r in daily) == 764
    assert all(r["generation_cells"] + r["withdrawal_cells"] == 57*r["quarters"] for r in daily)
    assert daily[6]["quarters"] == 92 and daily[6]["series_id"] == "A73-FR-20260329"
    assert daily[6]["delivery_end_exclusive_utc"] == "2026-03-29T22:00:00+00:00"
    with pytest.raises(ValueError, match="Duplicate"):
        summarize(matrices + [daily[6]])


def test_french_generation_rejects_modified_series_and_ineligible_uses(matrices):
    row = matrices[-2]
    units, resources = row["unit_eics"], row["registered_resources"]
    for change in ({"unit_eics": units[:-1]}, {"unit_eics": [units[0]]*57}, {"registered_resources": None},
                   {"unit_eics": units[::-1], "registered_resources": resources[::-1]},
                   {"registered_resources": resources[::-1]}, {"native_minutes": 60}, {"quarters": 96},
                   {"withdrawal_cells": -1}, {"areas": ["CH"]}, {"direction_basis": "unsigned"},
                   {"mw_sha256": "b"*64}, {"direction_sha256": "c"*64}, {"document_revision": "invalid"},
                   {"forecast_eligible": True}, {"usage": "historical_reconstruction"}, {"series_id": "unseen"},
                   {"delivery_start_utc": row["delivery_end_exclusive_utc"]}, {"available_at_utc": row["created_utc"]}):
        with pytest.raises(ValueError):
            summarize([row | change])
