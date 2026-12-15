"""Cross-check March French generating units and screen transformer-dependent voltage assignments."""

import argparse
import json
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

import numpy as np
import pandas as pd

from euroenergy import entsoe_evidence as api
from euroenergy import physical_registry as physical
from euroenergy import zone_configuration as configuration
from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.french_unit_sources import DAYS, DATES, ROOT, TERMS, queries, registers
from euroenergy.grid_routing import GridRouting
from euroenergy.nordic_archive import CLOCK
from euroenergy.nordic_replay import REFERENCE
from euroenergy.routing_inventory import verified
from euroenergy.source_contract import digest
from euroenergy.sources import _sha256
from euroenergy.swiss_unit_inventory import _field, _span
from euroenergy.zonal_inputs import _actual_blocks


RECEIPT = "b64900c9718eb49e7d18be57bbf12beeca9b6e98f2dd6a93c31445e577b12139"
REGISTRY = Path("docs/benchmarks/march-2026-physical-registry.json")
REGISTRY_SHA = "3b7d43f1398257e1bc1470a96e1efe3f012a4015a5db3d7b732f1a20bd37dbe7"
CANDIDATES = "4cfee5aa0195ab24024ce044380f8fd7ab31e72bc52e5894c15c007a31283b16"
OUTAGE_REPORT = Path("docs/benchmarks/march-2026-french-nuclear.json")
OUTAGE_SHA = "f7005303fba7f6e943988ff2f586c9827a823b2fc34c320f6b06c47ad34b1c9c"
ZONE = BIDDING_ZONE_EIC["FR"]


def register(root, sources):
    snapshots, evidence = [], {}
    for (name, query), day in zip(registers(), DATES, strict=True):
        row = sources[name]
        path = root/name
        if (row["request"] != query or row["source"] != api.API_URL or row["terms"] != TERMS
                or row["status"] != 200 or "issue" in row or _sha256(path) != row["sha256"]
                or not physical.END <= api._utc(row["created_utc"]) <= api._utc(row["received_utc"])):
            raise ValueError("Invalid A95 French source")
        versions, selected, counts = configuration.snapshot(path.read_bytes(), "FR", day, row)
        snapshots.append((versions, selected))
        evidence[day] = counts
    active, changes = configuration.stable_period(snapshots[0][1], snapshots[1][1], snapshots[0][0])
    nuclear = [r for r in active.values() if r["technology"] == "B14"]
    if any(changes.values()) or any(configuration.capacity_issues(r) or len(r["units"]) != 1 for r in nuclear):
        raise ValueError("Different March coverage or unreconciled nuclear plant")
    units = {key: plant for plant in nuclear for key in plant["units"]}
    if len(units) != len(nuclear) or len(units) != 57:
        raise ValueError("Missing or repeated nuclear unit")
    return units, {"endpoints": evidence, "effective_changes": changes, "nuclear": configuration.values(nuclear)}


def unit_day(raw, units, clock):
    root = ElementTree.fromstring(raw)
    if (_field(root, "type") != "A73" or _field(root, "process.processType") != "A16"
            or not _span(root, "time_Period.timeInterval", clock[0], clock[-1]+api.STEP)):
        raise ValueError("Unexpected day or process in French A73")
    blocks, seen = {}, set()
    for series in root.findall("{*}TimeSeries"):
        serial = _field(series, "mRID")
        uid = configuration._identifier(series, "MktPSRType/{*}PowerSystemResources/{*}mRID")
        direction = [k for k in ("in", "out") if series.find("{*}"+k+"BiddingZone_Domain.mRID") is not None]
        if (serial in seen or len(direction) != 1 or uid not in units
                or configuration._identifier(series, direction[0]+"BiddingZone_Domain.mRID") != ZONE
                or configuration._identifier(series, "registeredResource.mRID") != units[uid]["resource_eic"]
                or _field(series, "MktPSRType/{*}PowerSystemResources/{*}name") != units[uid]["units"][uid]["name"]
                or _field(series, "MktPSRType/{*}psrType") != "B14" or _field(series, "businessType") != "A01"
                or _field(series, "objectAggregation") != "A06" or _field(series, "curveType") != "A03"):
            raise ValueError("Wrong French unit, direction, curve or resource")
        seen.add(serial)
        values = _actual_blocks(series, clock)
        values = pd.DataFrame({"mw": values, "producing_direction": direction[0] == "in"})
        blocks.setdefault(uid, []).append(values)
    if set(blocks) != set(units):
        raise ValueError("Different French A73 resource set")
    output, signs = {}, {}
    for key in sorted(blocks):
        combined = pd.concat(blocks[key], verify_integrity=True).sort_index()
        if not combined.index.equals(clock):
            raise ValueError("Missing French unit measurement")
        output[key], signs[key] = combined.mw, combined.producing_direction
    return pd.DataFrame(output), pd.DataFrame(signs)


