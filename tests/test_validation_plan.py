from copy import deepcopy
import json
from pathlib import Path

import pandas as pd
import pytest

from euroenergy.replay import run_replay
from euroenergy.validation_plan import check_cases, check_geography, read_plan
from euroenergy.zonal_inputs import check_registry_portfolio, read_registry


PLAN = Path("data/independent-replay-2026.json")
REGISTRIES = [Path(f"data/{country}-market-march-2026.json") for country in ("norway", "sweden", "denmark", "italy")]


def _correction(plan):
    frozen = plan["model"]
    return {
        "bus_id": "way/400567451-220", "area": "FI", "country_override": "FI",
        "valid_from_utc": "2026-03-16T00:00Z", "valid_to_utc": "2026-03-30T00:00Z",
        "available_at_utc": "2026-03-15T12:00Z", "grid_buses_sha256": frozen["grid_buses_sha256"],
        "file": "not-opened.pdf", "sha256": "a"*64, "source_ref": "fixture",
    }


def test_metadata_preflight_does_not_read_outcomes_or_extend_the_march_registry(tmp_path):
    plan = read_plan(PLAN)
    manifest = tmp_path / "assignments.csv"
    pd.DataFrame([_correction(plan)]).to_csv(manifest, index=False)
    report = check_geography(plan, REGISTRIES, manifest)
    json.dumps(report, allow_nan=False)
    assert report["windows"]["march_rehearsal"]["dated_metadata_complete"]
    for key in ("july", "november"):
        window = report["windows"][key]
        assert window["expected_quarters"] == 672 and not window["corrections_in_window"]
        assert window["missing_registries"] == ["DK", "IT", "NO", "SE"]
        assert not window["dated_metadata_complete"]
    with pytest.raises(ValueError, match="cover calibration"):
        run_replay(tmp_path, tmp_path / "missing", "2026-06-29T00:00Z", "2026-07-13T00:00Z",
                   "2026-07-06T00:00Z", "2026-07-13T00:00Z", zone_registry=REGISTRIES[0])


def test_registry_set_rejects_mismatched_commercial_boundaries():
    no, se, dk, it = [read_registry(path)[0] for path in REGISTRIES]
    start, end = pd.Timestamp(no["valid_from_utc"]), pd.Timestamp(no["valid_to_utc"])
    check_registry_portfolio([no, se, dk, it], start, end)
    with pytest.raises(ValueError, match="Multiple active"):
        check_registry_portfolio([no, no], start, end)
    check_registry_portfolio([se, it], start, end)
    dk["borders"].remove(["DK1", "NO2"])
    with pytest.raises(ValueError, match="commercial corridor"):
        check_registry_portfolio([no, dk], start, end)
    dk["fixed_external"].append(["DK1", "NO2"])
    with pytest.raises(ValueError, match="commercial corridor"):
        check_registry_portfolio([no, dk], start, end)


def test_plan_hash_survives_windows_checkout_but_rejects_model_selection(tmp_path):
    copy = tmp_path / PLAN.name
    copy.write_bytes(PLAN.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    plan = read_plan(copy)
    assert len(plan["observed_zones"]) == 38 and len(plan["internal_spreads"]) == 17
    assert len(plan["commercial_corridors"]) == 27
    plan["cases"]["joint"]["italian_load"] = "MarketLoad"
    copy.write_text(json.dumps(plan))
    with pytest.raises(ValueError, match="frozen"):
        read_plan(copy)


def _summaries(plan):
    model = plan["model"]
    specs = {s["country"]: s for s, _ in map(read_registry, REGISTRIES)}
    windows = plan["windows"]["march_rehearsal"]
    folders, summaries = [], []
    for name in ("joint", "national-eur", "sweden-italy"):
        folders.append(Path(name))
        case = plan["cases"][name]
        summary = {
            **windows, "input_archive_end_exclusive": windows["end_exclusive"], "replay_intervals": 672,
            "market_areas": list(range(case["areas"])), "grid_interval": "2026-03-23T12:00Z",
            "bus_country_assignments": {"grid_buses_sha256": model["grid_buses_sha256"],
                                        "assignments": [_correction(plan)]},
            **{key: model[key] for key in ("offer_case", "offer_assumptions", "transfer_case")},
        }
        splits = []
        for country in case["splits"]:
            entry = {"registry": specs[country], "settlement_demand": False}
            if country == "IT":
                absolute = name == "sweden-italy"
                entry.update(absolute_load=absolute, terna={"MarketLoad" if absolute else "TotalLoad": {},
                                                         "GenerationPlants": {}})
            if country == "SE":
                entry["transfer_proxy"] = {"forward_reverse_mw": model["swedish_transfer"]}
                entry["reservoir_calibration_median_eur_per_mwh"] = dict.fromkeys(specs[country]["zones"], 1.)
            if country == "DK":
                entry["energinet_sha256"] = {"source": "a"*64}
            splits.append(entry)
        if splits:
            summary.update(zonal_reconstruction=splits[0], additional_zonal_reconstructions=splits[1:])
        summaries.append(summary)
    return folders, summaries


def test_frozen_configuration_checks_controls_periods_assumptions_and_load():
    plan = read_plan(PLAN)
    folders, summaries = _summaries(plan)
    assert check_cases(plan, folders, summaries) == "march_rehearsal"
    with pytest.raises(ValueError, match="configurations"):
        check_cases(plan, folders[:2], summaries[:2])
    for key, value in (("transfer_case", "directional_peak"), ("replay_intervals", 671),
                       ("start", "2026-03-24T00:00Z"), ("grid_interval", "2026-03-23T11:00Z")):
        changed = deepcopy(summaries)
        changed[0][key] = value
        with pytest.raises(ValueError):
            check_cases(plan, folders, changed)
    changed = deepcopy(summaries)
    changed[1]["bus_country_assignments"]["assignments"][0]["valid_to_utc"] = "2026-03-29T00:00Z"
    with pytest.raises(ValueError, match="evidence window"):
        check_cases(plan, folders, changed)
    summaries[2]["additional_zonal_reconstructions"][0]["absolute_load"] = False
    with pytest.raises(ValueError, match="Italian"):
        check_cases(plan, folders, summaries)
