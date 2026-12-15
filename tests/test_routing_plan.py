"""Lock independent dates, boundaries, market cases and comparator identities."""

import json
from pathlib import Path

import pandas as pd
import pytest

from euroenergy.independent_prices import _requests
from euroenergy.nordic_plan import _validate_windows
from euroenergy.routing_plan import PLAN, read_routing_plan


def test_frozen_routing_uses_two_unseen_nonoverlapping_weeks_and_original_controls(tmp_path):
    study = read_routing_plan()
    assert list(study["cases"]) == ["national-eur", "joint"]
    assert study["cases"]["joint"]["splits"] == ["NO", "SE", "DK", "IT"]
    assert len(study["observed_zones"]) == 38 and len(study["commercial_corridors"]) == 27
    assert len(study["internal_spreads"]) == 17 and len(study["validation"]["borders"]) == 7
    assert study["forecast_eligible"] is False
    for name, date in (("june", "2026-06-08"), ("september", "2026-09-14")):
        w = study["windows"][name]
        a, t, b = [pd.Timestamp(w[k]) for k in ("calibration_start", "start", "end_exclusive")]
        assert t == pd.Timestamp(date, tz="UTC") and b-t == t-a == pd.Timedelta(days=7)
        docs = [q for n, z, q in _requests(study) if name == n]
        assert len(docs) == 38
        assert all(q["periodStart"] == a.strftime("%Y%m%d%H%M") and
                   q["periodEnd"] == b.strftime("%Y%m%d%H%M") for q in docs)
    altered = json.loads(Path(PLAN).read_bytes())
    altered["windows"]["june"]["calibration_start"] = "2026-05-04T00:00Z"
    path = tmp_path / "altered.json"
    path.write_text(json.dumps(altered), encoding="utf-8")
    with pytest.raises(ValueError, match="frozen"):
        read_routing_plan(path)
    with pytest.raises(ValueError, match="DE-LU"):
        _validate_windows(altered, {"windows": {}})