def capture(root):
    path = root/"source-receipt.json"
    records = json.loads(path.read_bytes())
    if (_sha256(path) != RECEIPT or records["source"] != api.API_URL or records["terms"] != TERMS
            or records["forecast_eligible"] or records["usage"] != "validation_only"
            or set(records["registers"]) != set(dict(registers())) or set(records["files"]) != set(dict(queries()))):
        raise ValueError("Unreviewed French A73 or A95 receipts")
    units, evidence = register(root, records["registers"])
    days, segments = [], []
    for i, (name, query) in enumerate(queries()):
        receipt = records["files"][name]
        raw = api._checked_xml(root, name, query, receipt)
        if (receipt["native_resolutions"] != ["PT15M"] or not receipt["revision"]
                or not physical.END <= api._utc(receipt["created_utc"]) <= api._utc(receipt["retrieved_utc"])):
            raise ValueError("Invalid unit revision, clock or document timing")
        clock = pd.date_range(DAYS[i].tz_convert("UTC"), DAYS[i+1].tz_convert("UTC"), inclusive="left", freq="15min")
        mw, generation = unit_day(raw, units, clock)
        days.append((mw, generation))
        segments.append({"key": name, "quarters": len(clock), "generation_cells": int(generation.values.sum()),
                         "withdrawal_cells": int((~generation).values.sum()), "unit_order_sha256": digest(list(mw)),
                         "mw_sha256": api._values_digest(mw.values), "direction_sha256": digest(generation.values.tolist())})
    values, signs = (pd.concat(pieces, verify_integrity=True).loc[CLOCK] for pieces in zip(*days, strict=True))
    return units, values, signs, {**records, "receipt_sha256": RECEIPT, "register_audit": evidence, "segments": segments}


def crosswalk(units, registry, candidates):
    benchmark = verified(REGISTRY, REGISTRY_SHA)
    if json.loads((registry/"verified.json").read_bytes()) != benchmark:
        raise ValueError("Unverified physical registry")
    assets = physical.checked(registry/"assets.csv", benchmark["exports"]["assets.csv"]["sha256"])
    assets = assets.loc[assets.cohort.eq("FR_DIRECT")].set_index("asset_id", verify_integrity=True)
    links = physical.checked(candidates, CANDIDATES, index_col="asset_eic")
    if set(assets.index) != set(links.index) or set(units)-set(assets.index):
        raise ValueError("Unmatched French registry IDs")
    result = []
    for key in sorted(units):
        plant, asset, link = units[key], assets.loc[key], links.loc[key]
        if (asset.asset_eic != key or asset.site_id != link.site_id or link.category != "Nucléaire"
                or not asset.bidding_zone_eic == plant["control_area_eic"] == ZONE
                or link.installed_mw != asset.capacity_mw or asset.capacity_mw != plant["capacity_mw"]
                or asset.forecast_eligible or asset.dispatch_eligible):
            raise ValueError("Changed resource, capacity, geography or eligibility")
        result.append({"unit_eic": key, "resource_eic": plant["resource_eic"], "zone_eic": ZONE,
                       "effective_date": plant["effective_date"], "site_id": asset.site_id, "mw": asset.capacity_mw,
                       "registry_kv": plant["voltage_kv"], "rte_kv": link.voltage,
                       "candidate_bus": asset.candidate_bus, "evidence": asset.bus_evidence,
                       "confirmed_injection": False, "forecast_eligible": False})
    return pd.DataFrame(result).set_index("unit_eic", verify_integrity=True)


def response(buses, branches, low, high, transformer, positions):
    """Balanced AC voltage transfer, with zero pre-existing flow and fixed converter schedules."""
    routing = GridRouting(SimpleNamespace(buses=buses, branches=branches))
    shift = pd.Series(0., index=buses.index)
    if low not in shift or high not in shift or low == high:
        raise ValueError("Missing voltage endpoint")
    shift[low], shift[high] = 1., -1.
    flow = np.zeros(len(branches))
    flow[routing.ac] = routing.passive_flows(shift.values)
    errors = routing.audit(flow, shift.values)
    ratio = abs(flow)/routing.ratings
    maximum = float(1./ratio.max())
    fraction = abs(float(flow[branches.index.get_loc(transformer)])) if transformer in branches.index else 0.
    return {"transfer_bound_mw": maximum, "transformer_fraction": fraction, "unit_transfer_residuals_mw": errors,
            "peak_loading_fraction": float(ratio.max()*positions.max()),
            "quarters_above_bound": int((positions > maximum+1e-6).sum())}


