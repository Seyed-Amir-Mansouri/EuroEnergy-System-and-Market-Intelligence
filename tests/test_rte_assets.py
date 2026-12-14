import hashlib
import json

import pandas as pd
import pytest

from euroenergy.rte_assets import REGISTER_FIELDS, run_rte_asset_audit


OLD = "17W0000017132051"
NEW = "17W100P100P0279Z"
OTHER = "17W100P100P0315K"


def _registry(path, *changes):
    base = dict.fromkeys(REGISTER_FIELDS, "")
    base.update(codeeicresourceobject=OLD, coderegion="75", regime="En service", nbinstallations=1,
                nominstallation="Fixture installation", postesource="TEST1", codegestionnaire="10XFR-RTE------Q",
                tensionraccordement="225 kV", moderaccordement="DIRECT", codefiliere="STOCK",
                dateraccordement="01/07/2019", puismaxinstallee="3000", puismaxinstalleedischarge="2800",
                energiestockable="10000")
    pd.DataFrame([{**base, **change} for change in changes]).to_csv(path, sep=";", index=False)


def _entry(path, snapshot, available):
    return {"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "snapshot_date": snapshot, "available_at_utc": available, "source_ref": "RTE fixture"}


def test_asset_audit_preserves_ids_capacity_and_cutoffs(tmp_path):
    old, new, sites, aliases = (tmp_path / name for name in ("old.csv", "new.csv", "sites.csv", "codes.csv"))
    _registry(old, {}, {"codeeicresourceobject": OTHER, "coderegion": "94"})
    _registry(new, {"codeeicresourceobject": NEW}, {"codeeicresourceobject": OTHER, "coderegion": "94"})
    sites.write_text("code_poste;nom_poste;fonction;etat;tension;departement\n"
                     "TEST1;Fixture site;Poste de transformation;EN EXPLOITATION;225kV;Fixture\n", encoding="utf-8")
    aliases.write_text(f"previous_eic,current_eic\n{OLD},{NEW}\n", encoding="utf-8")
    config = {
        "registries": [_entry(new, "2026-09-30", "2026-10-13T19:24Z"), _entry(old, "2025-12-31", "2026-03-02T09:53Z")],
        "sites": _entry(sites, "2026-06-16", "2026-06-16T14:08Z"),
        "renumbering": _entry(aliases, "2026-01-30", "2026-03-19T11:00Z"),
    }
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(config), encoding="utf-8")
    output = tmp_path / "audit"
    result = run_rte_asset_audit(manifest, output)
    rows = pd.read_csv(output / "assets.csv")
    assert rows.asset_eic.tolist() == [OLD, OTHER, NEW, OTHER]
    mainland = rows.loc[rows.included_in_mainland_asset_totals]
    assert mainland.bidding_zone_eic.tolist() == ["10YFR-RTE------C"] * 2
    assert mainland.reported_installed_mw.tolist() == [3.0, 3.0]
    assert mainland.storable_mwh.tolist() == [10.0, 10.0]
    assert mainland.site_voltage_check.tolist() == ["same_numeric_voltage"] * 2
    assert result["identifier_comparison"]["operator_notice_pairs"] == {"observed_renumbering": 1}
    assert result["coverage"]["2026-09-30"]["mainland_storage"]["reported_max_discharge_mw"] == 2.8

    new.unlink()
    sites.unlink()
    aliases.unlink()
    as_of = run_rte_asset_audit(manifest, output, as_of="2026-03-15T10:00Z")
    assert as_of["excluded_registry_dates"] == ["2026-09-30"]
    assert as_of["excluded_optional_sources"] == ["sites", "renumbering"]
    assert as_of["coverage"]["2025-12-31"]["mainland_assets"]["matched_reported_installed_mw"] is None
    rows = pd.read_csv(output / "assets.csv")
    assert set(rows.asset_eic) == {OLD, OTHER}
    assert rows.site_match_status.eq("site_catalog_unavailable").all()
    assert pd.read_csv(output / "identifier-renumbering.csv").empty
    assert hashlib.sha256((output / "assets.csv").read_bytes()).hexdigest() == as_of["output_sha256"]["assets.csv"]


def test_asset_audit_reports_ambiguous_eics_and_source_time_conflicts(tmp_path):
    path = tmp_path / "registry.csv"
    _registry(path, {}, {"nominstallation": "Other source asset with same ID"},
              {"codeeicresourceobject": OTHER, "datemiseenservice": "01/01/2027", "puismaxinstallee": "-1"})
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"registries": [_entry(path, "2025-12-31", "2026-03-02T09:53Z")]}), encoding="utf-8")
    output = tmp_path / "audit"
    summary = run_rte_asset_audit(manifest, output)["coverage"]["2025-12-31"]
    assert summary["identity_status"] == {"ambiguous_eic": 2, "individual_eic": 1}
    assert summary["operating_record_status"] == {"in_service": 2, "snapshot_date_conflict": 1}
    assert summary["rows_with_invalid_capacity_fields"] == 1
    assert summary["mainland_assets"]["assets"] == 0

    path.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="checksum mismatch"):
        run_rte_asset_audit(manifest, output)
