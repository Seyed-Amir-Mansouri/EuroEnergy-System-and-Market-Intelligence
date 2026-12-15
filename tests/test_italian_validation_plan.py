import json

import pandas as pd
import pytest

from euroenergy.independent_prices import _requests
from euroenergy.italian_validation_plan import PLAN, read_italian_plan


def test_new_validation_requests_are_disjoint_from_sealed_delivery_and_prior_studies():
    study = read_italian_plan()
    assert set(study["windows"]) == {"may", "late_november"}
    assert study["comparison"]["cases"] == ["reference", "geography", "combined"]
    assert study["forecast_eligible"] is False
    for kind, expected in (("prices", 76), ("italian-capacity", 32)):
        requests = list(_requests(study, kind))
        assert len(requests) == expected
        for name, _, query in requests:
            start, end = [pd.to_datetime(query[k], format="%Y%m%d%H%M", utc=True) for k in ("periodStart", "periodEnd")]
            assert start >= pd.Timestamp("2026-05-11T00:00Z")
            assert start == pd.Timestamp(study["windows"][name]["calibration_start"])
            assert end == start+pd.Timedelta(days=14)


def test_changed_validation_selection_fails_closed(tmp_path):
    changed = json.loads(PLAN.read_bytes())
    changed["windows"]["may"]["start"] = "2026-05-25T00:00Z"
    path = tmp_path/"changed.json"
    path.write_text(json.dumps(changed), encoding="utf-8")
    with pytest.raises(ValueError, match="Different benchmark"):
        read_italian_plan(path)
