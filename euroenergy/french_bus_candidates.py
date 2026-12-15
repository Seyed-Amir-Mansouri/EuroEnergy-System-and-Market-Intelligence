"""Retrospective municipal evidence for W-EICs and candidate buses. No plant-side confirmation."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.french_archive import DEFAULT
from euroenergy.french_geography import ROOT, checked_areas
from euroenergy.rte_connections import DATES
from euroenergy.sources import _sha256


REFERENCE = Path("docs/benchmarks/rte-connections-2026.json")
COLUMNS = ["codeeicresourceobject", "codeinseecommune", "codeinseecommuneimplantation", "codedepartement",
           "coderegion", "postesource", "tensionraccordement", "filiere", "departement"]


def _records(root, connections):
    proof = json.loads(REFERENCE.read_bytes())
    if (json.loads((connections / "summary.json").read_bytes()) != proof
            or any(_sha256(connections / k) != v for k, v in proof["output_sha256"].items())):
        raise ValueError("Unexpected historical RTE connections")
    candidates = pd.read_csv(connections / "march-candidates.csv", dtype="string")
    eligible = candidates.loc[candidates.march_status.eq("inferred_between_snapshots")]
    eligible = eligible.set_index("asset_eic", verify_integrity=True).sort_index()
    observations = pd.read_csv(connections / "observations.csv", dtype="string")
    paired = []
    for day in DATES:
        path = root / f"register-{day}.csv"
        info = proof["sources"][path.name]
        catalog = root / f"register-{day}-metadata.json"
        if _sha256(path) != info["sha256"] or _sha256(catalog) != info["metadata_sha256"]:
            raise ValueError("Different French register or definitions")
        definitions = {f["name"]: f.get("description") for f in json.loads(catalog.read_bytes())["fields"]}
        if ("point de livraison" not in definitions["codeinseecommune"]
                or "implantation" not in definitions["codeinseecommuneimplantation"]):
            raise ValueError("Review delivery and installation geography")
        rows = pd.read_csv(path, sep=";", usecols=COLUMNS, dtype="string", keep_default_na=False)
        found = rows.loc[rows.codeeicresourceobject.isin(eligible.index)]
        selected = found.set_index("codeeicresourceobject", verify_integrity=True).reindex(eligible.index)
        if selected.isna().any().any() or selected.eq("").any().any():
            raise ValueError("Missing connection or municipal evidence")
        obs = observations.loc[observations.register_snapshot_date.eq(day)].set_index("asset_eic", verify_integrity=True)
        selected["site_department"] = obs.catalog_department.reindex(eligible.index)
        paired.append(selected)
    frame = paired[0].copy()
    if (not frame.equals(paired[1]) or not frame.postesource.equals(eligible.candidate_site_code)
            or not frame.tensionraccordement.equals(eligible.candidate_voltage)
            or not eligible.forecast_eligible.eq("False").all() or eligible.model_bus_id.notna().any()):
        raise ValueError("The March candidate evidence or delivery point changed")
    frame = frame.rename(columns={"codeinseecommune": "delivery", "codeinseecommuneimplantation": "installation",
                                  "postesource": "site_id", "coderegion": "region", "filiere": "category"})
    frame["voltage"] = frame.tensionraccordement.str.extract(r"^(\d+) kV$")[0].astype(int)
    frame["installed_mw"] = eligible.earlier_reported_installed_mw.astype(float)
    frame["voltage_evidence"] = eligible.earlier_voltage_evidence
    frame["zone"] = "FR"
    frame["planning_assumption"] = eligible.planning_area_assumption
    frame["bidding_zone_eic"] = eligible.bidding_zone_eic
    return frame, proof


def _candidates(rows, buses, municipal):
    result = rows.copy()
    if (not rows.index.is_unique or not buses.index.is_unique
            or not rows.delivery.map(municipal.region).equals(rows.region)
            or not rows.delivery.map(municipal.department).equals(rows.codedepartement)
            or not rows.installation.isin(municipal.index).all()
            or not np.isfinite(rows.installed_mw).all() or rows.installed_mw.lt(0).any()):
        raise ValueError("Invalid asset, bus, capacity or municipality")
    result["same_department"] = rows.departement.eq(rows.site_department).fillna(False)
    result["delivery_parent"] = rows.delivery.map(municipal.parent)
    for resolution in ("5m", "100m"):
        index = buses.groupby([f"communes_{resolution}", "voltage"]).groups
        for location in ("delivery", "installation"):
            parent = rows[location].map(municipal.parent)
            result[f"{location}_{resolution}"] = [
                "|".join(sorted(index.get((code, voltage), [])))
                for code, voltage in zip(parent, rows.voltage, strict=True)
            ]

    def unique(series):
        return series.where(series.ne("") & ~series.str.contains("|", regex=False))

    fine = unique(result.delivery_5m)
    coarse = unique(result.delivery_100m)
    result["stable_bus"] = fine.where(fine.eq(coarse))
    bus = result.stable_bus
    group = result.groupby(["site_id", "voltage"]).delivery_parent.transform("nunique")
    sites = rows.site_id.groupby(bus).transform("nunique").fillna(0)
    rules = [
        (~rows.voltage.isin(buses.voltage), "voltage_not_represented"),
        (~result.same_department, "different_site_department"),
        (group.ne(1), "multiple_delivery_municipalities"),
        (result.delivery_5m.ne(result.delivery_100m), "resolution_disagreement"),
        (result.delivery_5m.eq(""), "no_bus_at_delivery_voltage"),
        (bus.isna(), "competing_buses"),
        (sites.gt(1), "competing_sites"),
    ]
    result["status"] = np.select([mask.to_numpy(dtype=bool) for mask, _ in rules],
                                 [label for _, label in rules], default="geographic_candidate")
    chosen = result.status.eq("geographic_candidate")
    result["candidate_bus"] = bus.where(chosen)
    subset = result[chosen]
    if (subset.candidate_bus.isna().any()
            or not subset.candidate_bus.map(buses.stable_municipality).eq(subset.delivery_parent).fillna(False).all()
            or not subset.candidate_bus.map(buses.region).eq(subset.region).fillna(False).all()):
        raise ValueError("Unstable bus geography")
    return result.assign(site_evidence="registry_linked", bus_evidence=np.where(chosen, "geographic_candidate",
                         "unresolved"), confirmed_injection_bus=False, forecast_eligible=False)


def _totals(frame):
    return {"assets": len(frame), "installed_mw": float(frame.installed_mw.sum()),
            "sites": int(frame.site_id.nunique()), "candidate_buses": int(frame.candidate_bus.nunique())}


def _summarize(mapped):
    def stable(key):
        s = mapped[key + "_5m"]
        return s.ne("") & s.eq(mapped[key + "_100m"]) & ~s.str.contains("|", regex=False)

    chosen = mapped[mapped.candidate_bus.notna()]
    return {
        "march_cohort": _totals(mapped), "different_municipalities": _totals(mapped[mapped.delivery.ne(mapped.installation)]),
        "different_departments": _totals(mapped[~mapped.same_department]),
        "unique_delivery_before_screen": _totals(mapped[stable("delivery")]),
        "unique_installation_before_screen": _totals(mapped[stable("installation")]),
        "different_unique_buses": _totals(mapped[stable("installation") & stable("delivery") &
                                              mapped.installation_5m.ne(mapped.delivery_5m)]),
        "by_status": {k: _totals(group) for k, group in mapped.groupby("status")},
        "by_category": {k: {"total": _totals(group), "screened": _totals(group[group.candidate_bus.notna()])}
                        for k, group in mapped.groupby("category")},
        "screened": _totals(chosen), "confirmed_injection_buses": 0,
    }


def run(areas, output, folder=DEFAULT, connections=ROOT / "rte-connections"):
    buses, municipal, geography = checked_areas(folder, areas)
    records, proof = _records(folder.parent, connections)
    mapped = _candidates(records, buses, municipal)
    receipt = json.loads((folder / "receipt.json").read_bytes())
    latest = max([pd.Timestamp(e["retrieved_utc"]) for e in receipt["records"].values()]
                 + [pd.Timestamp(proof["available_at_utc"])]).isoformat()
    mapped = mapped.assign(start_utc=proof["start_utc"], end_exclusive_utc=proof["end_exclusive_utc"],
                           available_at_utc=latest)
    output.mkdir(parents=True, exist_ok=False)
    path = output / "candidate-buses.csv"
    mapped.to_csv(path, index_label="asset_eic")
    summary = {
        "schema_version": 1, "scope": "retrospective_geography_only", "forecast_eligible": False,
        "start_utc": proof["start_utc"], "end_exclusive_utc": proof["end_exclusive_utc"],
        "available_at_utc": latest, "geography": geography, "register_audit_sha256": _sha256(REFERENCE),
        "output_sha256": _sha256(path), **_summarize(mapped),
    }
    (output / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(summary["by_status"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=DEFAULT)
    parser.add_argument("--connections", type=Path, default=ROOT / "rte-connections")
    parser.add_argument("--areas", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    run(**vars(parser.parse_args()))