def voltage_study(units, net, registry, reference):
    benchmark = verified(REGISTRY, REGISTRY_SHA)
    pressure = physical.checked(registry/"candidate-buses.csv", benchmark["exports"]["candidate-buses.csv"]["sha256"])
    focus = pressure[pressure.other_excess_mw.gt(1e-6)]
    if len(focus) != 1 or focus.iloc[0].cohort != "FR_DIRECT":
        raise ValueError("Different incident rating screen")
    bus = focus.iloc[0].candidate_bus
    selected = units.loc[units.candidate_bus.eq(bus)]
    if (len(selected) != focus.iloc[0].assets or set(selected.site_id) != {"TRI.P"}
            or not selected.rte_kv.eq(225).all() or not selected.registry_kv.eq(225).all()
            or selected.mw.sum() != focus.iloc[0].candidate_mw):
        raise ValueError("Unreconciled voltage or generating-unit selection")
    positions = net[selected.index].sum(axis=1).clip(lower=0.)
    folder = reference/"joint"
    buses = physical.checked(folder/"grid_redispatch.csv", physical.BUSES, index_col="bus_id")
    branches = physical.checked(folder/"grid_branches.csv", physical.GRID_HASH, index_col="branch")
    links = branches.loc[branches.kind.eq("transformers") & (branches.bus0.eq(bus) | branches.bus1.eq(bus))]
    if len(links) != 1:
        raise ValueError("Unexpected transformer count")
    transformer = links.index[0]
    high = next(k for k in (links.iloc[0].bus0, links.iloc[0].bus1) if k != bus)
    if buses.at[bus, "voltage"] != 225 or buses.at[high, "voltage"] != 400:
        raise ValueError("Unexpected candidate voltage pair")
    direct = float(focus.iloc[0].other_incident_mw)
    return {"site": "TRI.P", "units": len(selected), "installed_mw": float(selected.mw.sum()),
            "metered_basis": "signed_A73_at_candidate_site", "peak_reported_mw": float(positions.max()),
            "other_incident_mw": direct, "transformer_rating_mw": float(links.iloc[0].rating_mw),
            "above_other_incident_quarters": int((positions > direct).sum()),
            "above_other_incident_mwh": float((positions-direct).clip(lower=0.).sum()/4),
            "as_modeled": response(buses, branches, bus, high, transformer, positions),
            "without_transformer": response(buses, branches.drop(index=transformer), bus, high, transformer, positions)}


def excess_stats(produced, limits, ratings):
    if (not limits.index.equals(produced.index) or not limits.columns.equals(produced.columns)
            or not ratings.index.equals(limits.columns) or not np.isfinite(limits.values).all()
            or not np.isfinite(produced.values).all() or not np.isfinite(ratings.values).all()
            or limits.lt(0.).any().any() or produced.lt(0.).any().any() or (limits-ratings).gt(1e-6).any().any()):
        raise ValueError("Invalid production or misaligned notice ceilings")
    total = (produced-limits).clip(lower=0.)
    # Split the difference at the register rating so above-nameplate output is never charged twice.
    restricted = total - (produced-ratings).clip(lower=0.)
    if restricted.values.min() < -1e-6:
        raise ValueError("Negative within-rating excess")
    return {"cells": produced.size, "above_limit_cells": int(total.gt(1e-6).values.sum()),
            "above_limit_mwh": float(total.values.sum()/4),
            "within_rating_excess_mwh": float(restricted.values.sum()/4),
            "within_rating_excess_cells": int(restricted.gt(1e-6).values.sum()),
            "positive_at_zero_limit": int((limits.eq(0.) & produced.gt(1e-6)).values.sum()),
            "positive_at_zero_limit_mwh": float(produced.where(limits.eq(0.), 0.).values.sum()/4)}


def outage_checks(folder, produced, net, ratings, reference):
    proof = verified(OUTAGE_REPORT, OUTAGE_SHA)
    if not proof["identical_files_and_scores"] or proof["march_comparison_sha256"] != physical.MARCH:
        raise ValueError("Unexpected prior outage experiment")
    total = physical.checked(folder/"limits.csv", proof["inputs"]["limits_sha256"], parse_dates=["utc_start"],
                             index_col="utc_start", float_precision="round_trip")
    if not total.index.equals(net.index):
        raise ValueError("Mismatched aggregate outage clock")
    result = {}
    for case, record in proof["cases"].items():
        dispatch = physical.checked(folder/case/"dispatch.csv", record["files"]["dispatch"],
                                    parse_dates=["utc_start"], index_col="utc_start", usecols=["utc_start", "FR/Nuclear"])
        scheduled = dispatch["FR/Nuclear"]
        if (not scheduled.index.equals(net.index) or not np.isfinite(scheduled).all()
                or case == "reference" and not np.allclose(reference, scheduled, rtol=0., atol=1e-5)):
            raise ValueError("Different nuclear offer or clock")
        gap = scheduled-net.sum(axis=1)
        row = {"generation_mae_mw": float(gap.abs().mean()), "bias_mw": float(gap.mean()),
               "quarters_above_signed_output": int(gap.gt(1e-6).sum())}
        if case != "reference":
            sha = proof["inputs"]["cases"][case]["units_sha256"]
            limits = physical.checked(folder/(case+"-units.csv"), sha,
                                      parse_dates=["utc_start"], index_col="utc_start", float_precision="round_trip")
            # The pinned notice table is sparse. Restore the original offer assumption only
            # for cells without an applied notice and reproduce the archived aggregate.
            effective = limits.fillna(ratings)
            count = int(limits.notna().values.sum())
            if (count != proof["inputs"]["cases"][case]["unit_quarters_with_notice"]
                    or not np.allclose(effective.sum(axis=1), total[case], rtol=0., atol=1e-6)):
                raise ValueError("Different notice mask or aggregate ceiling")
            row["unit_ceiling_check"] = dict(excess_stats(produced, effective, ratings), notice_cells=count)
        result[case] = row
    return result


