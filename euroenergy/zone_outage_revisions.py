"""Identify displaced March restrictions across monthly archives and targeted Italian outage revisions."""

import argparse
from io import BytesIO
import json
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import numpy as np
import pandas as pd

from euroenergy.entsoe_outages import ARCHIVE_ITEM, FIELDS, NOTICE, _normalize_month
from euroenergy.entsoe_schedule import API_URL
from euroenergy.french_nuclear import MONTHS
from euroenergy.outage_revision_archive import capture
from euroenergy.outage_revision_audit import reconcile
from euroenergy.outage_revision_evidence import parse_document
from euroenergy.zone_outage_audit import (
    BIDDING_ZONE_EIC, CLOCK, DAY, OUTAGES, ZONES, _sha256, active, calculate, digest, read_notices, read_register, versions,
)


ROOT = Path("data/raw/entsoe/priority-outage-2026")
JOBS = {
    "BA_IORmKRkL0qFtLhlreiA": "IT-Centre-South",
    "HvTzYjRz-EP1anUnyl6Ydw": "IT-North",
    "Nz706NOERpUQwAMOd9eL9A": "IT-Sicily",
    "W_dn-39thI5MXSMJ3EpKCA": "IT-Centre-South",
    "XA0kOuk_t_3n8hzKeo9ezw": "IT-Centre-South",
}
PIN = "4cbc24b79bc1497a5ae89823948b45eb5fee8d0ccd2135576ea8dd26671d53da"
SINGLE = Path("docs/benchmarks/march-2026-zone-outage-audit.json")
HASHES = {
    "2025_12": "d9b46827151f9dbdb6b1e18acf4c8191d92b80f0a1951b145b981847c9f47d17",
    "2026_01": "29cfbd2cc3cbfec9843936f197a248710c759b2449055610b22385ff20bae5dc",
    "2026_02": "041c5751d74fea5b5517c582047725fb2acd830f3e3a814b41d5eafe3f7732d2",
    "2026_03": "c390323b25b306f2e5b4edef73b2f110d37df6e5992288b2d5f379942c1bd892",
    "2026_04": "d16a7a690fbc98801c064e7fbed37f14fe279f12177961b2e6cdc2ea4c58be37",
    "2026_05": "e3327d7382820c8cd3b58a98cca625e3dcf817c17655044ca7ae5bb17a5c037d",
}


def requests_for(pages):
    queries = {}
    for key, zone in JOBS.items():
        spec = {"documentType": "A80", "mRID": key, "BiddingZone_Domain": BIDDING_ZONE_EIC[zone],
                "periodStart": "202601010000", "periodEnd": "202701010000"}
        if not pages:
            queries[f"{zone}-2026-{key}"] = spec
        elif zone == "IT-North":
            for offset in (0, 200):
                queries[f"{zone}-{offset}"] = {**spec, "offset": offset}
    return queries


def documents(root):
    receipts, result = {}, {}
    for name in ("batch-01", "pages-01"):
        folder = root/name
        for key, query in requests_for(name == "pages-01").items():
            f = folder/(key+".json")
            receipts[f.relative_to(root).as_posix()] = _sha256(f)
            log = json.loads(f.read_bytes())
            payload = f.with_suffix(".raw")
            if (log["source"] != API_URL or log["request"] != query or log["forecast_eligible"] is not False
                    or _sha256(payload) != log["sha256"]):
                raise ValueError("Unverified A80 request or response")
            forced = JOBS[query["mRID"]] == "IT-North"
            if forced and name == "batch-01":
                message = ElementTree.fromstring(payload.read_bytes()).findtext("{*}Reason/{*}text")
                if log["http_status"] != 400 or "(209) exceeds the allowed maximum (200)" not in message:
                    raise ValueError("Different paging requirement")
                continue
            if log["http_status"] != 200 or "issue" in log:
                raise ValueError("Failed A80 request")
            with ZipFile(payload) as z:
                if not 0 < len(z.namelist()) <= 200 or len(set(z.namelist())) != len(z.namelist()):
                    raise ValueError("Invalid A80 page")
                for member in z.infolist():
                    if not member.filename.endswith(".xml") or member.file_size > 1_000_000:
                        raise ValueError("Unexpected A80 member")
                    row = parse_document(z.read(member), query, forced=forced)
                    identity = (row["instance_code"], row["version"])
                    if identity in result:
                        raise ValueError("Repeated revision across A80 pages")
                    result[identity] = row
    if digest(receipts) != PIN or len(result) != 224:
        raise ValueError("Different A80 capture or incomplete pages")
    return result


