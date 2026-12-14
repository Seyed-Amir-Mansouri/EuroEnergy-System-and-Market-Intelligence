import csv
import hashlib
import json
from zipfile import ZipFile

import pandas as pd
import pytest

from euroenergy.german_plant_sites import REGISTRY_FIELDS, run_german_plant_site_audit
from euroenergy.grid import Grid
from euroenergy.sources import GRID_FILES


def _entry(path, date, available):
    return {"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "snapshot_date": date,
            "available_at_utc": available, "source_ref": "generation site fixture"}


def test_german_audit_reports_geographic_ambiguity_and_exact_id_checks(tmp_path, monkeypatch):
    buses = pd.DataFrame(
        {"country": ["DE", "DE", "DE", "DE", "DE", "FR"], "is_ac": [True] * 6,
         "voltage": [380, 220, 380, 380, 110, 380], "x": [10, 10, 10.05, 10.049, 10.049, 10.049],
         "y": [51] * 6},
        index=["west-380", "west-220", "east", "isolated", "low-voltage", "other-country"],
    )
    branches = pd.DataFrame({"bus0": ["west-380", "east", "other-country"], "bus1": ["west-220", "low-voltage", "west-380"]})
    for file in GRID_FILES:
        (tmp_path / file).write_text(file, encoding="utf-8")
    monkeypatch.setattr("euroenergy.german_plant_sites.load_grid", lambda _: Grid(buses, branches, {}))

    ids = [f"SEE{n:012d}" for n in range(6)]
    eic = "11WD2BR15000116G"
    register = tmp_path / "list.csv"
    with register.open("w", newline="", encoding="cp1252") as stream:
        writer = csv.writer(stream, delimiter=";")
        writer.writerow(["Stand der Kraftwerksliste"])
        writer.writerow(REGISTRY_FIELDS)
        for unit in ids:
            voltage = "Hochspannung" if unit == ids[-1] else "Hoechstspannung"
            writer.writerow([unit, "Fixture", "Deutschland", "InBetrieb", "100,5", voltage, "Fixture grid"])

    def plant(unit, lon, *, code=None):
        return {"code": "site", "coordinates": [51, lon], "blocks": [{"id": unit, "blockCode": code}]}

    smard = tmp_path / "smard.json"
    smard.write_text(json.dumps({"plants": [
        plant(ids[0], 10.001), plant(ids[1], 10.025), plant(ids[2], 10.049, code=eic),
        plant(ids[3], 10.01), plant(ids[3], 10.11), plant(ids[5], 10.05),
    ]}), encoding="utf-8")
    jrc = tmp_path / "jrc.zip"
    with ZipFile(jrc, "w") as archive:
        archive.writestr("JRC_OPEN_UNITS.csv", f"eic_g,country,lon,lat\n{eic},Germany,10.051,51\n")
    config = {
        "bnetza": _entry(register, "2026-11-05", "2026-11-06T15:00Z"),
        "smard": _entry(smard, "2026-11-25", "2026-11-25T18:00Z"),
        "jrc": _entry(jrc, "2019-12-13", "2026-12-14T02:25Z"),
    }
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(config), encoding="utf-8")
    output = tmp_path / "audit"
    report = run_german_plant_site_audit(tmp_path, manifest, output)
    assert report["german_operating_transmission_units"] == 5
    assert report["coordinate_crosscheck"]["same_single_bus_candidate"] == 1
    rows = pd.read_csv(output / "plant_site_candidates.csv").set_index("mastr_id")
    assert rows.loc[ids[0], "candidate_status"] == "site_has_multiple_buses"
    assert rows.loc[ids[1], "candidate_status"] == "competing_sites"
    assert rows.loc[ids[2], "candidate_status"] == "single_bus_candidate"
    assert rows.loc[ids[2], "candidate_bus_ids"] == "east"
    assert rows.loc[ids[3], "candidate_status"] == "ambiguous_smard_identifier"
    assert rows.loc[ids[4], "candidate_status"] == "no_exact_smard_identifier"
    assert rows.loc[ids[5], "candidate_status"] == "outside_single_transmission_voltage_class"

    jrc.unlink()
    report = run_german_plant_site_audit(tmp_path, manifest, output, as_of="2026-11-30T00:00Z")
    assert report["excluded_sources"] == ["jrc"]
    assert report["coordinate_crosscheck"] is None
    with pytest.raises(ValueError, match="unavailable at the requested cutoff"):
        run_german_plant_site_audit(tmp_path, manifest, output, as_of="2026-11-20T00:00Z")
