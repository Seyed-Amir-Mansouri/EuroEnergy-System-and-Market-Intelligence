import json
from datetime import date

import pandas as pd
import pytest

from euroenergy import de_lu_release as policy
from euroenergy.forecast_benchmark import ACTUAL, STRUCTURAL, run_forecast_benchmark
from euroenergy.forecast_preflight import run_forecast_preflight
from euroenergy.sources import _sha256


def _keys():
    days = policy.CALENDAR.tz_convert(policy.ZONE).tz_localize(None).normalize()
    gate = (days - pd.Timedelta(hours=12)).tz_localize(policy.ZONE).tz_convert("UTC")
    return pd.DataFrame({"utc_start": policy.CALENDAR, "area": policy.AREA, "auction_close_utc": gate,
                         "as_of_utc": gate - pd.Timedelta(hours=1)})


def _prices():
    days = policy.PRICES.tz_convert(policy.ZONE).tz_localize(None).normalize()
    stamp = (days - pd.Timedelta(hours=11)).tz_localize(policy.ZONE).tz_convert("UTC")
    return pd.DataFrame({"utc_start": policy.PRICES, "area": policy.AREA, "published_at_utc": stamp,
                         "available_at_utc": stamp, "revision_id": "v1", "source_ref": "fixture",
                         "native_minutes": 15, ACTUAL: 40.})


def test_release_clock_validates_certification_and_every_period():
    keys = _keys()
    assert len(keys) == 12476
    proof = {"closures": {"basis": "certified_noon_exceptions", "exceptions": {"2026-04-28": "2026-04-27T10:20Z"},
                          "noon_confirmed_on_all_other_days": True}}
    with pytest.raises(ValueError, match="disagrees"):
        policy.verify_clock(keys, proof)
    mask = keys.utc_start.dt.tz_convert(policy.ZONE).dt.date == date(2026, 4, 28)
    keys.loc[mask, "auction_close_utc"] += pd.Timedelta(minutes=20)
    policy.verify_clock(keys, proof)
    proof["closures"]["noon_confirmed_on_all_other_days"] = False
    with pytest.raises(ValueError, match="explicitly"):
        policy.verify_clock(keys, proof)
    proof = {"closures": {"basis": "actual_closure_log"}}
    policy.verify_clock(keys, proof)
    with pytest.raises(ValueError, match="12,476"):
        policy.verify_clock(keys.iloc[1:], proof)
    with pytest.raises(ValueError, match="cutoff"):
        policy.verify_clock(keys.assign(as_of_utc=keys.as_of_utc + pd.Timedelta(minutes=1)), proof)


def test_native_lag_prefix_and_publication_evidence():
    keys, prices = _keys(), _prices()
    assert len(prices) == 13148
    policy.verify_publications(prices, keys)
    with pytest.raises(ValueError, match="25–31"):
        policy.verify_publications(prices.iloc[1:], keys)
    with pytest.raises(ValueError, match="snapshots"):
        policy.verify_publications(prices.assign(availability_basis="documented_capture"), keys)
    with pytest.raises(ValueError, match="sequence"):
        policy.verify_publications(prices.assign(source_sequence=2), keys)
    prices.at[0, "native_minutes"] = 60
    with pytest.raises(ValueError, match="native"):
        policy.verify_publications(prices, keys)
    prices.at[0, "native_minutes"] = 15
    with pytest.raises(ValueError, match="identifiers"):
        policy.verify_publications(pd.concat([prices, prices.iloc[[0]]], ignore_index=True), keys)
    prices.at[680, "published_at_utc"] -= pd.Timedelta(hours=3)
    with pytest.raises(ValueError, match="timing"):
        policy.verify_publications(prices, keys)


def test_operator_documents_bind_the_exact_normalized_inputs(tmp_path):
    doc, calendar, actual = (tmp_path / name for name in ("source", "calendar", "prices"))
    for path in (doc, calendar, actual):
        path.write_text(path.name)
    documents = [{"file": "source", "issuer": "test", "reference": "fixture", "sha256": _sha256(doc)}]
    proof = {"schema_version": 1, "area": "DE-LU", "market": "SDAC", "last_delivery": "2026-05-10",
             "purpose": "synthetic_rehearsal",
             "closures": {"basis": "actual_closure_log", "first_delivery": "2026-01-01",
                          "documents": documents, "calendar_sha256": _sha256(calendar)},
             "prices": {"basis": "original_and_all_revisions", "first_delivery": "2025-12-25",
                        "documents": documents, "revisions_sha256": _sha256(actual)}}
    index = tmp_path / "verified.json"
    index.write_text(json.dumps(proof))
    _, binding = policy.verify_evidence(index, calendar, actual)
    assert binding["operator_evidence_sha256"] == _sha256(index)
    for path in (doc, calendar, actual):
        path.write_text("changed")
        with pytest.raises(ValueError, match="changed|altered"):
            policy.verify_evidence(index, calendar, actual)
        path.write_text(path.name)
    proof["prices"]["basis"] = "documented_snapshot"
    index.write_text(json.dumps(proof))
    with pytest.raises(ValueError, match="original publication"):
        policy.verify_evidence(index, calendar, actual)


