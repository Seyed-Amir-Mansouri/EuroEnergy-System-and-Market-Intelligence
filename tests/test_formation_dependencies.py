from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from euroenergy.routing_inventory import verified
from scripts.formation_dependencies import audit_week, capacity, check_bounds, danish_gaps, fractions, national_tables
from scripts.formation_development import file_digest
from scripts.formation_inputs import WEEKS
from scripts.formation_reproduction import FROZEN, nomination
from scripts.verify_foundation import BENCH


REPORT = "96fa5336a59ccad56cf880898c0c1a97143249a5586233c891f1dae515b5a4b5"
FULL = pd.date_range("2026-03-16T00:00Z", periods=1344, freq="15min")
STUDY = FULL[672:]


def test_dispatchable_input_ignores_any_evaluated_generation():
    data = pd.Series(50., index=FULL)
    data.iloc[0] = np.nan
    data.iloc[671] = 100.
    gaps = dict(prior={}, proxy={})
    for series in (data, data.iloc[:672], data.mask(data.index >= STUDY[0], np.inf)):
        mw = capacity(series, STUDY, "Fossil gas", "X", gaps)
        np.testing.assert_allclose(mw, 110.)
    assert gaps["prior"]["X"] == {"missing": 1, "offered": True, "missing_dates_utc": ["2026-03-16"]}
    data.iloc[:672] = np.nan
    assert capacity(data, STUDY, "Fossil gas", "X", gaps) is None
    assert gaps["prior"]["X"]["missing"] == 672 and gaps["prior"]["X"]["offered"] is False


def test_gaps_preserved_before_legacy_fill_and_area_aggregation():
    de = pd.DataFrame({"Load": 100., "Solar": 5.}, index=FULL)
    lu = pd.DataFrame({"Load": 8.}, index=FULL)
    de.loc[STUDY[1], "Load"] = lu.loc[STUDY[1], "Load"] = np.nan
    lu.loc[STUDY[2], "Load"] = np.nan
    de.loc[STUDY[:3], "Solar"] = [np.nan, -0.5, 0]
    offers, demand, flags, gaps, missing = national_tables([("DE", de), ("LU", lu)], STUDY)
    np.testing.assert_array_equal(demand["DE-LU"], 108.)
    assert flags["DE-LU"].sum() == 2
    assert gaps["proxy"]["DE/Solar"] == {"missing": 1, "negative": 1, "missing_dates_utc": ["2026-03-23"]}
    assert missing["DE/Solar"].sum() == 1
    np.testing.assert_array_equal(offers["DE/Solar"].iloc[:4], [0, 0, 0, 5])
    lu.loc[STUDY[:13], "Load"] = np.nan
    with pytest.raises(ValueError, match="Unresolved load"):
        national_tables([("LU", lu)], STUDY)
    lu["Load"] = 8.
    lu.loc[FULL[660:673], "Load"] = np.nan
    with pytest.raises(ValueError, match="Unresolved load"):
        national_tables([("LU", lu)], STUDY)


def test_missing_danish_hours_count_each_settlement_once_without_assigning_partial_hours():
    missing = pd.DataFrame(False, index=STUDY, columns=["DK/Solar", "DK/Wind offshore", "DK/Wind onshore"])
    missing.loc[STUDY[:11], "DK/Solar"] = True
    fields = pd.DataFrame({"wind": 0., "windOffshore": 0., "solar": 15.}, index=STUDY)
    fields.loc[STUDY[:4], "solar"] = 0.
    result = danish_gaps(missing, {"DK1": fields, "DK2": fields})
    assert result["Solar"] == dict(whole_missing_hours=2, positive_hours=1, reported_mwh=30.,
                                    partial_hour_missing_quarters=3)
    assert not result["Wind onshore"]["positive_hours"]


def test_zonal_share_uses_delivery_week_only_for_variable_proxy():
    volumes = {z: pd.DataFrame({"mw": x}, index=FULL) for z, x in (("x", 3.), ("y", 1.))}
    volumes["x"].loc[STUDY, "mw"] = 0.
    volumes["y"].loc[STUDY[0], "mw"] = 0.
    fixed = fractions(volumes, ["mw"], STUDY, False)
    variable = fractions(volumes, ["mw"], STUDY, True)
    np.testing.assert_allclose(fixed.x, .75)
    assert variable.x.iloc[0] == .75 and variable.x.iloc[1:].eq(0).all()
    volumes["x"].loc[STUDY, "mw"] = np.inf
    assert fractions(volumes, ["mw"], STUDY, False).equals(fixed)
    with pytest.raises(ValueError, match="Invalid shares"):
        fractions(volumes, ["mw"], STUDY, True)


