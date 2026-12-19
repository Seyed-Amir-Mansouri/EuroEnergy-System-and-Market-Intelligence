"""Verify the stored G05 aggregate evidence without access to the private dispatch files."""

from math import fsum

import pytest

from scripts import scenario_scorecard as score
from scripts.scenario_calibration import LOCK, PLAN, SCORECARD
from scripts.scenario_price_states import LOCK as STATES, design
from scripts.scenario_prices import performance


def test_frozen_development_handoff():
    data = score.load(score.REPORT)
    assert score.fingerprint(score.REPORT) == "48acf7b7fe356e6d37772b9d0e78872b919a16c5ef7373c9ca1540cdfbd4f749"
    assert score.fingerprint(score.ANALYSIS) == score.PIN == data["analysis"]
    assert score.fingerprint(LOCK) == data["study"]
    assert score.fingerprint(score.DRIVERS) == data["driver_ledger"]
    assert score.load(STATES) == design()
    for path, digest in score.load(score.ANALYSIS)["scripts_lf_sha256"].items():
        assert score.fingerprint(score.Path(path)) == digest
    comparison = data["comparison"]
    decision = comparison["decision"]
    actual = performance(decision["original"], decision["stock"])
    assert actual.items() <= decision.items()
    assert data["delivery"] == "complete" and actual["price_screen_met"] and data["performance"] == "met"
    assert decision["selected"] == "stock"
    assert data["qualification"] == decision["qualification"] == "pending"
    assert not any((data["actual_2027_data_used"], data["historical_holdout_used"], decision["independent_run"]))
    assert score.load(SCORECARD)["decision"]["selected"] == "control"
    release = data["v04"]
    assert not any((release["activated"], release["approved_uses"], release["independent_evaluation_authorized"]))
    assert release["review_only"]
    selected = data["cases"][decision["selected"]]
    assert release["configuration_sha256"] == selected["config_sha256"] == score.load(LOCK)["candidate_config"]
    assert release["archive_sha256"] == selected["archive_files"]["scenario_windows.zip"]


def test_physical_change_reconciles():
    report = score.load(score.REPORT)
    original, stock = [report["cases"][k] for k in score.ROLE]
    assert original["full_input_digest_excluding_reconstructed_floor"] == stock[
        "full_input_digest_excluding_reconstructed_floor"]
    assert original["archive_files"] == score.load(LOCK)["control"]
    assert original["archive_files"]["window_index.csv"] == stock["archive_files"]["window_index.csv"]
    assert original["totals"]["demand_mwh"] == stock["totals"]["demand_mwh"]
    assert set(stock["targets"]) == set(score.load(PLAN)["reservoirs"])
    changes = report["comparison"]
    assert changes["closing_depletion_mwh"] > 0 and changes["end_stock_change_mwh"] > 0
    assert changes["paired_max_residual_mw"] < 1e-5
    assert set(changes["areas_worse_mwh"]) == {"CH00", "FR00", "NL00", "ITN1"}
    saving = original["totals"]["unserved_mwh"] - stock["totals"]["unserved_mwh"]
    assert abs(saving-changes["gross_avoided_mwh"]+changes["gross_additional_mwh"]) < .001


@pytest.mark.parametrize("role", score.ROLE)
def test_annual_and_regional_denominators(role):
    plan = score.load(PLAN)
    data = score.load(score.REPORT)["cases"][role]
    assert data["quarters"] == sum(x["quarters"] for x in data["annual"].values()) == 844224
    assert (data["areas"], data["stores"], data["weighted_offer_days"]) == (120, 141, 173852)
    assert data["audit_maxima"]["artificial_mwh"] == 0
    for field, value in data["audit_maxima"].items():
        if field != "reserve_roundoff_mwh":
            assert value <= 1e-5
    for totals in (data["totals"], *data["annual"].values()):
        assert abs(totals["generation_mwh"] + totals["response_mwh"] + totals["discharge_mwh"] -
                   totals["charge_mwh"] + totals["unserved_mwh"] - totals["demand_mwh"]) < .001
    assert set(data["anchors"]) == set(plan["anchors"])
    for y, row in data["anchors"].items():
        assert [row["weather"], row["common_hours"], row["price_zones"],
                row["positive_weight_zones"]] == plan["anchors"][y]
        assert row["quarters"] == row["common_hours"]*4 == row["physical_quarters"]-row["omitted_leap_quarters"]
        assert row["pair_count"] == row["price_zones"]*(row["price_zones"]-1)//2
        states = data["price_states"]["breakdown"][y]["all"]
        assert sum(r["quarters"] for r in states.values()) == row["quarters"]*row["price_zones"]
        assert abs(fsum(r["contribution_eur_mwh"] for r in states.values()) - row["mae"]) < 1e-7
        assert abs(fsum(v["mae"]*v["load_mwh"] for v in row["seasonal"].values()) /
                   row["load_mwh"] - row["mae"]) < 1e-7
