import hashlib
import json

import pandas as pd
import pytest

from euroenergy.rte_assets import REGISTER_FIELDS
from euroenergy.rte_connections import DATES, _voltage, compare, run
from euroenergy.rte_lines import CATALOG, KINDS, SNAPSHOT, _table, terminal_voltages


def _line(kind="aeriennes", **changes):
    label, name = KINDS[kind]
    base = {"code_ligne": "ALPHAL31BRAVO", "etat": "EN EXPLOITATION", "tension": "63kV",
            "type_ouvrage": label, "nombre_circuit": "1", name: "LIAISON 63kV N0 1 ALPHA - BRAVO",
            **{f"identification_{i}": "" for i in range(2, 6)}}
    return {**base, **changes}


def _sites():
    return pd.DataFrame({
        "declared_site_code": ["ALPHA", "BRAVO", "OTHER", "PLANS"],
        "catalog_site_name": ["Alpha", "Bravô", "Other", "Plans"],
        "catalog_site_state": ["EN EXPLOITATION"] * 3 + ["ACCORD ADMINISTRATIF"],
    }, dtype="string")


def _lines(*rows):
    data = pd.DataFrame(rows).to_csv(sep=";", index=False).encode()
    return {"aeriennes": _table(data, "aeriennes", len(rows))}


def test_line_candidates_keep_only_unambiguous_operating_evidence():
    rows = _lines(
        _line(), _line(), _line(etat="ACCORD ADMINISTRATIF", code_ligne="ALPHAL32BRAVO"),
        _line(nombre_circuit="2", code_ligne="ALPHAL33BRAVO"),
        _line(identification_2="ALPHAL35BRAVO", code_ligne="ALPHAL34BRAVO"),
        _line(code_ligne="ALPHAL31PLANS"), _line(code_ligne="ALPHAL31XXXXX"),
        _line(nom_ligne="LIAISON 90kV ALPHA-BRAVO", code_ligne="ALPHAL41BRAVO"),
        _line(code_ligne="ALPHAL31ALPHA"), _line(code_ligne="ALPHAL31OTHER"),
        _line(code_ligne="OTHERL31BRAVO"), _line(code_ligne="OTHERL31BRAVO", tension="90kV"),
        _line(tension="HORS TENSION"),
    )
    sites = _sites()
    codes, named, stats = terminal_voltages(rows, sites)
    assert stats["conflicting_numeric_ids"] == 1
    assert stats["eligible_segments"] == 3
    assert codes["BRAVO", 63] == named["BRAVO", 63] == {"ALPHAL31BRAVO"}
    assert ("OTHER", 63) in codes and ("OTHER", 63) not in named
    assert len(codes) == 3
    sites.loc[2, "catalog_site_name"] = "Bravo"
    assert ("BRAVO", 63) not in terminal_voltages(rows, sites)[1]
    sites.loc[2, "declared_site_code"] = "BRAVO"
    sites.loc[2, "catalog_site_name"] = "Other"
    assert not terminal_voltages(rows, sites)[0]


def test_catalog_maximum_is_a_bound_and_a_line_never_overrides_it():
    codes, named, _ = terminal_voltages(_lines(_line()), _sites())
    rows = pd.DataFrame({
        "declared_site_code": ["ALPHA"] * 7,
        "catalog_site_voltage": ["63kV", "225kV", "45kV", "HTA", "225kV", "225kV", "225kV"],
        "declared_connection_voltage": ["63 kV"] * 6 + ["90 kV"],
        "catalog_site_state": ["EN EXPLOITATION"] * 4 + ["ACCORD ADMINISTRATIF"] + ["EN EXPLOITATION"] * 2,
        "catalog_site_type": ["Poste de transformation"] * 7,
        "site_match_status": ["exact_site_code"] * 5 + ["ambiguous_site_code", "exact_site_code"],
    }, dtype="string")
    checked = _voltage(rows, codes, named)
    assert checked.voltage_evidence.tolist() == [
        "at_site_maximum", "below_maximum_code_and_name", "above_site_maximum", "not_comparable",
        "site_not_operating_transformer", "site_unresolved", "below_maximum_unconfirmed",
    ]
    assert checked.name_checked_line_count.tolist() == [1, 1, 1, 1, 0, 0, 0]
    assert _voltage(rows, codes, {}).voltage_evidence.iloc[1] == "below_maximum_code_only"
    assert checked.declared_connection_voltage.equals(rows.declared_connection_voltage)