def trade_inputs():
    routes = [["A", str(i)] for i in range(27)]
    fixed = ["DK1--GB"]+[f"F--G{i}" for i in range(25)]
    free = ["--".join(pair) for pair in routes]
    links = pd.DataFrame({"fixed_trade": [False]*27+[True]*26}, index=free+fixed)
    upper = np.full((672, len(links)), 20.)
    lower = upper.copy()
    lower[:, :27] = -20.
    case = SimpleNamespace(links=links, clock=STUDY, values={"lower_mw": lower, "upper_mw": upper},
                           comparison={"dispatch_panel": {"commercial_corridors": routes}})
    return case, {k.replace("DK1", "DK"): pd.Series(20., index=FULL) for k in links.index}


def test_commercial_labels_do_not_set_scored_bounds_and_fixed_gaps_fail():
    case, raw = trade_inputs()
    raw["A--0"].loc[STUDY] = 10000.
    raw["A--0"].iloc[1] = np.nan
    assert check_bounds(case, raw)["missing_prior"] == {"A--0": 1}
    raw["A--0"].iloc[0] = -21.
    with pytest.raises(ValueError, match="free trade bound"):
        check_bounds(case, raw)
    raw["A--0"].iloc[0] = -20.
    raw["DK--GB"].loc[STUDY[0]] = np.nan
    with pytest.raises(ValueError, match="missing schedule"):
        check_bounds(case, raw)


@pytest.mark.parametrize("week", ["2027-01-04", "2026-04-13", "../march"])
def test_other_dates_rejected_before_archive_access(week):
    with pytest.raises(ValueError, match="Historical weeks only"):
        audit_week(week, {})


def test_historical_gap_report_pins_all_cases_and_keeps_mandatory_failures():
    report = verified(BENCH/"formation-dependencies-v1.json", REPORT)
    assert report["nomination_sha256"] == FROZEN and report["use"] == "historical_input_audit_only"
    assert not report["trial_access"] and not report["qualified_regions"]
    assert report["italian_load_check"] == "national_total_only"
    for module, digest in report["code_sha256"].items():
        assert file_digest(Path("scripts")/f"formation_{module}.py") == digest
    weeks = report["weeks"]
    assert set(weeks) == set(WEEKS)
    records = nomination()["windows"]
    for w, row in weeks.items():
        assert row["comparison_sha256"] == records[w]["comparison_sha256"]
        for role in ("national", "joint_and_candidate"):
            assert row[role]["exchange"]["fixed_observed"] == 26
            assert row[role]["exchange"]["scored_peak_bounds"] == 27
            assert row[role]["exchange"]["missing_prior"] == {}
        assert row["norway_zonal_gaps"] == {"prior": {}, "proxy": {}}
        assert row["joint_and_candidate"]["affected_quarters"] == row["national"]["affected_quarters"]
    assert sum(r["national"]["interpolated_area_quarters"] for r in weeks.values()) == 41
    assert sum(r["joint_and_candidate"]["interpolated_area_quarters"] for r in weeks.values()) == 53
    assert sum(r["national"]["affected_outside_diagnostics"] for r in weeks.values()) == 35
    assert sum(r["national_proxy_missing_outside_diagnostics"] for r in weeks.values()) == 635
    proxy = [v for r in weeks.values() for v in r["national_gaps"]["proxy"].values()]
    assert sum(v["missing"] for v in proxy) == 729
    dk = [v for r in weeks.values() for v in r["danish_missing_hour_comparison"].values()]
    assert all(v["positive_hours"] == v["whole_missing_hours"] for v in dk)
    assert sum(v["whole_missing_hours"] for v in dk) == 131
    assert sum(v["partial_hour_missing_quarters"] for v in dk) == 110
    assert sum(v["reported_mwh"] for v in dk) == pytest.approx(6265.045825, abs=1e-6)