def test_release_preflight_and_direct_benchmark_leave_unverified_prices_unread(tmp_path, monkeypatch):
    actual = tmp_path / "prices.csv"
    evaluation = tmp_path / "evaluation.csv"
    actual.write_text("sealed")
    evaluation.write_text("sealed")
    monkeypatch.setattr("euroenergy.forecast_preflight._read_csv", lambda *a: pytest.fail("Opened revisions"))
    monkeypatch.setattr("euroenergy.forecast_preflight._read_evaluation_prices",
                        lambda *a, **k: pytest.fail("Opened evaluation"))
    report = run_forecast_preflight(
        tmp_path / "missing", actual, tmp_path / "report.json", policy.TRAIN, policy.END,
        area=policy.AREA, min_lead_minutes=60, selection_start=policy.SELECT, holdout_start=policy.HOLDOUT,
        feature_archive=tmp_path / "features", evaluation_path=evaluation,
    )
    assert report["ready"] is False and report["evaluation_price_intervals"] is None
    assert any("operator evidence" in problem for problem in report["issues"])
    forecasts = tmp_path / "forecasts.csv"
    _keys().iloc[-1:].assign(**{STRUCTURAL: 50, "demand_mw": 100}).to_csv(forecasts, index=False)
    with pytest.raises(ValueError, match="passing evaluation preflight"):
        run_forecast_benchmark(forecasts, actual, tmp_path / "result", policy.HOLDOUT, policy.END,
                               evaluation_path=evaluation)
    assert not (tmp_path / "result").exists()


def test_release_compares_generated_sources_and_forecast_hash(tmp_path):
    output = tmp_path / "forecasts.csv"
    output.write_text("fixture")
    sources = [{"start": "a", "end_exclusive": "b", "as_of_utc": "c", "auction_close_utc": "d",
                "source_sha256": {"market.json": "structure"}}]
    info = {"study": "pre_auction_forecast_archive", "calendar_sha256": "a",
            "output_sha256": {"forecasts.csv": _sha256(output)}, "daily": [dict(sources[0], market_areas=["DE-LU"])]}
    (tmp_path / "forecast_archive.json").write_text(json.dumps(info))
    binding = {"calendar_sha256": "a"}
    policy.verify_forecasts(output, sources, binding)
    assert binding["forecasts_sha256"] == _sha256(output)
    with pytest.raises(ValueError, match="differs"):
        policy.verify_forecasts(output, [dict(sources[0], source_sha256={})], binding)
    output.write_text("changed")
    with pytest.raises(ValueError, match="differs"):
        policy.verify_forecasts(output, sources, binding)


def test_sealed_benchmark_checks_all_input_hashes_before_reading_evaluation(tmp_path):
    files = ("forecasts", "features", "actual_revisions", "evaluation")
    for name in files:
        (tmp_path / name).write_text(name)
    hashes = {name+"_sha256": _sha256(tmp_path / name) for name in files}
    data = {"study": "forecast_archive_preflight", "ready": True, "issues": [], "area": policy.AREA,
            "start_utc": policy.TRAIN.isoformat(), "end_exclusive_utc": policy.END.isoformat(),
            "minimum_lead_minutes": 60, "calendar_intervals": 12476, "observed_price_intervals": 12476,
            "evaluation_price_intervals": 12476, "expected_intervals": 12476,
            "pre_holdout_model_selection": {"selection_start_utc": policy.SELECT.isoformat(),
                                           "holdout_start_utc": policy.HOLDOUT.isoformat()},
            "release_evidence": {**hashes, "schema_version": 1, "price_intervals_with_prefix": 13148,
                                 "purpose": "synthetic_rehearsal", "closure_basis": "actual_closure_log",
                                 "price_basis": "original_and_all_revisions", "operator_evidence_sha256": "receipt"}}
    path = tmp_path / "check.json"
    path.write_text(json.dumps(data))
    args = (path, tmp_path / "forecasts", tmp_path / "actual_revisions", tmp_path / "features", tmp_path / "evaluation")
    options = dict(training=policy.TRAIN, selection=policy.SELECT, start=policy.HOLDOUT, end=policy.END,
                   area=policy.AREA, lead=60, zone=policy.ZONE, weather=policy.WEATHER, analog=True, boosted=False,
                   blend=False, holidays={date.fromisoformat(d) for d in policy.HOLIDAYS})
    assert policy.require_release(*args, **options) == "synthetic_rehearsal"
    with pytest.raises(ValueError, match="frozen"):
        policy.require_release(*args, **dict(options, lead=10))
    for name in files:
        (tmp_path / name).write_text("changed")
        with pytest.raises(ValueError, match=f"{name} differs"):
            policy.require_release(*args, **options)
        (tmp_path / name).write_text(name)
    data["evaluation_price_intervals"] = None
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="full DE-LU"):
        policy.require_release(*args, **options)
