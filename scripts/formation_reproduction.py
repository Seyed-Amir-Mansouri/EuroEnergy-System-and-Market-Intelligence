"""Independently reconstruct the nominated historical inputs and verify all six solved panels."""

import argparse
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import subprocess

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.planning_window_audit import ORIGINAL
from euroenergy.routing_inventory import verified
from euroenergy.sources import _sha256
from euroenergy.validation_archive import write
from scripts.formation_balance import belt_errors, belt_frame, reconcile
from scripts.formation_clearing import clear
from scripts.formation_development import diagnostics, signature, unexplained
from scripts.formation_inputs import BASE, WEEKS, load
from scripts.formation_panel import measurements, score
from scripts.formation_plan import SHA, digest
from scripts.formation_selection import rank, read
from scripts.register_validation import design
from scripts.validation_controls import development_window
from scripts.verify_foundation import BENCH, require


FROZEN = "0400d6b22e6f7770035c996083e3c8c6c4da276bc8d02337be3b617b3954c5a0"
CHOICE = "water_median"
NORWAY = tuple(f"NO{i}" for i in range(1, 6))
WEEK = pd.Timedelta(days=7)
QUARTER = pd.Timedelta(minutes=15)


def nomination():
    record = verified(BENCH/"formation-development-v1.json", FROZEN)
    require(record["registration_sha256"] == SHA and record["ranking"]["development_choice"] == CHOICE
            and not record["eligible_to_score"] and not record["all_entrant_lock"], "Changed nomination")
    return record


def source_tree(commit):
    """Fingerprint committed source bytes, checking the same files in the checkout with LF line endings."""
    def git(*args, stdin=None):
        return subprocess.check_output(["git", *args], input=stdin)

    tree = git("rev-parse", commit+"^{tree}").decode().strip()
    entries = git("ls-tree", "-r", "-z", tree, "--", "euroenergy", "scripts").split(b"\0")
    files = {}
    for entry in filter(None, entries):
        metadata, raw_name = entry.split(b"\t", 1)
        mode, kind, oid = metadata.split()
        name = raw_name.decode("utf-8")
        if name.endswith(".py"):
            require(mode in (b"100644", b"100755") and kind == b"blob", "Indirect source file")
            files[name] = oid
    require("euroenergy/clearing.py" in files, "Missing market source")
    blobs = git("cat-file", "--batch", stdin=b"\n".join(files.values())+b"\n")
    cursor, hashes = 0, {}
    for name, oid in files.items():
        end = blobs.index(b"\n", cursor)
        actual, kind, length = blobs[cursor:end].split()
        require(actual == oid and kind == b"blob", "Changed Git object")
        cursor = end+1+int(length)
        body = blobs[end+1:cursor].replace(b"\r\n", b"\n")
        require(Path(name).read_bytes().replace(b"\r\n", b"\n") == body, f"Source drift in {name}")
        hashes[name] = sha256(body).hexdigest()
        cursor += 1
    require(cursor == len(blobs), "Extra Git objects")
    return dict(commit=commit, git_tree=tree, source_sha256=digest(hashes), files=hashes)


def verify_trees(record):
    controls = source_tree(design()["control_commit"])
    candidate = source_tree(record["code_commit"])
    require(candidate["git_tree"] == record["code_git_tree"]
            and controls["files"].items() <= candidate["files"].items(), "Changed control code")
    return dict(controls=controls, candidate=candidate)


def prior_matrix(rows, start):
    """Consume only a completed historical 5 × 672 calibration panel, in UTC."""
    require(start.tzinfo is not None and start.utcoffset() == pd.Timedelta(0)
            and start.weekday() == 0 and start == start.normalize(), "Need Monday midnight UTC")
    development_window((start-WEEK).isoformat(), (start+WEEK).isoformat(), design())
    times = pd.date_range(start-WEEK, start, freq="15min", inclusive="left", name="utc_start")
    expected = pd.MultiIndex.from_product([times, NORWAY], names=["utc_start", "area"])
    index = pd.MultiIndex.from_frame(rows[["utc_start", "area"]])
    require(len(index) == len(expected) and index.is_unique and expected.isin(index).all()
            and rows.utc_end.eq(rows.utc_start+QUARTER).all(), "Mismatched prior time or area")
    require(rows.native_minutes.eq(15).all() and rows.unit.eq("EUR/MWh").all()
            and rows.bidding_zone_eic.eq(rows.area.map(BIDDING_ZONE_EIC)).all()
            and rows.sequence.eq("unnumbered").all(), "Wrong price product")
    values = rows.set_index(["utc_start", "area"]).value.reindex(expected).to_numpy(dtype=float)
    require(np.isfinite(values).all(), "Missing or non-finite prior price")
    return values.reshape(len(times), len(NORWAY))


