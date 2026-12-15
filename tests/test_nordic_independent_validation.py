import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from euroenergy.nordic_archive import study_clock
from euroenergy.nordic_controls import national
from euroenergy.nordic_independent_validation import _physical
from euroenergy.nordic_meter_panel import requests_for
from euroenergy.nordic_plan import norwegian_archive, read_nordic_plan
from euroenergy.nordic_replay import measured_swedish_demand, reservoir_curve


@pytest.mark.parametrize("window", ["august", "october"])
def test_meter_queries_and_calibration_are_separate(window):
    plan = read_nordic_plan()
    clock = study_clock(window)
    queries = requests_for(window)
    assert len(queries) == 24
    for border in plan["validation"]["meter_quarters_utc"]:
        a, b = border.split("--")
        for source, target in ((a, b), (b, a)):
            q = queries[f"A11-{source}-to-{target}"]
            assert q["documentType"] == "A11" and q["periodStart"] == clock[0].strftime("%Y%m%d%H%M")
            assert q["periodEnd"] == (clock[-1] + pd.Timedelta(minutes=15)).strftime("%Y%m%d%H%M")
    earlier = pd.Series(10., index=clock - pd.Timedelta(days=7))
    assert reservoir_curve(earlier, earlier, 12, window=window)
    with pytest.raises(ValueError, match="prior-week"):
        reservoir_curve(earlier, earlier.set_axis(clock), 12, window=window)
    with pytest.raises(ValueError, match="frozen"):
        requests_for("march")


def test_swedish_alternative_requires_national_identity_and_exact_window():
    areas = pd.DataFrame(10., index=study_clock("august"), columns=["SE1", "SE2", "SE3", "SE4"])
    observed = areas.copy()
    observed["SE3"] -= 1
    observed["SE4"] += 1
    (changed,), evidence = measured_swedish_demand((areas,), observed, window="august")
    assert changed.equals(observed) and evidence["reallocated_mwh"] == 168
    observed.iloc[0, 0] += 0.000002
    with pytest.raises(ValueError, match="national load changed"):
        measured_swedish_demand((areas,), observed, window="august")
    with pytest.raises(ValueError, match="Incomplete"):
        measured_swedish_demand((areas,), areas, window="october")


def test_hourly_observations_require_all_four_retained_quarters_and_matched_projections():
    clock = study_clock("october")[-8:]
    meters = pd.DataFrame({"NO2--NO5": [1., 1., 1., np.nan, 2., 2., 2., 2.]}, index=clock)
    hourly = pd.DataFrame({"west": [3., 1.], "east": [1., 2.]}, index=clock[::4])
    flows = pd.DataFrame({"NO2--NO5": [1., np.nan, 1., 1., 1., 1., 1., 1.], "DK1--DK2": 1.}, index=clock)
    retained = pd.Series(True, index=clock)
    score = _physical(meters, hourly, flows, retained)
    assert score["quarterly"]["count"] == 6 and score["quarterly"]["mae"] == pytest.approx(4/6)
    assert score["great_belt"]["west"]["mae"] == 1
    retained.iloc[0] = False
    score = _physical(meters, hourly, flows, retained)
    assert score["quarterly"]["count"] == 5
    assert score["great_belt"]["west"]["count"] == 1 and score["great_belt"]["west"]["mae"] == 0
    assert score["great_belt"]["east"]["mae"] == 1


def test_norwegian_retry_must_match_known_vintages(tmp_path):
    assert norwegian_archive(tmp_path, "august") == tmp_path / "no"
    for folder in ("no", "no-retry-1"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "source-receipt.json").write_text("{}")
    with pytest.raises(ValueError, match="retry receipts"):
        norwegian_archive(tmp_path, "august")
    assert norwegian_archive(tmp_path, "october") == tmp_path / "no"


def test_standalone_controls_reject_unplanned_dates_and_regional_inputs(tmp_path):
    with pytest.raises(ValueError, match="frozen"):
        national(tmp_path, tmp_path, "april")
    assert not list(tmp_path.iterdir())
    (tmp_path / "summary.json").write_text(json.dumps({"zonal_reconstruction": {"country": "NO"}}))
    with pytest.raises(ValueError, match="national control"):
        national(tmp_path, tmp_path, "october")


