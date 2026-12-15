"""Compare Italian A75 output, A65 demand, national production and Terna metering."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy import terna
from euroenergy.entsoe_evidence import _spans, record
from euroenergy.history import _series_frame
from euroenergy.italian_generation import CHARGE, CLOCK, PRODUCTION, TERMS, ZONES, read
from euroenergy.italian_generation_sources import ROOT
from euroenergy.national_inventory import append_inventory
from euroenergy.nordic_replay import REFERENCE, verified_archive
from euroenergy.routing_inventory import verified, verified_parent
from euroenergy.source_contract import VERSION, digest
from euroenergy.sources import _sha256


def national_data(data):
    path = verified_archive(REFERENCE, data)/"public_power/IT.json"
    raw = json.loads(path.read_bytes())
    columns = {c["name"]: c["data"] for c in raw["production_types"]}
    if len(columns) != len(raw["production_types"]):
        raise ValueError("Duplicate national generation series")
    return _series_frame(raw, columns, CLOCK)[0], _sha256(path)


def coverage(root, panel, native, load, evidence):
    """Document coverage is distinct from individual technology and direction coverage."""
    sources, rows = {}, []
    for folder, sha in evidence["receipt_sha256"].items():
        path = root/folder/"source-receipt.json"
        if _sha256(path) != sha:
            raise ValueError("Changed capture receipt")
        for key, entry in json.loads(path.read_bytes())["files"].items():
            if "issue" not in entry:
                sources.setdefault(key, []).append((entry, sha))
    for zone in ZONES:
        for kind in ("A65", "A75"):
            documents = sources[kind+"-"+zone]
            masks = native[zone] if kind == "A75" else load[[zone]].notna()
            entries = [record(entry, kind, [zone], CLOCK, CLOCK[masks.any(axis=1)],
                              "historical_reconstruction", TERMS, sha) for entry, sha in documents]
            row = dict(entries[0], schema=VERSION)
            if kind == "A75":
                series = panel[zone]
                row["confirmed_by"] = {k: entries[1][k] for k in (
                    "source_sha256", "receipt_sha256", "document_id", "document_revision", "document_created_utc",
                    "requested_utc", "retrieved_utc")}
                row["directional_coverage"] = {
                    k: {"published_quarters": int(masks[k].sum()),
                        "inactive_paired_quarters": int((~masks[k] & series[k].notna()).sum()),
                        "unresolved_quarters": int(series[k].isna().sum()),
                        "gaps_utc": _spans(CLOCK[series[k].isna()]),
                        "published_mw_sha256": digest([[int(i), float(series[k].iloc[i])]
                                                      for i in np.flatnonzero(masks[k])])}
                    for k in series}
            rows.append(row)
    return rows


def reconcile(generation, load, national):
    """Sum reporting zones only. An absent aggregate remains missing."""
    total = generation.T.groupby(level=1).sum(min_count=1).T
    fields = {**PRODUCTION, **{k+"-load": v for k, v in CHARGE.items()}}
    if set(total) != set(fields) or not np.array_equal(load.sum(axis=1), national.Load):
        raise ValueError("Incomplete Italian technology panel or inconsistent national demand")
    stats = {}
    for code, fuel in fields.items():
        expected = national[fuel] * (-1 if code.endswith("-load") else 1)
        available = expected.notna()
        if (not available.any() or not np.allclose(total.loc[available, code], expected[available], atol=1e-6, rtol=0)):
            raise ValueError(f"Italian zones disagree with published national {fuel}")
        extra = total[code].notna() & ~available
        stats[code] = {"national_series": fuel, "compared": int(available.sum()),
                       "additional_quarters": int(extra.sum()), "additional_mwh": float(total.loc[extra, code].sum()/4),
                       "missing_both": int((total[code].isna() & ~available).sum())}
    return total, stats


def balances(folder, load, total):
    inputs = {}
    loads = {"A65": load}
    for name in ("MarketLoad", "TotalLoad"):
        loads[name], inputs[name] = terna.demand(folder, CLOCK, name)
    frame, inputs["PhysForeignFlow"] = terna._workbook(folder, "PhysForeignFlow")
    imports = terna._quarters(frame, "Country", "Physical Foreign Flow", terna.FOREIGN, CLOCK).sum(axis=1)
    charge = total[[k+"-load" for k in CHARGE]].sum(axis=1, skipna=False)
    supply = total[list(PRODUCTION)].sum(axis=1, skipna=False)+imports
    balance = {}
    for name, demand in loads.items():
        error = supply-demand.sum(axis=1)
        stats = {"zone_mae_vs_A65_mw": (demand-load).abs().mean().to_dict(),
                 "national_mae_vs_A65_mw": float((demand-load).sum(axis=1).abs().mean())}
        for window, index in (("calibration", CLOCK[:672]), ("study", CLOCK[672:])):
            raw, net = error.loc[index], (error-charge).loc[index]
            stats[window] = {"available_quarters": int(raw.count()), "before_charging_mae_mw": float(raw.abs().mean()),
                             "after_charging_mae_mw": float(net.abs().mean()), "after_charging_bias_mw": float(net.mean())}
        balance[name] = stats
    return balance, inputs


def collect(root, data):
    panel, native, load, evidence = read(root)
    rows = coverage(root, panel, native, load, evidence)
    national, sha = national_data(data)
    aggregate, comparison = reconcile(panel, load, national)
    balance, sources = balances(data/"raw/terna", load, aggregate)
    evidence.update(schema_version=1, forecast_eligible=False, purpose="historical_reconstruction",
                    delivery_start_utc=CLOCK[0].isoformat(), delivery_end_exclusive_utc="2026-03-30T00:00:00+00:00",
                    A65_quarters=int(load.size), A75_series=len(panel.columns), A75_published_quarters=int(native.sum().sum()),
                    A75_inactive_paired_quarters=int((~native & panel.notna()).sum().sum()),
                    gaps_utc={z+"/"+k: _spans(CLOCK[panel[z, k].isna()]) for z, k in panel if panel[z, k].isna().any()},
                    simultaneous_zonal_charge_and_discharge={
                        k: int(((aggregate[k] > 0) & (aggregate[k+"-load"] > 0)).sum()) for k in CHARGE},
                    charging_mwh={k: float(aggregate[k+"-load"].sum()/4) for k in CHARGE},
                    public_power_sha256=sha, national_reconciliation=comparison, balance_mw=balance, terna=sources,
                    additional_records_sha256=digest(rows))
    return rows, evidence


def build(root, data, original, output):
    proof = verified(Path("docs/benchmarks/source-inventory-zone-configuration-2026.json"),
                     "943d7777646ddc7f6c8a6755be5df6150342453238dff300c1329b13ddebb30e")
    previous, base = verified_parent(original, proof, "zone_configuration")
    rows, evidence = collect(root, data)
    return append_inventory(original, output, previous, base, rows, evidence, "italian_generation")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--original", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    build(**vars(parser.parse_args()))