def additional_months(march):
    """Only import records whose notice identifiers appear in the March 18-zone panel."""
    wanted = {k.encode() for k in march.instance_code}
    areas = {BIDDING_ZONE_EIC[z]: z for z in ZONES}
    tables = [march]
    for month in MONTHS:
        path = OUTAGES.parent/f"{month:%Y_%m}_{ARCHIVE_ITEM}.zip"
        if _sha256(path) != HASHES[month.strftime("%Y_%m")]:
            raise ValueError("Unexpected monthly archive")
        if path == OUTAGES:
            continue
        with ZipFile(path) as archive, archive.open(path.stem+".csv") as stream:
            header = stream.readline()
            if header.decode("utf-8-sig").split("\t")[0] != "InstanceCode":
                raise ValueError("Expected instance codes in first column")
            selected = b"".join(line for line in stream if line.split(b"\t", 1)[0] in wanted)
        source = pd.read_csv(BytesIO(header+selected), sep="\t", encoding="utf-8-sig", dtype="string",
                             keep_default_na=False, usecols=[*FIELDS, "AreaCode", "AreaTypeCode", "AssetType", "OldVersion"])
        source = source.loc[source.AreaCode.isin(areas) & source.AreaTypeCode.eq("BZN")].copy()
        source["zone"] = source.AreaCode.map(areas)
        frame = _normalize_month(source, path)
        if (frame.segment_start_utc.lt(month).any() or frame.segment_end_utc.gt(month+pd.offsets.MonthBegin()).any()
                or not frame.instance_code.isin(march.instance_code).all()):
            raise ValueError("Unexpected delivery or identifier in adjacent archive")
        tables.append(frame)
    return pd.concat(tables, ignore_index=True)


def displaced_history(history, extra):
    """Creation time can displace an old record only in the explicitly labeled sensitivity."""
    added = []
    for doc in extra:
        if doc["outage_start_utc"] < CLOCK[-1]+pd.Timedelta(minutes=15) and doc["outage_end_utc"] > CLOCK[0]:
            raise ValueError("Incoming revision overlaps the study")
        added.append({"instance_code": doc["instance_code"], "version": doc["version"],
                      "published_at_utc": doc["created_utc"]+pd.Timedelta(seconds=1), "status": "Outside"})
    return pd.concat([history, pd.DataFrame(added)], ignore_index=True).sort_values(NOTICE)


def run(folder, root, output):
    panels = read_register(folder)
    march = read_notices()
    one = versions(march)
    full = additional_months(march)
    six = versions(full)
    last = six.drop_duplicates("instance_code", keep="last")
    targets = last.loc[last.OldVersion.eq("true")]
    if dict(zip(targets.instance_code, targets.zone, strict=True)) != JOBS:
        raise ValueError("Changed superseded identities")
    chosen = pd.concat([active(march, six, day, "previous_midnight") for day in CLOCK.normalize().unique()])
    details = full.loc[full.instance_code.isin(JOBS)]
    extra, api = reconcile(details, chosen, set(JOBS), documents(root), pd.DataFrame({"utc_start": CLOCK}))
    gaps = {code: sorted(set(range(1, int(g.version.max())+1))-set(g.version))
            for code, g in six.groupby("instance_code") if len(g) < g.version.max()}
    if any(v != list(range(1, len(v)+1)) for v in gaps.values()):
        raise ValueError("Found an interior gap in notice revisions")
    report = {"schema_version": 1, "forecast_eligible": False, "quarters": len(CLOCK),
              "purpose": "historical_mapping", "months": HASHES, "receipts_sha256": PIN, "register_sha256": digest(panels[-1]),
              "march_versions": len(one), "six_month_versions": len(six), "six_month_segments": len(full),
              "notices": len(last), "only_superseded_in_six": len(targets), "missing_prefixes": gaps,
              "missing_prefixes_applied": sorted(set(gaps) & set(chosen.instance_code)), "api": api, "cases": {}}
    profiles = {}
    for name, history in (("march", one), ("six_months", six), ("creation_sensitivity", displaced_history(six, extra))):
        values, stats = calculate(march, history, panels, "previous_midnight")
        profiles[name] = values[:, :, 0]
        if name == "march" and stats != json.loads(SINGLE.read_bytes())["cases"]["previous_midnight"]:
            raise ValueError("Original single-month result changed")
        report["cases"][name] = stats
    for name, previous in (("six_months", "march"), ("creation_sensitivity", "six_months")):
        change = profiles[name]-profiles[previous]
        report["cases"][name].update(changed_zone_quarters=int((abs(change)>1e-6).sum()),
                                     difference_mwh=round(float(change.sum()/4), 6))
    output.mkdir(parents=True, exist_ok=False)
    for name, profile in profiles.items():
        pd.DataFrame(profile, index=CLOCK, columns=ZONES).to_csv(output/(name+".csv"), index_label="utc_start", lineterminator="\n")
    report["files"] = {p.name: _sha256(p) for p in sorted(output.glob("*.csv"))}
    with (output/"verified.json").open("x", encoding="utf-8", newline="\n") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--capture", choices=("initial", "pages"))
    args = parser.parse_args()
    if args.capture:
        capture(args.output, requests_for(args.capture == "pages"))
    elif args.folder:
        run(args.folder, args.root, args.output)
    else:
        parser.error("Provide --folder or --capture")
