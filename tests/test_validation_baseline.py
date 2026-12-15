from datetime import datetime, timedelta
import json
from pathlib import Path

import pytest

from scripts import rebuild_validation_baseline as baseline


def test_half_open_windows_reject_overlap_but_allow_adjacent_calibration():
    start = datetime.fromisoformat("2026-07-06T00:00:00Z")
    boundary = datetime.fromisoformat("2026-07-13T02:00:00+02:00")
    end = boundary + baseline.WEEK
    assert not baseline.overlaps(start, boundary, boundary, end)
    assert baseline.overlaps(start, boundary, boundary-timedelta(minutes=15), end)
    with pytest.raises(ValueError, match="clock"):
        baseline.overlaps(start.replace(tzinfo=None), boundary, boundary, end)
    with pytest.raises(ValueError, match="reversed"):
        baseline.overlaps(start, boundary, end, boundary)


@pytest.mark.parametrize("fault", ["calibration", "price", "excess_generation"])
def test_check_boundaries_and_gaps_before_reading_any_dispatch(tmp_path, fault):
    benchmark = json.loads((baseline.BENCH/"european-evidence-2026.json").read_bytes())
    dispatch = json.loads((baseline.BENCH/"european-dispatch-2026.json").read_bytes())
    protection = json.loads((baseline.BENCH/baseline.OUTPUT).read_bytes())["forecast"]
    folder = tmp_path/"market-geography/audited-march-2026"
    folder.mkdir(parents=True)
    file = folder/"comparison.json"
    file.write_text(json.dumps({"dispatch_panel": {"country_fuels": [[str(i), "gas"] for i in range(297)],
                                                   "excluded_realised_proxy_fuels": []}}))
    dispatch["sources"]["march"]["comparison_sha256"] = baseline._sha256(file)
    if fault == "calibration":
        # A replay outside the sealed range is still ineligible if training touches it.
        protection["holdout_start_utc"] = "2026-03-15T00:00:00Z"
        protection["end_exclusive_utc"] = "2026-03-16T00:15:00Z"
        message = "Protected archive"
    elif fault == "price":
        benchmark["windows"]["march"]["errors"]["all"]["price_eur_per_mwh"]["count"] -= 1
        message = "Invalid matched sample"
    else:
        # Gaps may be reported for generation, but extra rows must fail.
        benchmark["windows"]["march"]["errors"]["all"]["generation"]["count"] = 297*672+1
        message = "Invalid matched sample"
    with pytest.raises(ValueError, match=message):
        baseline.windows(tmp_path, benchmark, dispatch, protection)


def test_different_second_build_yields_no_summary(tmp_path, monkeypatch):
    def simulate(command, *, env, check):
        target = Path(command[command.index("--output")+1])
        name = target.stem.split("-")[0]
        source = baseline.BENCH/f"european-{name}-2026.json"
        raw = source.read_bytes().replace(b"\r\n", b"\n")
        target.write_bytes(raw if env["PYTHONHASHSEED"] == "1" else b"{}")

    monkeypatch.setattr(baseline, "windows", lambda *args: {})
    monkeypatch.setattr(baseline.subprocess, "run", simulate)
    target = tmp_path/"build"
    with pytest.raises(ValueError, match="Build 2 differs"):
        baseline.rebuild(target, tmp_path, tmp_path)
    assert not (target/"baseline.json").exists()


def test_versioned_regression_checks_energy_gaps_and_unexpanded_meter_counts():
    report = baseline.verified(baseline.BENCH/"validation-baseline-v1.json",
                               "bbd18c591d115ef8715790d0c3498a59193d08ce5237134a05d8ebf947ce5d8b")
    reference = baseline.verified(baseline.BENCH/baseline.OUTPUT, baseline.FOUNDATION)
    assert report["fresh_evaluation"] is report["forecast_eligible"] is False
    assert [b["python_hash_seed"] for b in report["builds"]] == [1, 2]
    for b in report["builds"]:
        assert b["sha256"] == {k: reference["benchmark_sha256"][f"european-{k}-2026"]
                                for k in baseline.MODULES}
    market = json.loads((baseline.BENCH/"european-evidence-2026.json").read_bytes())
    assert report["development"] == baseline.pooled(market, "development")
    assert report["regression"] == baseline.pooled(market, "independent")
    weeks = [report["windows"][k] for k in report["regression_weeks"]]
    assert sum(w["diagnostic_quarters"] for w in weeks) == 48
    assert sum(w["missing_within_panel"]["all"]["generation"] for w in weeks) == 8975
    meters = report["physical_meters"]["all"]
    assert sum(meters[k]["scores"]["count"] for k in ("IT", "NO", "SE")) == 14784
    assert meters["DK"]["native_minutes"] == 60
    assert [v["count"] for v in meters["DK"]["scores"].values()] == [336, 336]
    market["independent"]["artificial_absorption_mwh"]["joint"] += 1
    with pytest.raises(ValueError, match="Energy imbalance"):
        baseline.pooled(market, "independent")
