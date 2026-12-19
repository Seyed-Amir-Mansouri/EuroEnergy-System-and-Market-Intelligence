"""Verify the G05 price-driver ledger against both local March panels."""

import argparse
from time import perf_counter

from scripts import scenario_drivers as drivers
from scripts.hydro_ledger import require
from scripts.hydro_scorecard import load
from euroenergy.validation_archive import write


REPORT = drivers.BENCH/"scenario-drivers-v1.json"
RUN = drivers.ROOT/"run-01"
PIN = "d5582c1cfb810aebc5a1ddca3275f8ddeac7b2fe2a9065648cf50e58472cb63f"


def verified(root=RUN):
    plan = load(drivers.LOCK)
    require(drivers.fingerprint(drivers.LOCK) == PIN and drivers.plan() == plan, "Changed March registration")
    results = {}
    for key, sources in plan["panels"].items():
        result = load(root/(key+".json"))
        timing = load(root/(key+"-cost.json"))
        require(timing["complete"] and timing["seconds"] > 0 and
                result == drivers.ledger(key, root/key, sources), "March result differs from original evidence")
        require(result["original_differences"]["simulated_price_eur_per_mwh"] == 0, "Different baseline price")
        results[key] = result
    return dict(schema_version=1, use=plan["use"], dates=plan["dates"], lock=PIN,
                quarters=672, cases_per_panel=14, controls_reproduced=True, panels=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=drivers.Path, default=RUN)
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    started = perf_counter()
    actual = verified(args.root)
    if args.record:
        require(args.root == RUN, "Only the original cost record is eligible")
        actual["cost_seconds"] = {k: load(RUN/(k+"-cost.json"))["seconds"] for k in drivers.PANELS}
        actual["cost_seconds"]["verification"] = round(perf_counter()-started, 3)
        write(REPORT, actual)
    expected = load(REPORT)
    costs = expected.pop("cost_seconds")
    for key in drivers.PANELS:
        require(costs[key] == load(RUN/(key+"-cost.json"))["seconds"], "Different archived replay cost")
    actual.pop("cost_seconds", None)
    require(actual == expected, "Driver ledger mismatch")
    print(REPORT.name, drivers.fingerprint(REPORT))