def reconstruct(offers, original, capacity, prior):
    """Derive bids without demand, dispatch, scored prices, commodities or generation history."""
    require(offers.index.is_unique and prior.shape == (672, 5) and np.isfinite(prior).all()
            and original.shape == capacity.shape == (672, len(offers)), "Invalid candidate dimensions")
    result = original.copy().astype(float)
    for i, area in enumerate(NORWAY):
        key = area+"/B12"
        require(key in offers.index and offers.at[key, "country"] == "NO" and offers.at[key, "area"] == area
                and offers.at[key, "fuel"] == "Hydro water reservoir", "Unexpected B12 geography")
        column = offers.index.get_loc(key)
        require(np.ptp(capacity[:, column]) == 0 and capacity[0, column] > 0, "Invalid B12 capacity")
        # A separate order-statistic calculation for the exact even sample.
        ordered = np.sort(prior[:, i])
        result[:, column] = (ordered[335]+ordered[336])/2
    return result


def historical_inputs(ref, base):
    require(ref.case == "joint" and ref.week in WEEKS, "Different study controls")
    directory = (base/"market-geography/audited-march-2026" if ref.week == "march"
                 else base/ORIGINAL[ref.week][0]/ref.week)
    file = directory/"joint/native_prices.csv"
    pinned = ref.comparison["results"]["joint"]["sha256"]["native_prices.csv"]
    require(_sha256(file) == pinned, "Changed native calibration archive")
    frame = pd.read_csv(file, parse_dates=["utc_start", "utc_end"])
    chosen = frame.loc[frame.area.isin(NORWAY) & (frame.utc_start < ref.clock[0])]
    prior = prior_matrix(chosen, ref.clock[0])
    tables = {k: ref.values[k] for k in ("available_mw", "demand_mw", "lower_mw", "upper_mw")}
    tables["price"] = reconstruct(ref.offers, ref.values["price"], tables["available_mw"], prior)
    candidate = replace(ref, values=tables, actual=None, simulated=None)
    lineage = dict(native_price_sha256=pinned, prior_cells=prior.size, start=(ref.clock[0]-WEEK).isoformat(),
                   end_exclusive=ref.clock[0].isoformat(), eic={area: BIDDING_ZONE_EIC[area] for area in NORWAY},
                   ordered_values_sha256=sha256(prior.astype("<f8").tobytes()).hexdigest(),
                   aggregate_input_sha256=signature(candidate))
    return candidate, lineage


def reproduce(week, record, sources, root, base):
    current = record["windows"][week]
    original = sources[week][CHOICE]
    joint = load(week, "joint", base)
    candidate, lineage = historical_inputs(joint, base)
    require(lineage["aggregate_input_sha256"] == current["selected_input_sha256"] == original["input_sha256"]
            and current["comparison_sha256"] == joint.fingerprint, "Changed candidate inputs")
    solution, _ = clear(candidate)
    # Attach the outcome panel only after the solution has been computed.
    solved = replace(solution, actual=joint.actual)
    obs = measurements(joint, root, base)
    national = load(week, "national-eur", base)
    audit = reconcile(solved, check_control=False)
    require(joint.clean.sum() == 672-current["excluded_quarters"] and
            not (diagnostics(solved) & joint.clean).any(), "Changed clean sample")
    repeated = dict(dispatch=audit, diagnostic_quarters=int(diagnostics(solved).sum()),
                    all=score(solved, obs, np.ones_like(joint.clean)),
                    common_without_diagnostics=score(solved, obs, joint.clean),
                    belt=belt_errors(belt_frame(national, solved)), unexplained_shortage_mwh=unexplained(audit))
    for section, result in repeated.items():
        require(result == original[section], f"Different {week} candidate {section}")
    return dict(**lineage, checked_sections=sorted(repeated), scores_sha256=digest(repeated),
                diagnostic_exclusions=current["excluded_quarters"], quarters=len(joint.clock))


def run(root, base, folder, panel):
    record = nomination()
    trees = verify_trees(record)
    plan, sources, completed = read(folder, panel)
    require(record["source"] == completed and record["ranking"] == rank(plan, sources),
            "Different nomination evidence")
    weeks = {}
    for week in WEEKS:
        weeks[week] = reproduce(week, record, sources, root, base)
        print(week, "candidate inputs and both samples verified", flush=True)
    require(verify_trees(record) == trees, "Changed source during reproduction")
    return dict(schema_version=1, use="independent_historical_reconstruction", nomination_sha256=FROZEN,
                source_trees=trees, weeks=weeks, trial_eligible=False, candidate=CHOICE,
                configuration_sha256=record["ranking"]["configuration_sha256"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--base", type=Path, default=BASE)
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--panel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.root, args.base, args.folder, args.panel)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    write(args.output, result)
    print(_sha256(args.output))