def run(registry, candidates, outages, output, root=ROOT/"capture-01", reference=REFERENCE):
    units, mw, generation, evidence = capture(root)
    links = crosswalk(units, registry, candidates)
    if not links.index.equals(mw.columns) or not mw.index.equals(CLOCK) or not generation.index.equals(CLOCK):
        raise ValueError("Different French unit order or times")
    net = mw.where(generation, -mw)
    produced, withdrawn = mw.where(generation, 0.), mw.where(~generation, 0.)
    if not (produced-withdrawn).equals(net):
        raise ValueError("Directional balance changed")
    above = (produced-links.mw).clip(lower=0.)
    linked = links.loc[links.candidate_bus.notna()]
    mismatch = links.registry_kv.ne(links.rte_kv)
    market = reference/"comparison.json"
    if _sha256(market) != physical.MARCH:
        raise ValueError("Unverified reference market")
    sha = json.loads(market.read_bytes())["results"]["joint"]["sha256"]["generation_dispatch.csv"]
    dispatch = physical.checked(reference/"joint/generation_dispatch.csv", sha, parse_dates=["utc_start"])
    scheduled = dispatch.loc[dispatch.offer.eq("FR/Nuclear")].set_index("utc_start", verify_integrity=True).generation_mw
    if not scheduled.index.equals(CLOCK) or not np.isfinite(scheduled).all():
        raise ValueError("Missing reference generation")
    error = scheduled-net.sum(axis=1)
    output.mkdir(parents=True, exist_ok=False)
    files = {}
    for key, frame in (("unit-links", links), ("mw", mw), ("generation-direction", generation)):
        path = output/(key+".csv")
        frame.to_csv(path, lineterminator="\n", index_label="unit_eic" if key == "unit-links" else "utc_start")
        files[path.name] = _sha256(path)
    report = {"schema_version": 1, "forecast_eligible": False, "usage": "historical_validation_only",
              "registry_sha256": REGISTRY_SHA, "rte_candidates_sha256": CANDIDATES, "sources": evidence,
              "quarters": len(CLOCK), "units": len(links), "capacity_mw": float(links.mw.sum()),
              "site_codes": links.site_id.nunique(), "candidate_buses": linked.candidate_bus.nunique(),
              "candidate_units": len(linked), "candidate_mw": float(linked.mw.sum()), "confirmed_injections": 0,
              "voltage_disagreement_units": int(mismatch.sum()), "voltage_disagreement_mw": float(links.mw[mismatch].sum()),
              "candidate_voltage_disagreements": int(mismatch.loc[linked.index].sum()),
              "reference_generation_mwh": float(scheduled.sum()/4), "above_nameplate_cells": int((above > 1e-6).sum().sum()),
              "units_above_nameplate": int((above > 1e-6).any().sum()), "excess_mwh": float(above.values.sum()/4),
              "production_cells": int(generation.values.sum()), "withdrawal_cells": int((~generation).values.sum()),
              "production_mwh": float(produced.values.sum()/4), "withdrawal_mwh": float(withdrawn.values.sum()/4),
              "signed_mwh": float(net.values.sum()/4), "candidate_signed_mwh": float(net[linked.index].values.sum()/4),
              "reference_minus_signed_mae_mw": float(error.abs().mean()), "reference_minus_signed_bias_mw": float(error.mean()),
              "outage_report_sha256": OUTAGE_SHA,
              "outage_cases": outage_checks(outages, produced, net, links.mw, scheduled),
              "voltage_screen": voltage_study(links, net, registry, reference), "files": files}
    with (output/"verified.json").open("x", encoding="utf-8", newline="\n") as out:
        json.dump(report, out, indent=2, allow_nan=False)
        out.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("registry", "candidates", "outages", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    run(**vars(parser.parse_args()))
