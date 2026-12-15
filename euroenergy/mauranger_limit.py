"""Replay both Norwegian flow allocations with the dated JAO Mauranger base-case limit."""

import argparse
import gzip
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.cut_range import cut_range
from euroenergy.cut_range_validation import _check_range, _read
from euroenergy.grid import Grid
from euroenergy.norwegian_cut_range import CASES, CHUNK, REFERENCE, _part
from euroenergy.norwegian_spatial import STUDY
from euroenergy.sources import _sha256
from euroenergy.zonal_flow import _prepare_regional_flow


SOURCE = "https://publicationtool.jao.eu/nordic/api/data/finalComputation"
ARCHIVE = Path("data/raw/jao/norway-mauranger-cnecs-march-2026")
RECEIPT_SHA256 = "fdca129d028d27dda1eb28ad60dfd7b3b4e54bea4e661041a24a83160823dcd8"
LINE = "way/289304152-300"
TERMINAL = "300BLAFALLI-MAURANGER - Terminal: 300BLAFALLI-MAURANGER_"
DIRECTIONS = {"T1": ("NO2", "NO5"), "T2": ("NO5", "NO2")}


def _base_cases(items, clock):
    rows = {}
    seen = set()
    for item in items:
        name = item["cneName"]
        if not name.startswith(TERMINAL) or item["contName"] != "BASECASE":
            continue
        end = name[len(TERMINAL):]
        key = pd.Timestamp(item["dateTimeUtc"]), end
        if (key in rows or key[0] not in clock or end not in DIRECTIONS or not item["mrId"]
                or (key[0], item["mrId"]) in seen or item["tso"] != "STATNETT" or item["contStatus"] != "N"
                or item["cneStatus"] != "OK" or item["cnecType"] != "BRANCH"
                or (item["biddingZoneFrom"], item["biddingZoneTo"]) != DIRECTIONS[end]
                or type(item["fmax"]) not in (int, float) or not np.isfinite(item["fmax"]) or item["fmax"] <= 0):
            raise ValueError("Invalid or duplicate Mauranger base-case terminal")
        rows[key] = float(item["fmax"])
        seen.add((key[0], item["mrId"]))
    if any((t, "T1") not in rows or (t, "T2") not in rows or rows[t, "T1"] != rows[t, "T2"] for t in clock):
        raise ValueError("Missing or unequal directional branch limits")
    return [rows[t, "T1"] for t in clock]


def load_limits(directory=ARCHIVE):
    path = directory / "archive-receipt.json"
    if _sha256(path) != RECEIPT_SHA256:
        raise ValueError("Unreviewed JAO capture")
    receipt = json.loads(path.read_bytes())
    if receipt["source"] != SOURCE or len(receipt["requests"]) != 14:
        raise ValueError("Expected the March 2026 JAO capture")
    ratings = []
    for pos, entry in enumerate(receipt["requests"]):
        interval = STUDY[48*pos:48*(pos+1)]
        data = gzip.decompress((directory / entry["file"]).read_bytes())
        if (hashlib.sha256(data).hexdigest() != entry["sha256"] or entry["http_status"] != 200
                or pd.Timestamp(entry["start_utc"]) != interval[0]
                or pd.Timestamp(entry["end_exclusive_utc"]) != interval[-1]+pd.Timedelta(minutes=15)):
            raise ValueError("Mismatched JAO capture digest or dates")
        packet = json.loads(data)
        if (packet["rejected"] or packet["skip"] != 0 or len(packet["data"]) != packet["totalRowsWithFilter"]
                or len(packet["data"]) != entry["records"] or packet["appliedFilter"]["cnecName"] != "Mauranger"):
            raise ValueError("Incomplete JAO data")
        ratings.extend(_base_cases(packet["data"], interval))
    return np.array(ratings)


def generate(replay, grid_dir, registry, crosswalk, country_assignments, spatial, solutions, output, label):
    reference = json.loads(REFERENCE.read_bytes())
    _, source = _read(solutions, reference, label)
    for folder, hashes in ((replay, source["replay_sha256"]), (grid_dir, source["grid_sha256"]),
                           (spatial, source["spatial_files_sha256"])):
        if any(_sha256(folder / f) != h for f, h in hashes.items()):
            raise ValueError("Expected matching market, grid and spatial sources")
    allocation = ({"norway_spatial": spatial, "spatial_demand": "all", "spatial_hydro": True}
                  if label == "both" else {})
    region, powers, boundary, signed, verified, timeline, digest, _ = _prepare_regional_flow(
        replay, grid_dir, registry, crosswalk, "NO5", "NO2", country_assignments=country_assignments,
        preserve_net=True, **allocation,
    )
    inputs = hashlib.sha256(powers.astype("<f8").tobytes() + boundary.targets.astype("<f8").tobytes()).hexdigest()
    if (inputs != source["dispatch_sha256"] or signed.to_dict() != source["cut_branches"]
            or not timeline.equals(STUDY) or digest != source["registry_sha256"]
            or verified.get(LINE) != -1 or region.branches.at[LINE, "kind"] != "lines"):
        raise ValueError("Expected the verified Mauranger cut, dates and original power injections")
    ratings = load_limits()
    config = {
        "schema_version": 1, "source": source, "branch": LINE,
        "nominal_mw": float(region.branches.at[LINE, "rating_mw"]), "source_receipt_sha256": RECEIPT_SHA256,
        "code_sha256": hashlib.sha256(Path(__file__).read_text(encoding="utf-8").encode()).hexdigest(),
    }
    directions = boundary.anchor(region)
    dest = output / label
    dest.mkdir(parents=True, exist_ok=True)
    branches = region.branches.copy()
    revised = Grid(region.buses, branches, region.excluded)

    def solve(i):
        branches.at[LINE, "rating_mw"] = ratings[i]
        return cut_range(revised, powers[i], (directions, boundary.targets[i]), signed)

    rows, elapsed = [], 0.
    for i in range(0, len(timeline), CHUNK):
        part = _part(dest / f"part-{i:04d}.json", range(i, i + CHUNK), config, solve)
        rows.extend(part["rows"])
        elapsed += part["seconds"]
        if len(rows) % 96 == 0:
            print(label, len(rows), "quarters", round(elapsed, 2), "solve seconds", flush=True)
    result = pd.DataFrame(rows, index=timeline)
    result.index.name = "utc_start"
    result["midpoint_mw"] = (result.lower_mw + result.upper_mw)/2
    _check_range(result)
    result["jao_limit_mw"] = ratings
    path = dest / "solutions.csv"
    result.to_csv(path, lineterminator="\n")
    receipt = {**config, "quarters": len(timeline), "solve_seconds": elapsed, "solutions_sha256": _sha256(path)}
    (dest / "receipt.json").write_text(json.dumps(receipt, sort_keys=True, indent=2, allow_nan=False) + "\n",
                                       encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("replay", "grid-dir", "registry", "crosswalk", "country-assignments", "spatial", "solutions", "output"):
        parser.add_argument("--"+key, type=Path, required=True)
    args = vars(parser.parse_args())
    for name in CASES:
        generate(**args, label=name)
