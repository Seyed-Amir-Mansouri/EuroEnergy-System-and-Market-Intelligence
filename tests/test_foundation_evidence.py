import json
import shutil

import pytest

from scripts.verify_foundation import BENCH, OUTPUT, forecast, locations, provenance, verify


def read(key):
    return json.loads((BENCH/(key+".json")).read_bytes())


def test_repository_evidence_is_portable_and_does_not_authorize_release(tmp_path):
    result = verify()
    assert not result["pilot_release_verified"]
    assert result["forecast"]["scored_quarters"] == 0
    assert result["forecast"]["holdout_quarters"] == 2688
    assert result["scenarios"]["quarters"] == 844224
    assert len(result["geography"]["inferred_planning_links"]) == 18
    assert result["historical_reconstruction"]["independent_quarters"] == 3360
    assert result["provenance"]["records"] == 16369
    assert result["assignments"]["confirmed_injection_buses"] == 0
    shutil.copyfile(BENCH/OUTPUT, tmp_path/OUTPUT)
    for name in result["benchmark_sha256"]:
        src = BENCH/(name+".json")
        (tmp_path/src.name).write_bytes(src.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert verify(tmp_path) == result
    changed = tmp_path/"march-2026-transformer-groups.json"
    changed.write_bytes(changed.read_bytes()+b" ")
    with pytest.raises(ValueError, match="Different linked evidence"):
        verify(tmp_path)


def test_current_preflight_evidence_must_not_backdate_prospective_records():
    preflight = read("de-lu-input-readiness-2026-12-14")
    later = read("de-lu-prospective-as-of-2026-12-15T121230Z")
    for field in ("complete_revision_history", "original_publication_verified", "actual_auction_closure_verified"):
        with pytest.raises(ValueError, match="Prospective"):
            forecast(preflight, dict(later, **{field: True}))
    with pytest.raises(ValueError, match="preflight"):
        forecast(dict(preflight, evaluation_price_intervals=2688), later)


def test_evidence_rejects_misclassified_inventory_and_inflated_demand():
    current = read("source-inventory-annual-capacity-2026")
    previous = read("source-inventory-independent-configuration-2026")
    with pytest.raises(ValueError, match="inventory"):
        provenance(dict(current, forecast_eligible_records=1), previous)
    data = read("march-2026-transformer-groups")
    areas = read("european-evidence-2026")["areas"]
    for row in (data["demand"]["NO1"], areas["NO1"]["split_market"]["norway_demand_proxy"]):
        row["fallback_mwh"] += 1.
    with pytest.raises(ValueError, match="demand"):
        locations(data["cohorts"], data, areas)


def test_independent_scenario_reader_reconciles_every_region_and_calendar_year():
    paired = read("closed-loop-all-8794-days")
    hours = read("closed-loop-hours-8794")
    total = hours["all_days"]
    years = hours["annual"]
    assert years[0]["quarters"] == 28*96
    assert all(a["end_exclusive"] == b["start"] for a, b in zip(years, years[1:]))
    for key in ("control", "split"):
        assert sum(r[key]["system_duration_h"] for r in years) == total[key]["system_duration_h"]
        assert sum(r[key]["unserved_mwh"] for r in years) == pytest.approx(total[key]["unserved_mwh"], abs=.025)
        for area, region in total["regions"].items():
            record = paired["areas_with_unserved_energy"].get(area, {})
            assert region[key]["mwh"] == record.get(key+"_mwh", 0)
            assert region[key]["duration_h"] == record.get(key+"_hours", 0)
    assert total["unserved_change_mwh"] == paired["unserved_change_mwh"]
    assert total["hourly_price_difference_eur_per_mwh"] <= total["quarter_price_difference_eur_per_mwh"]
