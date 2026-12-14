import json

import pandas as pd
import pytest

from euroenergy.independent_panel import PLAN
from euroenergy.validation_plan import PLAN_SHA256, read_plan
from scripts.report_independent_replay import _contiguous, _differences, _price_diagnostics, _shortfall, _support
from scripts.run_independent_meters import _design, _score


def test_coverage_export_lists_area_status_and_rechecks_original_bytes(tmp_path):
    from euroenergy.sources import _sha256

    source = tmp_path / "summary.json"
    source.write_text("{}")
    evidence = {"summary.json": _sha256(source)}
    status = {"supported": 1, "approximated": 1}
    report = {
        "catalog_zone_counts": status, "zone_counts": {**status, "unsupported": 1}, "replay_sha256": evidence,
        "price_zones": {"IT-North": {"status": "approximated"}, "AT": {"status": "supported"},
                        "BA": {"status": "unsupported"}},
    }
    (tmp_path / "coverage.json").write_text(json.dumps(report))
    run = {"catalog_zone_counts": status, "sha256": evidence}
    assert _support(tmp_path, run) == {
        "supported": ["AT"], "approximated": ["IT-North"], "unsupported": ["BA"]
    }
    source.write_text("changed")
    with pytest.raises(ValueError, match="Coverage"):
        _support(tmp_path, run)


def test_price_diagnostics_count_absolute_error_and_require_the_same_panel():
    rows = pd.DataFrame({
        "observed_price_eur_per_mwh": [100, 200], "simulated_price_eur_per_mwh": [110, 110],
        "utc_start": ["2026-07-06 00:00:00+00:00", "2026-07-06 00:15:00+00:00"],
    })
    result = _price_diagnostics(rows, {"count": 2, "mae": 50})
    assert result["observed_above_generic_max"] == 1 and result["modelled_above_generic_max"] == 0
    assert result["fraction_of_absolute_error_above_generic_max"] == 0.9
    with pytest.raises(ValueError, match="Different"):
        _price_diagnostics(rows.iloc[:1], {"count": 2, "mae": 50})


def test_difference_panel_displays_regressions_and_rejects_truncation():
    def case(x):
        return {"all": {"by_zone": {"SE1": {"count": 672, "mae": x}},
                        "by_border": {"SE1--SE2": {"count": 672, "mae": 10 - x}}}}

    runs = {"control": case(2), "alternative": case(5)}
    assert _differences(runs, "control")["alternative"] == {"by_zone": {"SE1": 3}, "by_border": {"SE1--SE2": -3}}
    runs["control"]["all"]["by_zone"]["SE1"]["count"] = 671
    with pytest.raises(ValueError, match="Incomplete"):
        _differences(runs, "control")


def test_shortfall_bound_uses_signed_limits_and_keeps_fixed_exports():
    stamp = pd.Timestamp("2026-07-06T00:00Z")
    zones = pd.DataFrame([dict(utc_start=stamp, area="A", demand_mw=90, unserved_mw=20,
                               unmodelled_generation_mw=0)])
    offers = pd.DataFrame([dict(utc_start=stamp, area="A", available_mw=60)])
    trades = pd.DataFrame([
        dict(utc_start=stamp, border="A--B", origin="A", destination="B", fixed_trade=True,
             lower_mw=10, upper_mw=10),
        dict(utc_start=stamp, border="C--A", origin="C", destination="A", fixed_trade=False,
             lower_mw=-25, upper_mw=20),
    ])
    bounds = _shortfall(zones, offers, trades)["A"]
    assert bounds["fixed_borders"] == ["A--B"]
    assert bounds["unserved_mwh"] == bounds["shortfall_even_at_maximum_imports_mwh"] == 5
    with pytest.raises(ValueError, match="Impossible"):
        _shortfall(zones.assign(unserved_mw=19), offers, trades)


def test_missing_periods_preserve_native_step_and_exclusive_end():
    times = pd.date_range("2026-06-29T00:00Z", freq="h", periods=5)
    assert _contiguous([t.isoformat() for t in times[[0, 1, 3]]], 60) == [
        [times[0].isoformat(), times[2].isoformat()], [times[3].isoformat(), times[4].isoformat()]
    ]


def test_meter_panel_preserves_study_windows_and_cut_directions():
    design = _design()
    plan = read_plan(PLAN)
    assert design["replay_plan_sha256"] == PLAN_SHA256
    assert set(design["cases"]) == set(plan["cases"])
    assert design["windows"] == [k for k, v in plan["windows"].items() if v["role"] == "independent"]
    pairs = [p for c, v in design["meters"].items() if c != "IT" for p in v["pairs"]]
    assert len(pairs) == 5 and all(p in plan["internal_spreads"] or p[::-1] in plan["internal_spreads"] for p in pairs)


def test_native_hour_requires_four_clean_quarters_and_keeps_end_measurements():
    times = pd.date_range("2026-07-06T00:00Z", periods=8, freq="15min")
    flows = pd.DataFrame({("DK1", "DK2"): range(8)}, index=times)
    readings = pd.DataFrame({"west_mw": [1.5, 6], "east_mw": [1.5, 5]}, index=times[::4])
    clean = pd.Series(True, index=times)
    clean.iloc[2] = False
    result = _score(readings, {"model": flows}, clean, True)
    west = result["DK1--DK2-west"]["runs"]["model"]
    east = result["DK1--DK2-east"]["runs"]["model"]
    assert west["all"]["count"] == 2 and west["all"]["mae"] == 0.25
    assert west["common_without_diagnostics"]["count"] == 1
    assert west["common_without_diagnostics"]["bias"] == -0.5
    assert east["common_without_diagnostics"]["bias"] == 0.5
    with pytest.raises(ValueError, match="Incomplete"):
        _score(readings, {"model": flows.iloc[1:]}, clean, True)


def test_meter_gaps_are_never_zero_or_a_passing_validation():
    times = pd.date_range("2026-07-06T00:00Z", periods=4, freq="15min")
    key = ("SE2", "SE3")
    flows = pd.DataFrame({key: [4, 4, 4, 4]}, index=times)
    meters = pd.DataFrame({key: [None, None, -4, 0]}, index=times)
    clean = pd.Series([True, True, False, False], index=times)
    report = _score(meters, {"model": flows}, clean, False)["SE2--SE3"]
    assert report["missing_utc"] == [t.isoformat() for t in times[:2]]
    assert report["runs"]["model"]["all"]["mae"] == 6
    assert report["runs"]["model"]["common_without_diagnostics"] is None
