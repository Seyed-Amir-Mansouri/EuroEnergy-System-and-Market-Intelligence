"""Recheck the GB archive clocks and reproduce the five original national input panels offline."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.british_settlement import demand_series, generation_versions
from euroenergy.entsoe_evidence import _values_digest
from euroenergy.history import GB_FUELS, _gb_history
from euroenergy.nordic_plan import INHERITED_PLAN, read_nordic_plan
from euroenergy.replay_archive import verify_replay_sources
from euroenergy.source_contract import digest
from euroenergy.sources import market_folder
from euroenergy.validation_plan import read_plan


# Digest of UTC bounds, column names and 67,200 input values before UTC version selection.
BASELINE = "6fa38e852b24f39b76fbec3ceac67b61695729e09a1d350af769fcbd6855ff49"


def audit(root):
    periods = {"march": {"calibration_start": "2026-03-16T00:00Z", "end_exclusive": "2026-03-30T00:00Z"}}
    periods.update({k: v for k, v in read_plan(INHERITED_PLAN)["windows"].items() if v["role"] == "independent"})
    periods.update(read_nordic_plan()["windows"])
    reports, inputs = {}, {}
    for window, span in periods.items():
        start, stop = span["calibration_start"], span["end_exclusive"]
        clock = pd.date_range(start, stop, freq="15min", inclusive="left")
        folder = market_folder(root, start, stop)
        archive = verify_replay_sources(root, start, stop, separate_prices=window != "march")
        records = {r["source_id"]: r for r in archive["sources"] if r["source_id"].startswith("gb/")}
        if (set(records) != {"gb/demand.json", "gb/generation.json"}
                or any(r["status"] != "available" or r["missing_timestamp_quarters"] != 0
                       or r["unit"] != "MW" or r["native_minutes"] != 30 for r in records.values())):
            raise ValueError(f"Different or incomplete GB input for {window}")
        demand = json.loads((folder / "gb/demand.json").read_bytes())["result"]["records"]
        load = demand_series(demand).reindex(clock[::2])
        rows = generation_versions(json.loads((folder / "gb/generation.json").read_bytes()))
        rows = rows.loc[rows.startTime.isin(clock[::2])]
        selected = rows.sort_values("publishTime").drop_duplicates(["startTime", "fuelType"], keep="last")
        panel = selected.pivot(index="startTime", columns="fuelType", values="generation")
        if (not panel.index.equals(load.index) or panel.isna().any().any() or load.isna().any()
                or len(panel.columns) != 20):
            raise ValueError("Missing or different half-hourly GB fuel or interconnector panel")
        local = load.index.tz_convert("Europe/London").tz_localize(None)
        offsets = (selected.publishTime-selected.startTime).dt.total_seconds()
        late = selected.loc[offsets > 1800].groupby("startTime").publishTime
        frame, native = _gb_history(folder, clock)
        if (native != 30 or not frame.index.equals(clock)
                or not np.array_equal(frame.iloc[::2].to_numpy(), frame.iloc[1::2].to_numpy())
                or not np.array_equal(frame.Load.iloc[::2].values, load.values)):
            raise ValueError("Different native support or changed national demand")
        inputs[window] = {"columns": list(frame), "clock": [start, stop], "mw": _values_digest(frame)}
        reports[window] = {
            "start_utc": start, "end_exclusive_utc": stop, "manifest_sha256": archive["manifest_sha256"],
            "files_sha256": {k: v["sha256"] for k, v in records.items()},
            "native_half_hours": len(load), "repeated_local_half_hours": int(local.duplicated().sum()),
            "mapped_fuel_codes": sorted(set(panel) & GB_FUELS.keys()),
            "excluded_codes": sorted(set(panel) - GB_FUELS.keys()),
            "fuelhh_selected_rows": len(selected), "additional_versions": len(rows)-len(selected),
            "published_after_interval_end": int(offsets.gt(1800).sum()),
            "late_publications": [{"delivery_start_utc": t.isoformat(), "rows": len(group),
                                   "earliest_utc": group.min().isoformat(), "latest_utc": group.max().isoformat()}
                                  for t, group in late],
            "min_seconds_from_delivery_start": int(offsets.min()), "max_seconds_from_delivery_start": int(offsets.max()),
            "replay_quarters": len(frame), "replay_values": int(frame.size), "replay_mw_sha256": inputs[window]["mw"],
        }
    if digest(inputs) != BASELINE:
        raise ValueError("Current GB inputs differ from the original five archived panels")
    return {"schema_version": 1, "unit": "MW", "use": "Historical replay", "forecast_eligible": False,
            "original_publication_and_revisions_verified": False, "terms": "review_provider_terms",
            "previous_commit": "594090e", "replay_columns": inputs["march"]["columns"],
            "previous_inputs_sha256": BASELINE, "reproduced_inputs_sha256": digest(inputs), "windows": reports}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.data)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(result, out, indent=2, allow_nan=False)
        out.write("\n")
    print(sum(r["replay_values"] for r in result["windows"].values()), result["reproduced_inputs_sha256"])
