"""Reconcile the ERAA 2024 target-year 2026 DE00 and LUV1 closed-loop storage inputs."""

from contextlib import closing
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.eraa_bridge import _generation, _read_book
from euroenergy.sources import _sha256


ARCHIVE = "9e629788011c37c3393b642651918e7cb0cb0cd0bcab3dcffef8c74f52274a9f"
NODES = ("DE00", "LUV1")
KIND = "Closed loop pumping"


def _source_tables(path):
    if _sha256(path) != ARCHIVE:
        raise ValueError("Unreviewed ERAA 2024 dashboard archive for the 2026 hydro split")
    with ZipFile(path) as archive, archive.open("Dashboard_raw data/Hydro capacities.csv") as f:
        hydro = pd.read_csv(f)
    hydro = hydro.loc[hydro.TARGET_YEAR.eq(2026) & hydro.TECHNOLOGY.eq(KIND)
                      & hydro.MARKET_NODE.isin(NODES)].set_index("MARKET_NODE", verify_integrity=True)
    with closing(_read_book(path, "Dashboard_raw data/Storage.xlsx")) as book:
        rows = book.active.values
        columns = next(rows)
        energy = pd.DataFrame(rows, columns=columns)
    energy = energy.loc[energy.YEAR.eq(2026) & energy.DATA_VERSION.eq("Final") & energy.TECHNOLOGY.eq("Hydro")
                        & energy.TYPE_STORAGE.eq("CL pumping") & energy.MARKET_NODE.isin(NODES)]
    energy = energy.set_index("MARKET_NODE", verify_integrity=True)
    if (set(hydro.index) != set(NODES) or set(energy.index) != set(NODES)
            or not energy.UNIT.eq("TWh").all() or hydro.Country.to_dict() != {"DE00": "DE", "LUV1": "LU"}):
        raise ValueError("Missing or incompatible hydro geography or energy units")
    return pd.DataFrame({"charge_mw": hydro["MAX PUMPING CAP (MW)"], "discharge_mw": hydro["MAX TURBINE CAP (MW)"],
                         "energy_mwh": energy.VALUE * 1_000_000})


def _split(generation, stores, corridors, limits):
    target = generation.node.isin(NODES) & generation.technology.eq(KIND)
    current = generation.loc[target]
    if (current.node.tolist() != ["DE00"] or current.market_status.iloc[0] != "Market"
            or sorted(limits.index) != list(NODES)):
        raise ValueError("Expected one aggregate DE00 record and two separate hydro records")
    aggregate = float(current.capacity_mw.iloc[0])
    output = float(limits.discharge_mw.sum())
    if (not np.isfinite(limits.values).all() or not (limits.values > 0).all()
            or not np.isfinite(aggregate) or abs(aggregate - output) > 0.5):
        raise ValueError("Hydro ratings do not reconcile to the reported whole MW")
    for node in NODES:
        key = (node, KIND)
        if key not in stores.index or not stores.index.is_unique:
            raise ValueError(f"Missing or ambiguous hydro stock for {node}")
        for field in ("energy_mwh", "charge_mw"):
            if not np.isclose(stores.loc[key, field], limits.loc[node, field], rtol=0, atol=1e-6):
                raise ValueError(f"Hydro stock or pump rating disagrees for {node}")
    links = corridors.loc[corridors.origin.eq("LUV1") | corridors.destination.eq("LUV1")]
    if (list(zip(links.origin, links.destination)) != [NODES]
            or not np.array_equal(links.lower_mw.iloc[0], np.full(8760, -1300.))
            or not np.array_equal(links.upper_mw.iloc[0], np.full(8760, 1300.))):
        raise ValueError("Expected the two dated DE00–LUV1 transfer series in the 2026 network")
    replacements = pd.concat([current.assign(node=node, capacity_mw=float(limits.loc[node, "discharge_mw"]))
                              for node in NODES])
    evidence = {"edition": "ERAA 2024", "target_year": 2026, "archive_sha256": ARCHIVE,
                "technology": KIND, "basis": "published_node_ratings_reconciled_to_aggregate",
                "aggregate_generation_mw": aggregate, "split_generation_mw": output,
                "rounding_difference_mw": round(output - aggregate, 6), "nodes": limits.to_dict(orient="index"),
                "directional_ntc_mw": 1300, "source_hours": 8760}
    return pd.concat([generation.loc[~target], replacements], ignore_index=True), evidence


def resolve_closed_loop(archive, folder, generation, stores, corridors):
    """Use a dated hydro breakdown in place of the aggregate. Leave other anchors intact."""
    archive = Path(archive)
    limits = _source_tables(archive)
    raw = _generation(archive, 2026)
    selected = raw.loc[raw.technology.eq(KIND) & raw.node.isin(NODES)]
    if (selected.node.tolist() != ["DE00"] or selected.market_status.iloc[0] != "Market"
            or selected.capacity_mw.iloc[0] != 7623 or not generation.loc[
                generation.technology.eq(KIND) & generation.node.isin(NODES), "capacity_mw"].eq(7623).all()):
        raise ValueError("Normalized closed-loop generation differs from the original source")
    receipt = json.loads((folder / "summary.json").read_bytes())
    if (receipt["target_year"] != 2026 or receipt["input_sha256"].get("Dashboard_raw_data.zip") != ARCHIVE
            or _sha256(folder / "hydro_constraints.csv") !=
            "b467c1ef85df25eb0e7ff2cc7087a4da3e549513b7f6d2d36ea30f4d20b0c487"):
        raise ValueError("Unverified 2026 storage constraints or dashboard provenance")
    return _split(generation, stores, corridors, limits)