def _entry(path, date, url):
    return {"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "snapshot_date": date, "source_ref": url, "available_at_utc": "2026-12-01T10:00Z"}


def _archive(root):
    root.mkdir()
    folder = root / f"lines-{SNAPSHOT}"
    folder.mkdir()
    entries = {}
    for kind in KINDS:
        key = f"lignes-{kind}-rte-nv"
        metadata = folder / f"{kind}.json"
        metadata.write_text(json.dumps({
            "dataset_id": key,
            "metas": {"default": {"publisher": "RTE", "title": "16 juin 2026", "data_processed": SNAPSHOT,
                                  "records_count": 1, "license": "Fixture"}},
        }))
        records = folder / f"{kind}.csv"
        pd.DataFrame([_line(kind)]).to_csv(records, sep=";", index=False)
        entries[kind + "_metadata"] = _entry(metadata, SNAPSHOT, CATALOG + key)
        entries[kind + "_records"] = _entry(records, SNAPSHOT, CATALOG + key + "/exports/csv")
    entries["souterraines_records"]["available_at_utc"] = "2026-12-02T10:00Z"
    (folder / "manifest.json").write_text(json.dumps({
        "schema_version": 1, "availability_basis": "retrieved_utc", "sources": entries,
    }))

    def export(key, date, rows):
        path = root / f"{key}.csv"
        rows.to_csv(path, sep=";", index=False)
        (root / f"{key}-metadata.json").write_text(json.dumps({
            "dataset_id": key, "metas": {"default": {"license": "Fixture", "records_count": len(rows)}},
            "fields": [{"name": "tension", "description": "Tension la plus élevée présente sur le site."}],
        }))
        return _entry(path, date, CATALOG + key + "/exports/csv")

    sites = _sites().rename(columns={"declared_site_code": "code_poste", "catalog_site_name": "nom_poste",
                                     "catalog_site_state": "etat"})
    site = export("sites", SNAPSHOT, sites.assign(fonction="Poste de transformation", tension="225kV", departement="01"))
    base = dict.fromkeys(REGISTER_FIELDS, "")
    base.update(nominstallation="Generator", codeinseecommuneimplantation="01001", codefiliere="HYD",
                codetechnologie="H00", coderegion="75", regime="En service", nbinstallations=1,
                postesource="ALPHA", tensionraccordement="63 kV", codegestionnaire="10XFR-RTE------Q",
                moderaccordement="DIRECT", dateraccordement="01/07/2019", datedebutversion="01/01/2025",
                puismaxinstallee="3000")
    plants = [{**base, "codeeicresourceobject": f"17W{i:013d}"} for i in range(7)]
    old = export("old", DATES[0], pd.DataFrame(plants[:-1]))
    plants[1]["puismaxinstallee"] = "5000"
    plants[2]["postesource"] = "BRAVO"
    plants[3]["datedebutversion"] = "15/02/2026"
    plants[4]["regime"] = "Other"
    plants[5]["tensionraccordement"] = "225 kV"
    new = export("new", DATES[1], pd.DataFrame(plants))
    notice = root / "notice.csv"
    notice.write_text("previous_eic,current_eic\n17W0000000000033,17W0000000000000\n")
    (root / "asset-audit-manifest.json").write_text(json.dumps({
        "registries": [new, old], "sites": site, "renumbering": _entry(notice, "2026-01-30", "Fixture"),
    }))


def test_march_candidates_require_two_unchanged_records_and_preserve_unknowns(tmp_path):
    root, output = tmp_path / "input", tmp_path / "report"
    _archive(root)
    report = run(root, output)
    assert report["available_at_utc"] == "2026-12-02T10:00:00+00:00"
    assert report["direct_eic_union"] == 7
    assert report["confirmed_model_buses"] == report["confirmed_connection_points"] == 0
    assert report["coverage"][DATES[0]]["march_status"]["inferred_between_snapshots"]["reported_installed_mw"] == 3
    links = pd.read_csv(output / "march-candidates.csv")
    assert links.march_status.tolist() == [
        "inferred_between_snapshots", "changed_registry_fields", "changed_or_missing_connection",
        "changed_registry_fields", "earlier_only", "changed_or_missing_connection", "later_only",
    ]
    assert links.changed_fields.iloc[1] == "reported_installed_mw"
    assert links.candidate_site_code.dropna().tolist() == ["ALPHA"]
    assert links.planning_area_assumption.eq("FR00").all()
    assert links.bidding_zone_eic.eq("10YFR-RTE------C").all()
    assert not links.forecast_eligible.any()
    obs = pd.read_csv(output / "observations.csv")
    before = obs.loc[obs.register_snapshot_date == DATES[0]]
    after = obs.loc[obs.register_snapshot_date == DATES[1]]
    assert compare(before, after).march_status.tolist() == links.march_status.tolist()
    with pytest.raises(ValueError, match="duplicate"):
        compare(pd.concat([before, before]), after)
    assert run(root, output) == report
    (root / f"lines-{SNAPSHOT}/souterraines.csv").write_bytes(b"edited")
    with pytest.raises(ValueError, match="checksum"):
        run(root, output)
    assert json.loads((output / "summary.json").read_bytes()) == report


def test_wrong_site_voltage_semantics_or_unexpected_vintage_are_rejected(tmp_path):
    root, output = tmp_path / "input", tmp_path / "report"
    _archive(root)
    path = root / "sites-metadata.json"
    meta = json.loads(path.read_bytes())
    meta["fields"][0]["description"] = "Nominal voltage"
    path.write_text(json.dumps(meta))
    with pytest.raises(ValueError, match="definition"):
        run(root, output)
    path = root / "asset-audit-manifest.json"
    manifest = json.loads(path.read_bytes())
    manifest["registries"][0]["snapshot_date"] = "2026-03-31"
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="December and September"):
        run(root, output)
    assert not output.exists()
