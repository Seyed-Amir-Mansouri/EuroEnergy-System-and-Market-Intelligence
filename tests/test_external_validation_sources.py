import json

import pandas as pd
import pytest

from euroenergy import external_validation_sources as study
from euroenergy.external_validation_plan import ARCHIVE, PIN
from euroenergy.terna import _months


@pytest.mark.parametrize("name, month, day", [("winter_trade", 1, 19), ("summer_trade", 7, 20)])
def test_evaluation_scope(name, month, day):
    clock, tasks, spec = study.border_requests(name)
    assert len(clock) == 672 and _months(clock) == [month]
    assert spec["plan_sha256"] == PIN and not spec["forecast_eligible"]
    assert spec["usage"] == {"A09": "validation_only", "A11": "validation_only"}
    assert set(q["periodStart"] for q in tasks.values()) == {f"2026{month:02}{day}0000"}
    assert set(q["periodEnd"] for q in tasks.values()) == {f"2026{month:02}{day+7}0000"}
    assert sum(k.startswith("A11") for k in tasks) == 34
    assert sum(q.get("contract_MarketAgreement.Type") == "A01" for q in tasks.values()) == 22
    assert "A11-IT-Sicily-to-MT" in tasks and "A09-GR-to-IT-South" not in tasks


def test_retries_preserve_missing_direction_and_net_import_sign(tmp_path, monkeypatch):
    window = "winter_trade"
    clock, tasks, spec = study.border_requests(window)
    root = tmp_path/ARCHIVE/"borders"/window
    folder = root/"capture-01"
    folder.mkdir(parents=True)
    lost = "A11-AL-to-GR"
    files = {k: {"request": q} for k, q in tasks.items()}
    files[lost]["issue"] = "HTTP 599"
    (folder/"source-receipt.json").write_text(json.dumps(dict(spec, files=files)))

    def direction(folder, entry, query, a, b, kind, timeline):
        values = pd.Series(100. if a == "AL" else 10., index=timeline)
        if a == "GR" and b == "AL":
            values.iloc[0] = float("nan")
        return values, entry

    monkeypatch.setattr(study, "checked_direction", direction)
    net, rows = study.observations(tmp_path, window, 1)
    assert net["A11", ("GR", "AL")].isna().all()
    assert rows["documents"][lost]["native_intervals"] == 0
    assert net["A09", ("GR", "AL")].iloc[1:].eq(90.).all()
    folder = root/"capture-02"
    folder.mkdir()
    path = folder/"source-receipt.json"
    path.write_text(json.dumps(dict(spec, files={lost: {"request": tasks[lost]}})))
    net, rows = study.observations(tmp_path, window, 2)
    assert rows["failures"] == {lost: ["HTTP 599"]}
    assert net["A11", ("GR", "AL")].iloc[1:].eq(90.).all()
    assert rows["net_missing_utc"]["A11-GR--AL"] == [[clock[0].isoformat(), clock[1].isoformat()]]
    path.write_text(json.dumps(dict(spec, files=files)))
    with pytest.raises(ValueError, match="retry scope"):
        study.observations(tmp_path, window, 2)
