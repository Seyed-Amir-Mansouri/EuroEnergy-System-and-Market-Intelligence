"""Check G04 guidance files and reconcile every day to the prior 2050 daily archive."""

import argparse
import json
import re

import numpy as np

from euroenergy.clearing import VALUE_OF_LOST_LOAD
from euroenergy.routing_inventory import verified
from euroenergy.sources import _sha256
from scripts.hydro_guidance import PLAN, ROOT, SHA, TARGET, TARGET_SHA, match_2050, raw_receipt
from scripts.hydro_ledger import require
from scripts.hydro_reference import BENCH


RECORD = BENCH/"hydro-guidance-v1.json"
GUIDANCE_SHA = "344d9b06596f91677e399f0f3bfdff274c978e4c635ac66c993733a4c1adb1fd"


def read(name):
    require(re.fullmatch("[a-z0-9][a-z0-9-]{0,40}", name), "Unsafe guidance name")
    root = ROOT/name
    plan = verified(PLAN, SHA)
    record = verified(RECORD, GUIDANCE_SHA)
    require(record["manifest"] == json.loads((root/"manifest.json").read_bytes()) and
            record["manifest"]["plan"] == SHA and json.loads((root/"costs.json").read_bytes())["completed"],
            "Different or incomplete guidance study")
    prior = raw_receipt(TARGET, TARGET_SHA)
    names = plan["reservoirs"]
    curves = {}
    for label, year in plan["years_by_profile"].items():
        report = record["phases"][label]
        file = root/(label+".npz")
        require(report == json.loads((root/(label+".json")).read_bytes()) and report["year"] == year
                and report["sha256"] == _sha256(file), "Mismatched policy source")
        n = report["days"]
        with np.load(file, allow_pickle=False) as arrays:
            rates, levels = arrays["rates"], arrays["targets"]
            require(arrays["stores"].tolist() == names and rates.shape == (len(names), n)
                    and levels.shape == (len(names), n*96), "Wrong policy coverage")
        daily = levels.reshape(len(names), n, 96)
        active = np.zeros((n, 96), bool)
        active[:, -1] = True
        if year == 2050:
            active[-1, -1], active[-1, -5] = False, True
        require(np.isfinite(levels).all() and (levels >= 0).all() and not daily[:, ~active].any()
                and (rates >= 30).all() and (rates <= VALUE_OF_LOST_LOAD).all() and (rates[:, -1] == 30).all(),
                "Changed policy bounds or checkpoint timing")
        if year == 2050:
            match_2050(report, prior)
            archive = TARGET.parent/"daily-storage-values.npz"
            require(_sha256(archive) == prior["daily_archive_sha256"] == record["checks"]["prior_daily_archive_sha256"],
                    "Changed 2050 archive")
            with np.load(archive, allow_pickle=False) as old:
                ids = [old["stores"].tolist().index(k) for k in names]
                marginal = old["marginal_eur_per_mwh"][1:, ids]
                require(np.array_equal(old["stocks_mwh"][:, ids].T, daily[:, active])
                        and np.array_equal(np.clip(marginal, 30, VALUE_OF_LOST_LOAD).T, rates[:, :-1]),
                        "Unreconciled 2050 guidance")
        curves[label] = {k: (rates[j], levels[j]) for j, k in enumerate(names)}
    return curves


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    curves = read(parser.parse_args().name)
    print("G04 guidance verified for", len(curves), "phases")
