"""Reconcile French generation and storage registers with published RTE site identifiers."""

import hashlib
import json
from datetime import date
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import bidding_zone_eic
from euroenergy.day_ahead import AVAILABLE, _utc
from euroenergy.sources import _sha256


MAINLAND_REGIONS = frozenset("11 24 27 28 32 44 52 53 75 76 84 93".split())
RESOURCE_EIC = r"[0-9]{2}W[A-Z0-9-]{13}"
RTE_OPERATOR_EIC = "10XFR-RTE------Q"
DATES = {"dateraccordement": "connected_on", "datederaccordement": "disconnected_on",
         "datemiseenservice": "commissioned_on", "datedebutversion": "source_version_on"}
CAPACITY = {"puismaxinstallee": "reported_installed_mw", "puismaxrac": "max_export_connection_mw",
            "puismaxraccharge": "max_import_connection_mw", "puismaxcharge": "max_charge_mw",
            "puismaxinstalleedischarge": "max_discharge_mw", "energiestockable": "storable_mwh"}
REGISTER_FIELDS = {
    "codeeicresourceobject": "asset_eic", "nominstallation": "asset_name", "coderegion": "region_code",
    "codeinseecommuneimplantation": "installation_municipality", "codetechnologie": "technology",
    "codefiliere": "generation_category", "typestockage": "storage_type", "nbinstallations": "installation_count",
    "regime": "operating_status", "postesource": "declared_site_code", "moderaccordement": "connection_mode",
    "tensionraccordement": "declared_connection_voltage", "codegestionnaire": "operator_eic", **DATES, **CAPACITY,
}
SITE_FIELDS = {"code_poste": "declared_site_code", "nom_poste": "catalog_site_name", "fonction": "catalog_site_type",
               "etat": "catalog_site_state", "tension": "catalog_site_voltage", "departement": "catalog_department"}


def _read_manifest_entry(manifest, item):
    fields = ("file", "sha256", "snapshot_date", AVAILABLE, "source_ref")
    if not isinstance(item, dict) or any(not isinstance(item.get(key), str) or not item[key].strip() for key in fields):
        raise ValueError(f"{manifest.name} entries require {', '.join(fields)}")
    snapshot = date.fromisoformat(item["snapshot_date"])
    available = _utc(pd.Series([item[AVAILABLE]], dtype="string"), AVAILABLE).iat[0]
    if available.tz_convert("Europe/Paris").date() < snapshot:
        raise ValueError("A source cannot be available before its French reporting date")
    return {**item, "path": str((manifest.parent / item["file"]).resolve()),
            "snapshot_date": snapshot.isoformat(), AVAILABLE: available.isoformat()}


def _verified_bytes(entry):
    path = Path(entry["path"])
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != entry["sha256"].lower():
        raise ValueError(f"{path.name} checksum mismatch")
    return raw


def _source_table(raw, fields):
    return pd.read_csv(BytesIO(raw), sep=";", encoding="utf-8-sig", dtype="string",
                       usecols=list(fields)).rename(columns=fields).apply(lambda col: col.str.strip().replace("", pd.NA))


def _read_registry(raw, snapshot_date):
    rows = _source_table(raw, REGISTER_FIELDS)
    if rows.empty:
        raise ValueError("The French asset register is empty")
    snapshot = pd.Timestamp(snapshot_date)
    raw_dates = rows[list(DATES.values())].copy()
    for column in raw_dates:
        rows[column] = pd.to_datetime(raw_dates[column], format="%d/%m/%Y", errors="coerce")
    invalid_date = (raw_dates.notna() & rows[raw_dates.columns].isna()).any(axis=1)
    time_conflict = (rows[["connected_on", "commissioned_on", "source_version_on"]].gt(snapshot).any(axis=1)
                     | rows.disconnected_on.le(snapshot)) & rows.operating_status.eq("En service").fillna(False)
    rows["invalid_capacity_fields"] = 0
    for column in CAPACITY.values():
        values = pd.to_numeric(rows[column], errors="coerce") / 1000
        valid = (np.isfinite(values) & values.ge(0)).fillna(False)
        rows["invalid_capacity_fields"] += (rows[column].notna() & ~valid).astype(int)
        rows[column] = values.where(valid)
    count = pd.to_numeric(rows.installation_count, errors="coerce")
    if not (count.ge(1) & count.mod(1).eq(0)).fillna(False).all():
        raise ValueError("Every register row must declare a positive number of represented installations")
    rows["installation_count"] = count.astype(int)
    rows["connection_mode"] = rows.connection_mode.str.casefold()
    rows["asset_eic"] = rows.asset_eic.str.upper()
    rows["declared_site_code"] = rows.declared_site_code.str.upper()
    valid_eic = rows.asset_eic.str.fullmatch(RESOURCE_EIC, na=False)
    repeated = rows.asset_eic.duplicated(keep=False) & valid_eic
    labels = [
        rows.installation_count.gt(1) | (rows.asset_eic.isna() & rows.operating_status.isna()),
        rows.asset_eic.isna(), ~valid_eic, repeated,
    ]
    rows["identity_status"] = np.select(
        [mask.to_numpy(dtype=bool) for mask in labels],
        ["aggregated", "missing_eic", "invalid_eic", "ambiguous_eic"], default="individual_eic",
    )
    mainland = rows.region_code.isin(MAINLAND_REGIONS)
    rows["bidding_zone_eic"] = pd.Series(bidding_zone_eic("FR"), index=rows.index, dtype="string").where(mainland)
    rows["operating_record_status"] = np.select(
        [flag.to_numpy(dtype=bool) for flag in (invalid_date, time_conflict,
                                               rows.operating_status.eq("En service").fillna(False))],
        ["invalid_source_date", "snapshot_date_conflict", "in_service"], default="other_or_unknown",
    )
    rows["included_in_mainland_asset_totals"] = (
        mainland & rows.identity_status.eq("individual_eic") & rows.operating_record_status.eq("in_service")
    )
    return rows


