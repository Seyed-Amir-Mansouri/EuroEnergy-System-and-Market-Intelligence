"""Reconcile signed unit records with sparse outage ceilings using a second decimal calculation."""

import argparse
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path


PANEL = Path("docs/benchmarks/march-2026-french-unit-check.json")
SHA = "e7389f445a25767c5efe2c406f96a1b1e17aa39409ce24f247264d7d5d80daaa"
START = datetime(2026, 3, 23, tzinfo=timezone.utc)
ZERO = Decimal(0)


def read(path, sha, *, tracked=False):
    raw = path.read_bytes()
    if hashlib.sha256(raw.replace(b"\r\n", b"\n") if tracked else raw).hexdigest() != sha:
        raise ValueError(f"Different table {path.name}")
    return raw.decode("utf-8")


def rows(text, columns):
    reader = csv.DictReader(text.splitlines())
    if reader.fieldnames != ["utc_start", *columns]:
        raise ValueError("Different unit panel")
    table = list(reader)
    if len(table) != 672 or any(datetime.fromisoformat(row["utc_start"]) != START+timedelta(minutes=i*15)
                                for i, row in enumerate(table)):
        raise ValueError("Wrong March delivery window")
    return table


def partition(output, rating, notice):
    if not output.is_finite() or not rating.is_finite() or output < 0 or rating <= 0:
        raise ValueError("Invalid production or installed capacity")
    limit = rating if notice == "" else Decimal(notice)
    if not limit.is_finite() or not ZERO <= limit <= rating:
        raise ValueError("Invalid restriction")
    return max(ZERO, min(output, rating)-limit), max(ZERO, output-rating), output if limit == 0 else ZERO


def verify(first, second, outages, output):
    if first.samefile(second):
        raise ValueError("Need distinct runs")
    benchmark = json.loads(read(PANEL, SHA, tracked=True))
    original = json.loads(read(Path("docs/benchmarks/march-2026-french-nuclear.json"),
                               benchmark["outage_report_sha256"], tracked=True))
    tables = {}
    for folder in (first, second):
        if json.loads(read(folder/"verified.json", SHA)) != benchmark:
            raise ValueError("Unexpected unit benchmark")
        for name, sha in benchmark["files"].items():
            tables[name] = read(folder/name, sha)
    links = list(csv.DictReader(tables["unit-links.csv"].splitlines()))
    ratings = {row["unit_eic"]: Decimal(row["mw"]) for row in links}
    if len(ratings) != len(links) or len(links) != 57 or sum(ratings.values()) != 62990:
        raise ValueError("Unexpected register")
    measured = rows(tables["mw.csv"], ratings)
    direction = rows(tables["generation-direction.csv"], ratings)
    produced, withdrawn = [], []
    for mw, signs in zip(measured, direction, strict=True):
        if any(signs[k] not in ("True", "False") or not Decimal(mw[k]).is_finite()
               or Decimal(mw[k]) < 0 for k in ratings):
            raise ValueError("Missing or invalid production direction")
        produced.append({k: Decimal(mw[k]) if signs[k] == "True" else ZERO for k in ratings})
        withdrawn.extend(Decimal(mw[k]) for k in ratings if signs[k] == "False")
    gross = sum(sum(t.values()) for t in produced)/4
    net = gross-sum(withdrawn)/4
    if len(withdrawn) != benchmark["withdrawal_cells"] or abs(float(net)-benchmark["signed_mwh"]) > 1e-6:
        raise ValueError("Different French signed production")
    report = {"schema_version": 1, "forecast_eligible": False, "study_sha256": SHA, "repeated_files": 4,
              "cells": len(measured)*len(ratings), "signed_mwh": float(net), "cases": {}}
    for key, source in original["inputs"]["cases"].items():
        caps = rows(read(outages/(key+"-units.csv"), source["units_sha256"]), ratings)
        by_unit = {k: ZERO for k in ratings}
        nameplate, zero_output = ZERO, []
        for actual, limits in zip(produced, caps, strict=True):
            for unit, mw in actual.items():
                restricted, extra, at_zero = partition(mw, ratings[unit], limits[unit])
                by_unit[unit] += restricted/4
                nameplate += extra/4
                if at_zero:
                    zero_output.append(at_zero)
        expected = benchmark["outage_cases"][key]["unit_ceiling_check"]
        total = sum(by_unit.values())
        if (len(zero_output) != expected["positive_at_zero_limit"]
                or abs(float(sum(zero_output)/4)-expected["positive_at_zero_limit_mwh"]) > 1e-6
                or abs(float(total)-expected["within_rating_excess_mwh"]) > 1e-6
                or abs(float(nameplate)-benchmark["excess_mwh"]) > 1e-6
                or abs(float(total+nameplate)-expected["above_limit_mwh"]) > 1e-6):
            raise ValueError("Different production and restriction reconciliation")
        report["cases"][key] = {
            "within_rating_excess_mwh": float(total), "above_rating_mwh": float(nameplate),
            "units_above_applied_limit_within_rating": sum(v > 0 for v in by_unit.values()),
            "largest_unit_within_rating_excess_mwh": float(max(by_unit.values())),
            "positive_at_zero_limit": len(zero_output), "positive_at_zero_limit_mwh": float(sum(zero_output)/4),
            "above_10_mw_at_zero_limit": sum(v > 10 for v in zero_output),
            "above_10_mw_at_zero_limit_mwh": float(sum(v for v in zero_output if v > 10)/4)}
    with output.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(report, out, indent=2, allow_nan=False)
        out.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("first", "second", "outages", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    verify(**vars(parser.parse_args()))
