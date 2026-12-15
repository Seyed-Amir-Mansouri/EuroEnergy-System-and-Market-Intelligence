"""Re-clear the March development market with separately accounted external net imports."""

import argparse
import json
from pathlib import Path

import numpy as np

from euroenergy.external_trade import BORDERS, commercial, compare, validation
from euroenergy.french_nuclear_replay import PROOF, audit, clear, score
from euroenergy.italian_generation_replay import save_tables
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_replay import REFERENCE, inputs, verified_archive
from euroenergy.nordic_validation import _control, _panel
from euroenergy.sources import _sha256
from euroenergy.swiss_restart_replay import read_tables


CASES = {"reference": (), "albania": ("AL",), "ukraine": ("UA-IPS",),
         "turkiye_malta": ("TR", "MT"), "network": ("AL", "UA-IPS"), "all": ("AL", "UA-IPS", "TR", "MT")}


def allocate(trade, demand, partners):
    if (not trade.index.equals(demand.index) or not trade.index.is_unique or not demand.columns.is_unique
            or set(trade.columns) != set(BORDERS) or not trade.columns.is_unique
            or not np.isfinite(trade.to_numpy()).all()
            or {a for a, _ in BORDERS} - set(demand)
            or set(demand).intersection({b for _, b in BORDERS})
            or not set(partners).issubset({b for _, b in BORDERS}) or len(partners) != len(set(partners))):
        raise ValueError("Invalid external delivery clock, endpoint or partner set")
    if not partners:
        return None
    selected = trade.loc[:, [p for p in BORDERS if p[1] in partners]]
    areas = selected.T.groupby(level=0).sum().T.reindex(columns=demand.columns, fill_value=0.)
    if not np.allclose(areas.sum(axis=1), selected.sum(axis=1), rtol=0, atol=1e-6):
        raise ValueError("External trade allocation changed the aggregate net imports")
    return areas


def assess(solution, model, obs, imports, *, clock=CLOCK):
    demand, offers, available, borders, lower, upper = model
    checks = audit(solution, model, available, clock=clock, external_imports=imports)
    metrics = score(solution, offers, obs, available, clock=clock)
    report = {k: checks[k] for k in ("max_balance_difference_mw", "unserved_mwh", "artificial_supply_mwh",
                                     "artificial_absorption_mwh")}
    report.update({k: metrics[k] for k in ("price_eur_per_mwh", "spread_eur_per_mwh", "generation", "free_exchanges")})
    data = solution["balance"]
    areas = {}
    for area, frame in data.groupby("area"):
        frame = frame.set_index("utc_start")
        if not frame.index.equals(clock):
            raise ValueError("Unexpected ordering in area balance")
        external = None if imports is None else imports[area]
        unserved = frame.unserved_mw
        entry = {"unserved_mwh": float(unserved.sum()/4), "unserved_quarters": int(unserved.gt(1e-5).sum()),
                 "artificial_supply_mwh": float(frame.unmodelled_generation_mw.sum()/4),
                 "artificial_absorption_mwh": float(frame.unmodelled_absorption_mw.sum()/4),
                 "external_net_import_mwh": float(external.sum()/4) if external is not None else 0.}
        if area in obs[0]:
            entry["price_mae_eur_per_mwh"] = float((frame.simulated_price_eur_per_mwh-obs[0][area]).abs().mean())
        if area in {a for a, _ in BORDERS} or max(entry[k] for k in ("unserved_mwh", "artificial_supply_mwh",
                                                                  "artificial_absorption_mwh")) > 1e-6:
            areas[area] = entry
    report["areas"] = areas
    report["external_net_import_mwh"] = sum(r["external_net_import_mwh"] for r in areas.values())
    report["all_area_balance_mwh"] = float(solution["dispatch"].to_numpy().sum()/4 + report["external_net_import_mwh"]
        + report["unserved_mwh"] + report["artificial_supply_mwh"] - report["artificial_absorption_mwh"]
        - demand.to_numpy().sum()/4)
    if abs(report["all_area_balance_mwh"]) > 1e-4:
        raise ValueError("European energy conservation failed")
    return report


def prepare(reference, data):
    proof = json.loads(PROOF.read_bytes())["march_comparison_sha256"]
    if _sha256(reference/"comparison.json") != proof:
        raise ValueError("Changed development market")
    market = inputs(reference)
    archive = verified_archive(reference, data)
    trade, evidence = commercial(data, reference, archive)
    return proof, market, archive, trade, evidence


def run(output, *, data=Path("data"), reference=REFERENCE, attempts=2):
    proof, model, archive, trade, evidence = prepare(reference, data)
    output.mkdir(parents=True, exist_ok=False)
    report = {"schema_version": 1, "forecast_eligible": False, "purpose": "historical_development_only",
              "march_comparison_sha256": proof, "quarters": len(CLOCK), "areas": len(model[0].columns),
              "corridors": len(model[3]), "boundary_trade": evidence, "cases": {}}
    panels = {k: allocate(trade, model[0], partners) for k, partners in CASES.items()}
    for key, values in panels.items():
        print(f"Clearing {key}", flush=True)
        solution, elapsed = clear(model, model[2], external_imports=values)
        if key == "reference":
            report["control_differences"] = _control(reference/"joint", solution)
        report["cases"][key] = {"files": save_tables(output/key, solution), "solve_seconds": elapsed,
                                "partners": list(CASES[key])}
    obs = _panel(archive, reference, json.loads((reference/"comparison.json").read_bytes()))
    for key, row in report["cases"].items():
        solution = read_tables(output/key, row["files"])
        row.update(assess(solution, model, obs, panels[key]))
    net, sources = validation(data, attempts)
    report["validation_sources"] = sources
    report["commercial_vs_observations"] = compare(trade, evidence, net, sources)
    with (output/"replay.json").open("x", encoding="utf-8", newline="\n") as out:
        json.dump(report, out, indent=2, allow_nan=False)
        out.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--attempts", type=int, default=2)
    run(**vars(parser.parse_args()))