def _match_sites(rows, sites):
    if sites is None:
        empty = dict.fromkeys((column for column in SITE_FIELDS.values() if column != "declared_site_code"), pd.NA)
        return rows.assign(**empty, site_match_status="site_catalog_unavailable", site_voltage_check="not_comparable")
    sites = _source_table(sites, SITE_FIELDS).drop_duplicates()
    sites["declared_site_code"] = sites.declared_site_code.str.upper()
    sites = sites.dropna(subset=["declared_site_code"]).drop_duplicates()
    ambiguous = sites.declared_site_code.duplicated(keep=False)
    matched = rows.merge(sites.loc[~ambiguous], on="declared_site_code", how="left", validate="many_to_one",
                         indicator=True)
    matched["site_match_status"] = np.select(
        [flag.to_numpy(dtype=bool) for flag in (
            matched.declared_site_code.isna(), matched.declared_site_code.isin(sites.loc[ambiguous, "declared_site_code"]),
            matched._merge.eq("both"),
        )],
        ["missing_site_code", "ambiguous_site_code", "exact_site_code"], default="site_code_outside_catalog",
    )
    match = matched.site_match_status.eq("exact_site_code")
    local_voltage = matched.declared_connection_voltage.str.upper().str.replace(" ", "", regex=False)
    site_voltage = matched.catalog_site_voltage.str.upper().str.replace(" ", "", regex=False)
    comparable = match & local_voltage.str.fullmatch(r"[0-9]+KV", na=False) & site_voltage.str.fullmatch(r"[0-9]+KV", na=False)
    agree = local_voltage.eq(site_voltage).fillna(False)
    matched["site_voltage_check"] = np.select(
        [(comparable & agree).to_numpy(dtype=bool), (comparable & ~agree).to_numpy(dtype=bool)],
        ["same_numeric_voltage", "different_numeric_voltage"], default="not_comparable",
    )
    return matched.drop(columns="_merge")


def _coverage(rows):
    active = rows.loc[rows.included_in_mainland_asset_totals]
    direct_rte = active.loc[(active.operator_eic.eq(RTE_OPERATOR_EIC) & active.connection_mode.eq("direct")).fillna(False)]
    storage = active.loc[active.generation_category.eq("STOCK").fillna(False)]

    def published_sum(values):
        return float(values.sum()) if values.notna().any() else None

    def totals(assets):
        matched = assets.loc[assets.site_match_status.eq("exact_site_code")]
        return {"assets": len(assets), "reported_installed_mw": published_sum(assets.reported_installed_mw),
                "assets_with_reported_installed_mw": int(assets.reported_installed_mw.notna().sum()),
                "assets_with_declared_site_code": int(assets.declared_site_code.notna().sum()),
                "assets_with_exact_site_code": len(matched),
                "matched_reported_installed_mw": published_sum(matched.reported_installed_mw)}

    return {"source_rows": len(rows), "identity_status": rows.identity_status.value_counts().to_dict(),
            "operating_record_status": rows.operating_record_status.value_counts().to_dict(),
            "rows_with_invalid_capacity_fields": int(rows.invalid_capacity_fields.gt(0).sum()),
            "mainland_assets": totals(active),
            "mainland_direct_rte_assets": {**totals(direct_rte),
                                           "numeric_voltage_check": direct_rte.site_voltage_check.value_counts().to_dict()},
            "mainland_storage": {**totals(storage),
                                 "reported_max_discharge_mw": published_sum(storage.max_discharge_mw),
                                 "reported_storable_mwh": published_sum(storage.storable_mwh),
                                 "assets_with_reported_storable_mwh": int(storage.storable_mwh.notna().sum())}}


