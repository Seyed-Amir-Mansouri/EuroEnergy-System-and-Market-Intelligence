"""Keep Nordic market inputs, post-clearing positions and physical measurements distinct."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from euroenergy import nordic_archive as jao
from euroenergy.jao_evidence import FIELDS, _missing, _scope
from euroenergy.jao_inventory import meter_comparison
from euroenergy.nordic_domain import BORDERS, COORDS, REAL
from euroenergy.nordic_plan import read_nordic_plan
from euroenergy.source_contract import source, summarize


def observation(kind, window="october"):
    name, query = next(jao.batches(kind, window=window))
    values = _scope(window, kind, name, query)
    n = values["native_intervals"]
    rows = n * (len(COORDS) if kind == "positions" else 2 * len(BORDERS))
    return source(FIELDS[kind], "JAO/" + kind, query["usage"], REAL, "b"*64, query["licence"], **values,
                  product=kind, receipt_sha256="a"*64, last_modified_utc="2026-10-28T00:00Z",
                  retrieved_utc="2026-12-01T10:00Z", published_rows=rows, usable_rows=rows,
                  unavailable_projections=[])


def test_jao_coordinates_and_post_clearing_inputs_are_restricted():
    rows = [observation(k) for k in jao.PRODUCTS]
    assert summarize(rows)["records"] == 4
    price = observation("positions")
    for changes in ({"usage": "historical_market_domain"}, {"window": "august"}, {"plan_sha256": None},
                    {"forecast_eligible": True}, {"coordinate_system": list(REAL)}, {"areas": list(COORDS)},
                    {"coefficient_unit": "MW"}, {"published_rows": price["published_rows"] - 1},
                    {"last_modified_utc": "2026-12-01T10:01Z"}, {"selection": {"NonRedundant": True}},
                    {"native_intervals": price["native_intervals"] * 4}):
        with pytest.raises(ValueError):
            summarize([price | changes])
    with pytest.raises(ValueError, match="Duplicate"):
        summarize([price, price])
    with pytest.raises(ValueError):
        summarize([observation("monitor") | {"usage": "validation_only"}])


def test_out_projection_omits_both_directions_and_splits_at_batch_boundaries():
    row = observation("outcome")
    first = pd.Timestamp(row["delivery_start_utc"])
    end = pd.Timestamp(row["delivery_end_exclusive_utc"])
    gap = {"border": "NO2--NO5", "start": (end-pd.Timedelta(hours=1)).isoformat(),
           "end_exclusive": (end+pd.Timedelta(minutes=30)).isoformat()}
    missing = _missing([gap], first, end)
    assert missing == [{**gap, "end_exclusive": end.isoformat()}]
    assert _missing([gap], end, end+pd.Timedelta(hours=6)) == [{**gap, "start": end.isoformat()}]
    assert _missing([gap], first, end-pd.Timedelta(hours=1)) == []
    partial = dict(row, unavailable_projections=missing, usable_rows=row["published_rows"] - 8)
    assert summarize([partial])["records"] == 1
    for changes in ({"usable_rows": row["published_rows"]}, {"unavailable_projections": [gap]},
                    {"unavailable_projections": missing*2}, {"unavailable_projections": []}):
        with pytest.raises(ValueError):
            summarize([partial | changes])
    with pytest.raises(ValueError):
        summarize([dict(observation("domain"), unavailable_projections=missing)])


def test_reporting_distinguishes_projection_loss_from_missing_meter_and_keeps_native_hours():
    clock = jao.study_clock("october")[:8]
    links = read_nordic_plan()["validation"]["meter_quarters_utc"]
    observations = pd.DataFrame(0., index=clock, columns=links)
    belt = pd.DataFrame(0., index=clock[::4], columns=["west_mw", "east_mw"])
    projections = pd.DataFrame(0., index=clock, columns=BORDERS)
    observations.loc[clock[:2], "NO2--NO5"] = np.nan
    projections.loc[clock[1:4], "NO2--NO5"] = np.nan
    projections["SE3--SE3_SWL"] = 100.
    projections["NO2--NO2_NK"] = 25.
    result = meter_comparison(observations, belt, projections, clock)
    assert result["missing_meter"] == 2 and result["missing_projection"] == 3 and result["both_missing"] == 1
    assert result["cuts"]["NO2--NO5"]["count"] == 4
    assert result["quarterly"]["count"] == len(links)*8 - 4
    assert result["cuts"]["SE3--SE4"]["mae"] == 100.
    assert result["cuts"]["DE-LU--NO2"]["bias"] == -25.
    assert result["great_belt"]["west_mw"]["count"] == 2
    projections.loc[clock[0], "DK1--DK1_SB"] = np.nan
    with pytest.raises(ValueError, match="physical comparisons"):
        meter_comparison(observations, belt, projections, clock)


def test_three_week_report_reconciles_every_native_batch_and_measured_cut():
    def report(name):
        return json.loads((Path("docs/benchmarks") / (name + ".json")).read_bytes())

    before = report("source-inventory-nordic-2026")
    result = report("source-inventory-jao-2026")
    extra = result["extension"]
    assert extra["preceding_records_sha256"] == before["records_sha256"]
    assert before["records"] == result["unchanged_records"] == 8119
    assert result["records"] == before["records"] + extra["additional"]["records"] == 8497
    assert result["forecast_eligible_records"] == 0
    for k in ("entsoe", "gfs_receipts_sha256", "planning_files_sha256"):
        assert result[k] == before[k]
    march = report("march-2026-nordic-domain")
    august = report("august-2026-nordic-replay")
    independent = report("nordic-independent-jao-2026")["windows"]
    for window, n, comparisons in (("march", 79228, 7836), ("august", 81520, 8064), ("october", 71092, 7524)):
        study = extra["windows"][window]
        checks = study["published_position_check"]
        meters = study["published_vs_meter_mw"]
        products = study["products"]
        assert study["records"]["records"] == sum(p["batches"] for p in products.values()) == 126
        assert all(p["native_quarters"] == 672 for p in products.values())
        assert products["positions"]["usable_rows"] == 672*len(COORDS)
        assert products["domain"]["usable_rows"] == checks["checked_constraints"] == n
        assert products["monitor"] == products["outcome"]
        assert checks["checked_directional_flows"] == products["outcome"]["usable_rows"]
        assert products["outcome"]["published_rows"] == 2*672*len(BORDERS)
        assert max(checks["max_flow_residual_mw"], checks["max_margin_excess_mw"]) < 1e-4
        assert meters["quarterly"]["count"] == sum(c["count"] for c in meters["cuts"].values()) == comparisons
        for key, power in (("bias", 1), ("mae", 1), ("rmse", 2)):
            weighted = sum(c["count"] * c[key]**power for c in meters["cuts"].values())
            assert weighted / comparisons == pytest.approx(meters["quarterly"][key]**power, abs=1e-8)
        assert all(e["count"] == 168 for e in meters["great_belt"].values())
        if window != "march":
            assert study["unavailable_projections"] == independent[window]["unavailable_projections"]
            assert checks["checked_directional_flows"] == 2 * independent[window]["projectable_border_quarters"]
        if window == "march":
            assert meters["quarterly"] == march["meter_comparison_mw"]["jao_published"]["quarterly"]
            assert meters["missing_meter"] == 228
        elif window == "august":
            assert meters["quarterly"] == august["jao_meter_comparison_mw"]["quarterly"]
        else:
            assert meters["missing_projection"] == 540 and meters["missing_meter"] == 0
            assert meters["cuts"]["NO2--NO5"]["count"] == 132
