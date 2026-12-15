"""Capture RTE's public June 2026 line tables and check site voltage evidence."""

import argparse
from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unicodedata

import pandas as pd

from euroenergy.sources import _session, _sha256, read_verified_snapshot, snapshot_source


CATALOG = "https://odre.opendatasoft.com/api/explore/v2.1/catalog/datasets/"
KINDS = {"aeriennes": ("AERIEN", "nom_ligne"), "souterraines": ("SOUTERRAIN", "nom_ouvrage_1")}
SNAPSHOT = "2026-06-16"


def _metadata(raw, kind):
    data = json.loads(raw)
    fields = data["metas"]["default"]
    if (data["dataset_id"] != f"lignes-{kind}-rte-nv" or fields["publisher"] != "RTE"
            or "16 juin 2026" not in fields["title"] or not fields["license"]
            or not fields["data_processed"].startswith(SNAPSHOT) or fields["records_count"] <= 0):
        raise ValueError(f"Unexpected RTE line source or vintage for {kind}")
    return fields


def _table(raw, kind, expected):
    label, name = KINDS[kind]
    columns = ["code_ligne", name, "etat", "type_ouvrage", "tension", "nombre_circuit",
               *(f"identification_{i}" for i in range(2, 6))]
    rows = pd.read_csv(BytesIO(raw), sep=";", encoding="utf-8-sig", dtype="string",
                       keep_default_na=False, usecols=columns)
    if len(rows) != expected or not rows.type_ouvrage.eq(label).all():
        raise ValueError(f"Incomplete or mislabelled RTE {kind} export")
    return rows.rename(columns={name: "line_name"})


def capture(output):
    """Keep the original mutable exports and metadata together, with retrieval as the cutoff."""
    output = Path(output)
    if output.exists():
        raise FileExistsError(f"Choose a fresh archive directory: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    spec = {"schema_version": 1, "availability_basis": "retrieved_utc", "sources": {}}
    with TemporaryDirectory(dir=output.parent) as temp, _session() as session:
        folder = Path(temp) / "lines"
        folder.mkdir()
        for kind in KINDS:
            url = CATALOG + f"lignes-{kind}-rte-nv"
            for key, suffix, extension in (("metadata", "", "json"), ("records", "/exports/csv", "csv")):
                response = session.get(url + suffix, timeout=90)
                response.raise_for_status()
                path = folder / f"{kind}.{extension}"
                path.write_bytes(response.content)
                spec["sources"][f"{kind}_{key}"] = {
                    "source_ref": url + suffix, "file": path.name, "sha256": _sha256(path),
                    "snapshot_date": SNAPSHOT, "available_at_utc": datetime.now(timezone.utc).isoformat(),
                    "etag": response.headers.get("ETag"), "last_modified": response.headers.get("Last-Modified"),
                }
                if key == "metadata":
                    meta = _metadata(response.content, kind)
                else:
                    _table(response.content, kind, meta["records_count"])
        (folder / "manifest.json").write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
        folder.rename(output)


def verified_tables(manifest):
    manifest = Path(manifest)
    spec = json.loads(manifest.read_bytes())
    if spec["schema_version"] != 1 or spec["availability_basis"] != "retrieved_utc":
        raise ValueError("Expected retrieved RTE line records, schema version 1")
    entries, tables = {}, {}
    for kind in KINDS:
        raw = {}
        for key, suffix in (("metadata", ""), ("records", "/exports/csv")):
            name = f"{kind}_{key}"
            item = snapshot_source(manifest, spec["sources"][name], "Europe/Paris")
            if item["source_ref"] != CATALOG + f"lignes-{kind}-rte-nv" + suffix or item["snapshot_date"] != SNAPSHOT:
                raise ValueError(f"Unexpected RTE line manifest entry for {name}")
            raw[key] = read_verified_snapshot(item)
            entries[name] = {k: item[k] for k in ("source_ref", "snapshot_date", "available_at_utc", "sha256")}
        meta = _metadata(raw["metadata"], kind)
        tables[kind] = _table(raw["records"], kind, meta["records_count"])
        entries[kind + "_records"].update(license=meta["license"], data_processed=meta["data_processed"])
    return tables, entries


def _words(value):
    plain = unicodedata.normalize("NFKD", value.upper()).encode("ascii", "ignore").decode()
    return " ".join(re.findall(r"[A-Z0-9]+", plain))


def terminal_voltages(tables, sites):
    """Infer voltage candidates from primary line codes. Never infer a generator bus."""
    sites = sites.dropna(subset=["declared_site_code"]).drop_duplicates()
    unique = ~sites.declared_site_code.duplicated(keep=False)
    operating = set(sites.loc[unique & sites.catalog_site_state.eq("EN EXPLOITATION"), "declared_site_code"])
    names = sites.catalog_site_name.fillna("").map(_words)
    usable = unique & ~names.duplicated(keep=False) & names.str.len().ge(4)
    labels = dict(zip(sites.declared_site_code[usable], names[usable], strict=True))
    rows = pd.concat(tables.values(), ignore_index=True)
    active = rows.etat.eq("EN EXPLOITATION")
    numeric = rows.tension.str.fullmatch(r"[1-9]\d*kV")
    single = rows.nombre_circuit.eq("1") & rows[[f"identification_{i}" for i in range(2, 6)]].eq("").all(axis=1)
    # A shared support may carry different voltages. Never apply the first circuit's rating to others.
    eligible = rows.loc[active & numeric & single].copy()
    voltages = eligible.line_name.str.findall(r"\b\d+kV\b")
    consistent = voltages.str.len().eq(1) & voltages.str[0].eq(eligible.tension)
    conflicting = eligible.groupby("code_ligne").tension.transform("nunique").gt(1)
    # Observed LIT layout, not an operator-published connectivity crosswalk.
    ends = eligible.code_ligne.str.extract(r"^(.{5})L[A-Z0-9]{2}(.{2,5})$").apply(lambda col: col.str.strip())
    paired = ends.isin(operating).all(axis=1) & ends[0].ne(ends[1])
    selected = eligible.loc[consistent & ~conflicting & paired]
    candidates, named = {}, {}
    for row, pair in zip(selected.itertuples(), ends.loc[selected.index].itertuples(index=False), strict=True):
        title = " " + _words(row.line_name) + " "
        for code in pair:
            key = (code, int(row.tension[:-2]))
            candidates.setdefault(key, set()).add(row.code_ligne)
            if code in labels and f" {labels[code]} " in title:
                named.setdefault(key, set()).add(row.code_ligne)
    return candidates, named, {
        "source_rows": {kind: len(table) for kind, table in tables.items()},
        "operating_rows": int(active.sum()), "single_circuit_numeric_operating_rows": len(eligible),
        "conflicting_numeric_ids": int(eligible.loc[conflicting, "code_ligne"].nunique()),
        "eligible_segments": len(selected), "distinct_lit_codes": int(selected.code_ligne.nunique()),
        "distinct_candidate_site_voltages": len(candidates),
        "distinct_name_checked_site_voltages": len(named),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    capture(parser.parse_args().output)
