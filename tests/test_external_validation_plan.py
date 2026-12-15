import json

import pytest

from euroenergy.external_validation_plan import PLAN, read_external_plan
from euroenergy.independent_prices import _requests
from euroenergy.nordic_panel import audit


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