def test_missing_hour_is_never_filled_from_a_previous_variable_block():
    from euroenergy.bidding_zones import BIDDING_ZONE_EIC
    from euroenergy.october_load import _hourly, _requests

    hours = pd.date_range("2026-10-25T00:00Z", periods=3, freq="h")
    eic = BIDDING_ZONE_EIC["BG"]
    raw = f"""<Document><type>A65</type><process.processType>A16</process.processType>
    <TimeSeries><businessType>A04</businessType><quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name>
    <outBiddingZone_Domain.mRID>{eic}</outBiddingZone_Domain.mRID><curveType>A03</curveType>
    <Period><timeInterval><start>2026-10-25T00:00Z</start><end>2026-10-25T01:00Z</end></timeInterval>
    <resolution>PT60M</resolution><Point><position>1</position><quantity>22</quantity></Point></Period>
    <Period><timeInterval><start>2026-10-25T02:00Z</start><end>2026-10-25T03:00Z</end></timeInterval>
    <resolution>PT60M</resolution><Point><position>1</position><quantity>26</quantity></Point></Period>
    </TimeSeries></Document>""".encode()
    result = _hourly(raw, "BG", hours)
    assert result.iloc[[0, 2]].tolist() == [22, 26] and pd.isna(result.iloc[1])
    with pytest.raises(ValueError, match="identity"):
        _hourly(raw, "DK1", hours)
    assert {q["periodStart"] for q in _requests().values()} == {"202610120000"}
    assert {q["periodStart"] for q in _requests(focused=True).values()} == {"202610240000"}


def test_archive_uses_every_case_and_identical_observations():
    from euroenergy.nordic_plan import NORDIC_SHA256, configurations

    plan = read_nordic_plan()
    report = json.loads(Path("docs/benchmarks/august-2026-nordic-replay.json").read_bytes())
    assert report["plan_sha256"] == NORDIC_SHA256 and report["hypotheses"] == plan["design"]["hypotheses"]
    assert report["window"] == "august" and tuple(report["cases"]) == configurations(plan)
    reference = report["controls"]["joint"]["all"]
    for case, row in report["cases"].items():
        scores = row["all"]
        assert scores["price_eur_per_mwh"]["count"] == 38*672
        assert scores["spread_eur_per_mwh"]["count"] == 17*672
        assert scores["free_commercial_exchange"]["count"] == 27*672
        assert scores["generation"]["count"] == reference["generation"]["count"]
        assert scores["meters_mw"]["quarterly"]["count"] == 12*672
        assert all(m["count"] == 168 for m in scores["meters_mw"]["great_belt"].values())
        assert row["audited_balance_max_mw"] < 1e-5
        if not case.endswith("control"):
            assert row["diagnostics"]["violated_rows"] == 0
    actual = report["cases"][plan["design"]["reference"]]["all"]
    for key in ("price_eur_per_mwh", "spread_eur_per_mwh", "generation", "free_commercial_exchange"):
        assert actual[key] == pytest.approx(reference[key], abs=1e-6)


def test_incomplete_october_control_has_no_score_and_reports_exact_load_gaps():
    controls = json.loads(Path("docs/benchmarks/nordic-national-controls-2026.json").read_bytes())["windows"]
    assert controls["august"]["status"] == "verified" and controls["august"]["all"]["quarters"] == 672
    october = controls["october"]
    assert october["status"] == "incomplete" and october["all"] is None
    evidence = october["load_evidence"]
    assert evidence["same_values_and_gaps"] and not evidence["alternative"]["used"]
    for zone, start, n in (("BG", "2026-10-24T21:00Z", 6), ("DK1", "2026-10-24T23:00Z", 4),
                           ("DK2", "2026-10-24T23:00Z", 4)):
        hours = pd.date_range(start, periods=n, freq="h")
        assert evidence["missing_hours_utc"][zone] == [h.isoformat() for h in hours]
        assert len(evidence["countries"][zone[:2]]["unresolved_quarters_utc"]) == n*4
