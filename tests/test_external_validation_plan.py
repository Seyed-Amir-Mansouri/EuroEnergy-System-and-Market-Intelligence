import json

import pandas as pd
import pytest

from euroenergy.external_validation_plan import PLAN, PIN, STUDY, external_inputs, inventory, read_external_plan
from euroenergy.independent_panel import select_panel
from euroenergy.independent_prices import _requests
from euroenergy.nordic_panel import audit
from euroenergy.nordic_replay import _reference_study
from scripts.prepare_independent_geography import _design
from scripts.run_independent_replay import _study, settings


def test_frozen_market_request_scope():
    plan = read_external_plan()
    prices, limits = (list(_requests(plan, kind)) for kind in ("prices", "italian-capacity"))
    assert not plan["forecast_eligible"] and set(plan["cases"]) == {"joint", "national-eur"}
    assert (len(prices), len(limits)) == (76, 32)
    assert {(w, q["periodStart"], q["periodEnd"]) for w, _, q in prices+limits} == {
        ("winter_trade", "202601120000", "202601260000"), ("summer_trade", "202607130000", "202607270000")}


def test_reject_replacement_window_and_combined_requests(tmp_path):
    changed = json.loads(PLAN.read_bytes())
    changed["windows"]["winter_trade"]["start"] = "2026-04-13T00:00Z"
    path = tmp_path/"plan.json"
    path.write_text(json.dumps(changed))
    with pytest.raises(ValueError):
        read_external_plan(path)
    with pytest.raises(ValueError):
        audit(tmp_path, external=True, italian=True, acquire=True)


def test_external_study_controls_bind_exact_windows_and_panel_hashes(tmp_path, monkeypatch):
    monkeypatch.setattr("euroenergy.external_validation_plan.norwegian_archive",
                        lambda geo, base, name: (base/"checked", []))
    plan, _, pin = external_inputs()
    assert pin == PIN and _design(False, False, external=True)[2] == PIN
    with pytest.raises(ValueError, match="only one"):
        _design(False, True, external=True)
    for name in ("winter_trade", "summer_trade"):
        selected, plan_path, path, geography = _study(name)
        assert (selected, plan_path, geography) == (plan, PLAN, STUDY)
        assert path.name == name+".json"
        clock, digest = _reference_study(name)
        window = plan["windows"][name]
        assert digest == PIN and len(clock) == 672
        full = pd.date_range(window["calibration_start"], window["end_exclusive"], freq="15min", inclusive="left")
        assert select_panel(full, clock[0])[0] == name and full[672:].equals(clock)
        with pytest.raises(ValueError, match="exact"):
            select_panel(full[1:], clock[0])
        wrong = tmp_path/path.name
        wrong.write_text("{}")
        with pytest.raises(ValueError, match="inventory"):
            inventory(name, wrong)
        opts = settings(tmp_path, name, "joint")
        assert opts["zonal_archive"] == tmp_path/"raw/nordic-independent"/name/"checked"
        assert opts["zone_registry"] == tmp_path/"local"/STUDY/name/"NO.json"
        assert "zone_registry" not in settings(tmp_path, name, "national-eur")
        with pytest.raises(ValueError, match="Unspecified"):
            settings(tmp_path, name, "sweden-italy")
