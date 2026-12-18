"""Recover the dated reserve before the production solver's per-window reachability reconciliation."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from time import perf_counter

import numpy as np
import pandas as pd

from euroenergy.scenario_run import (
    DATED_STORAGE_FIELDS, STORAGE_CARRY_ROUNDOFF_MWH, _profile_clocks, _profiles, _reconcile_storage_roundoff,
    _storage_interpolation, _storage_minimum_envelope, _stores, _timeline_profiles,
)
from euroenergy.sources import _sha256
from euroenergy.validation_archive import write
from scripts.hydro_ledger import require
from scripts.hydro_reference import BASE, CONFIG, control, evidence


FLOOR = "minimum_energy_mwh"
ROOT = BASE/"g04/reserve-v1"


def destination(name):
    require(re.fullmatch("[a-z0-9][a-z0-9-]{0,40}", name), "Invalid reserve name")
    return ROOT/name


def seal(review):
    source = Path(__file__).read_bytes().replace(b"\r\n", b"\n")
    return dict(schema_version=1, config=review["scenario_sha256"], quarters=review["quarters"],
                calculation=sha256(source).hexdigest(),
                production=sha256(Path("euroenergy/scenario_run.py").read_bytes().replace(b"\r\n", b"\n")).hexdigest())


def common_floor(review):
    """Use exactly the same ordering, profile clocks and cumulative-sum arithmetic as the full run."""
    config = json.loads(CONFIG.read_bytes())
    require(config["interpolate_dated_storage"] and "storage_minimum_envelope_utc" not in config and
            "reservoir_minimum_penalty_eur_per_mwh" not in config, "Unsupported reference")
    stores = _stores(config["storage"])
    fields = dict.fromkeys(("inflow_mw", *DATED_STORAGE_FIELDS), stores.index)
    raw = {label: {k: group[k] for k in fields} for label, group in config["profiles"].items()}
    phases = config["phases"]
    del config
    # Only the last five fields feed the reserve computation. Keep native field indices.
    profiles = {label: [None]*5+columns for label, columns in _profiles(raw, fields).items()}
    del raw
    timeline = pd.date_range(review["start"], review["end_exclusive"], freq="15min", inclusive="left")
    labels = _timeline_profiles(phases, profiles, timeline)
    return _storage_minimum_envelope(profiles, labels, _profile_clocks(timeline), timeline, stores,
                                     _storage_interpolation(phases, timeline))


def prepare(name):
    _, review, _, _ = evidence()
    _, book = control(review)
    root = destination(name)
    root.mkdir(exist_ok=False, parents=True)
    begun = perf_counter()
    timing = dict(completed=False, external_requests=0, purchases_eur=0)
    try:
        floor = common_floor(review)
        require(floor.shape == (review["quarters"], len(book.names)) and np.isfinite(floor).all()
                and floor.min() >= 0, "Invalid reserve")
        with (root/"minimum.npy").open("xb") as file:
            np.save(file, floor, allow_pickle=False)
        receipt = dict(**seal(review), sha256=_sha256(root/"minimum.npy"), stores=book.names)
        write(root/"manifest.json", receipt)
        timing["completed"] = True
        print("Common reserve", receipt["sha256"])
    except Exception as exc:
        timing.update(error=str(exc), kind=type(exc).__name__)
        raise
    finally:
        timing["seconds"] = round(perf_counter()-begun, 3)
        write(root/"cost.json", timing)


def read_floor(name, digest, review, book):
    root = destination(name)
    file = root/"minimum.npy"
    expected = dict(**seal(review), sha256=digest, stores=book.names)
    require(expected == json.loads((root/"manifest.json").read_bytes()) and
            json.loads((root/"cost.json").read_bytes())["completed"] and _sha256(file) == digest,
            "Different reserve calculation")
    floor = np.load(file, mmap_mode="r", allow_pickle=False)
    require(floor.shape == (review["quarters"], len(book.names)), "Incomplete reserve")
    return floor


def effective(common, block, initial, efficiency):
    """Reconcile the dated floor once using the current path's opening. Never modify opening or raw reserve."""
    minimum = common.copy()
    amount = _reconcile_storage_roundoff(minimum, block["maximum_energy_mwh"], block["inflow_mw"],
                                         block["charge_limit_mw"], initial, efficiency)
    require(np.all(minimum <= common) and (common-minimum <=
            STORAGE_CARRY_ROUNDOFF_MWH + 80*np.spacing(np.maximum(1., common))).all(),
            "Invalid reserve correction")
    return minimum, float(amount)


def verify_floor(common, block, efficiency):
    expected, amount = effective(common, block, block["initial_mwh"], efficiency)
    require(np.array_equal(expected, block[FLOOR]), "Different reserve, opening state or rounding rule")
    return amount


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    prepare(parser.parse_args().name)
