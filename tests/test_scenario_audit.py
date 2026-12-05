import json
from io import BytesIO
from zipfile import ZipFile

import numpy as np
import pytest

from euroenergy.__main__ import main
from euroenergy.scenario_audit import audit_scenario_archive
from euroenergy.scenario_run import ARCHIVE_NAME, run_chronological_scenario


def _archive(tmp_path, *, dated):
    start = "2035-01-01T00:00Z"
    profile = {
        "demand_mw": {"zone": 3.0}, "available_mw": {"gas": 1.0}, "offer_eur_per_mwh": {"gas": 20.0},
        "lower_mw": {}, "upper_mw": {}, "inflow_mw": {"battery": 0.0},
    }
    if dated:
        profile.update(charge_limit_mw={"battery": 2.0}, discharge_limit_mw={"battery": 4.0},
                       minimum_energy_mwh={"battery": 0.0}, maximum_energy_mwh={"battery": 2.0})
    configuration = {
        "name": "single zone archive", "basis": "Illustrative storage supply",
        "market": {"available_at_utc": start, "areas": ["zone"], "offers": {"gas": "zone"}, "corridors": {}},
        "technology": {"gas": "Gas"},
        "storage": {"battery": {"area": "zone", "kind": "battery", "charge_mw": 2.0, "discharge_mw": 4.0,
                                "energy_mwh": 2.0, "initial_mwh": 2.0, "charge_efficiency": 1.0,
                                "discharge_efficiency": 1.0, "retained_value_eur_per_mwh": 0.0}},
        "profiles": {"normal": profile}, "phases": [{"from_utc": start, "profiles_by_month": ["normal"] * 12}],
        "variants": {"half-power": {"storage_factors": {"battery": {"discharge_mw": 0.5}}}},
    }
    inputs = tmp_path / "inputs.json"
    inputs.write_text(json.dumps(configuration), encoding="utf-8")
    archive = tmp_path / "archive"
    run_chronological_scenario(inputs, archive, start, "2035-01-01T01:00Z", variants=("half-power",), compact=True)
    return archive, inputs


@pytest.mark.parametrize("dated", [False, True])
def test_scenario_audit_reproduces_compact_market_and_storage_totals(tmp_path, dated):
    archive, inputs = _archive(tmp_path, dated=dated)
    output = tmp_path / "checks" / "audit.json"

    report = audit_scenario_archive(archive, inputs, output)

    assert report == json.loads(output.read_text(encoding="utf-8"))
    assert report["quarters"] == 4
    assert report["storage_units"] == 1
    assert report["market_unserved_mwh"] == pytest.approx(0.0)
    assert report["max_storage_power_bound_difference_mw"] <= 1e-8
    assert report["max_storage_balance_residual_mwh"] <= 1e-8


def test_scenario_audit_cli_rejects_a_dated_power_violation_with_balanced_energy(tmp_path, monkeypatch, capsys):
    archive, inputs = _archive(tmp_path, dated=True)
    archive_file = archive / ARCHIVE_NAME
    member = "windows/1.npz"
    with ZipFile(archive_file) as file:
        with np.load(BytesIO(file.read(member)), allow_pickle=False) as payload:
            data = dict(payload)
    assert (data["discharge"] > 1.0).any()
    data["discharge_limit_mw"] = np.full_like(data["discharge_limit_mw"], 1.0)
    tampered = BytesIO()
    np.savez(tampered, **data)
    with ZipFile(archive_file, "w") as file:
        file.writestr(member, tampered.getvalue())
    output = tmp_path / "audit.json"
    monkeypatch.setattr("sys.argv", ["euroenergy", "scenario-audit", "--scenario-dir", str(archive),
                                     "--inputs", str(inputs), "--output", str(output)])

    with pytest.raises(SystemExit) as failure:
        main()

    assert failure.value.code == 1
    assert "storage power bound" in capsys.readouterr().err
    assert not output.exists()