def _compare_identifiers(registries, aliases):
    def identifiers(rows):
        return set(rows.loc[rows.identity_status.eq("individual_eic"), "asset_eic"])

    old, new = map(identifiers, (registries[0], registries[-1]))
    report = {"same_code_both_snapshots": len(old & new), "only_earliest_code": len(old - new),
              "only_latest_code": len(new - old)}
    if aliases is None:
        return report, None
    columns = ["previous_eic", "current_eic"]
    mapping = pd.read_csv(BytesIO(aliases), usecols=columns, dtype="string").apply(lambda col: col.str.strip().str.upper())
    if mapping.empty or not all(mapping[col].str.fullmatch(RESOURCE_EIC, na=False).all() for col in columns):
        raise ValueError("The identifier publication needs nonempty pairs of resource EICs")
    if mapping.previous_eic.duplicated().any() or mapping.current_eic.duplicated().any():
        raise ValueError("The identifier publication must contain unique former and current EICs")
    previous, current = mapping.previous_eic, mapping.current_eic
    mapping["observed_earliest_previous"] = previous.isin(old)
    mapping["observed_earliest_current"] = current.isin(old)
    mapping["observed_latest_previous"] = previous.isin(new)
    mapping["observed_latest_current"] = current.isin(new)
    mapping["comparison_status"] = np.select(
        [mask.to_numpy(dtype=bool) for mask in (
            previous.eq(current), (previous.isin(old) & current.isin(old)) | (previous.isin(new) & current.isin(new)),
            current.isin(old) & current.isin(new), previous.isin(old - new) & current.isin(new - old),
        )],
        ["same_code_listed_in_notice", "both_codes_in_one_snapshot", "current_code_in_both_snapshots",
         "observed_renumbering"],
        default="partially_observed_or_other",
    )
    report["operator_notice_pairs"] = mapping.comparison_status.value_counts().to_dict()
    return report, mapping


def run_rte_asset_audit(manifest, output, *, as_of=None):
    """Write observed asset IDs and retrospective exact site-code matches by source snapshot."""
    manifest, output = Path(manifest).resolve(), Path(output).resolve()
    config = manifest.read_bytes()
    spec = json.loads(config)
    if not isinstance(spec, dict) or not isinstance(spec.get("registries"), list) or not spec["registries"]:
        raise ValueError("Supply a manifest with a nonempty registries list")
    cutoff = _utc(pd.Series([as_of], dtype="string"), "Asset audit cutoff").iat[0] if as_of is not None else None
    registries = [_read_manifest_entry(manifest, item) for item in spec["registries"]]
    registries.sort(key=lambda item: item["snapshot_date"])
    if len({item["snapshot_date"] for item in registries}) != len(registries):
        raise ValueError("Use one register per snapshot date")
    optional = {name: _read_manifest_entry(manifest, spec[name]) for name in ("sites", "renumbering") if name in spec}
    sources = {"registries": registries, **optional}

    def eligible(item):
        return cutoff is None or pd.Timestamp(item[AVAILABLE]) <= cutoff

    def read_optional(name):
        return _verified_bytes(optional[name]) if name in optional and eligible(optional[name]) else None

    reserved = {"summary.json", "identifier-renumbering.csv", "assets.csv"}
    inputs = {manifest, *[Path(item["path"]) for item in [*registries, *optional.values()]]}
    if inputs.intersection(output / name for name in reserved):
        raise ValueError("The asset audit must write to paths separate from its inputs")
    selected = [item for item in registries if eligible(item)]
    if not selected:
        raise ValueError("No generation and storage registry was available at the cutoff")
    sites, aliases = read_optional("sites"), read_optional("renumbering")

    output.mkdir(parents=True, exist_ok=True)
    report = {"manifest_sha256": hashlib.sha256(config).hexdigest(), "sources": sources,
              "as_of_utc": cutoff.isoformat() if cutoff is not None else None,
              "excluded_registry_dates": [item["snapshot_date"] for item in registries if not eligible(item)],
              "excluded_optional_sources": [name for name, item in optional.items() if not eligible(item)],
              "coverage": {}, "identifier_comparison": None, "output_sha256": {}}
    if sites is not None:
        report["site_catalog_snapshot_date"] = optional["sites"]["snapshot_date"]
    with TemporaryDirectory(dir=output) as temp:
        folder = Path(temp)
        identifiers = []
        assets = []
        for item in selected:
            snapshot = item["snapshot_date"]
            rows = _match_sites(_read_registry(_verified_bytes(item), snapshot), sites)
            rows.insert(0, "register_snapshot_date", snapshot)
            rows.insert(1, AVAILABLE, item[AVAILABLE])
            report["coverage"][snapshot] = _coverage(rows)
            identifiers.append(rows[["asset_eic", "identity_status"]])
            assets.append(rows)
        pd.concat(assets, ignore_index=True).to_csv(folder / "assets.csv", index=False)
        mapping = None
        if len(identifiers) > 1:
            report["identifier_comparison"], mapping = _compare_identifiers(identifiers, aliases)
        if mapping is None:
            mapping = pd.DataFrame(columns=["previous_eic", "current_eic"])
        mapping.to_csv(folder / "identifier-renumbering.csv", index=False)
        for path in folder.glob("*.csv"):
            report["output_sha256"][path.name] = _sha256(path)
        (folder / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n",
                                             encoding="utf-8")
        for name in report["output_sha256"]:
            (folder / name).replace(output / name)
        (folder / "summary.json").replace(output / "summary.json")
    return report
