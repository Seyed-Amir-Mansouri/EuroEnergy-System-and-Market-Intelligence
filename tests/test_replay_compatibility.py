import json

import pytest

from euroenergy.sources import _sha256
from scripts.audit_replay_compatibility import scenario


def test_scenario_recheck_binds_all_three_sources_to_a_matching_prior_audit(tmp_path):
    record = {
        "quarters": 844224, "areas": 120, "storage_units": 141, "committed_windows": 8794,
        "end_exclusive": "2050-12-31T23:00Z", "demand_response_budgets": {"weighted": {"checked_offer_days": 10}},
    }
    for key, file in (("configuration", "continuous-inputs/scenario.json"),
                      ("archive", "continuous-2026-2050-resumed/scenario_windows.zip"),
                      ("index", "continuous-2026-2050-resumed/window_index.csv")):
        path = tmp_path / file
        path.parent.mkdir(exist_ok=True)
        path.write_text(key)
        record[key + "_sha256"] = _sha256(path)
    original = tmp_path / "continuous-2026-2050-final-verification/scenario-audit.json"
    original.parent.mkdir()
    original.write_text(json.dumps(record))
    fresh = tmp_path / "verified.json"
    fresh.write_text(json.dumps(record))
    assert scenario(tmp_path, fresh)["weighted_offer_days"] == 10
    path.write_text("changed")
    with pytest.raises(ValueError, match="no longer matches"):
        scenario(tmp_path, fresh)
    fresh.write_text(json.dumps({**record, "quarters": 844223}))
    with pytest.raises(ValueError, match="different continuous"):
        scenario(tmp_path, fresh)
