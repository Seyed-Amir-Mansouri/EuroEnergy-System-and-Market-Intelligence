"""Verify the repeated, paired DE-LU outage feature experiment before the holdout."""

import argparse
import json
from pathlib import Path, PureWindowsPath

import numpy as np
import pandas as pd

from euroenergy.entsoe_outages import FEATURES
from euroenergy.forecast_development import DEVELOPMENT_END, DEVELOPMENT_START, FIT_START
from euroenergy.french_independent import save
from euroenergy.outage_revision_audit import REFERENCE
from euroenergy.sources import _sha256


CASES = ("original", "six_months")
MODELS = ("previous_day", "previous_week", "ridge", "gradient_boosting",
          "ridge_with_outages", "gradient_boosting_with_outages")
TIMES = ("utc_start", "as_of_utc")
ACTUAL = "observed_price_eur_per_mwh"


def verify(first, second, audit, output):
    if first.samefile(second) or output.exists():
        raise ValueError("Supply two different runs and a new report")
    evidence = json.loads((audit / "audit.json").read_bytes())["de_lu"]
    if evidence["forecast_eligible"] is not False or pd.Timestamp(evidence["end_exclusive_utc"]) != DEVELOPMENT_END:
        raise ValueError("Different development boundary")
    files = json.loads(REFERENCE.read_bytes())["inputs"]["sources"]
    result, controls = {}, {}
    for case in CASES:
        root = first / case
        name = "development_metrics.json"
        info = json.loads((root / name).read_bytes())
        features = audit / (case + ".csv")
        expected = evidence["cases"][case]
        if (info["holdout_scored"] is not False or info["area"] != "DE-LU"
                or pd.Timestamp(info["training_start_utc"]) != FIT_START
                or pd.Timestamp(info["development_start_utc"]) != DEVELOPMENT_START
                or pd.Timestamp(info["development_end_exclusive_utc"]) != DEVELOPMENT_END
                or pd.Timestamp(info["training_labels_available_as_of_utc"]) >= DEVELOPMENT_START
                or _sha256(features) != expected["features_sha256"] or set(info["metrics"]) != set(MODELS)):
            raise ValueError("Wrong development inputs or time limits")
        hashes = {}
        for file in (name, "generation_outage_snapshots.csv", "development_comparison.csv"):
            hashes[file] = _sha256(root / file)
            if hashes[file] != _sha256(second / case / file):
                raise ValueError("Repeated development exports differ")
        outages = info["generation_outages"]
        expected_names = sorted(files)
        if case == "original":
            expected_names = expected_names[:-1]
            if hashes["generation_outage_snapshots.csv"] != evidence["original_snapshots_sha256"]:
                raise ValueError("Different five-month reference")
        names = {PureWindowsPath(row["path"]).name: row["sha256"] for row in outages["inputs"]}
        if (names != {key: files[key]["sha256"] for key in expected_names}
                or outages["snapshot_segments"] != expected["segments"]):
            raise ValueError("Wrong outage archives or number of active segments")
        observations = pd.read_csv(root / "development_comparison.csv", parse_dates=list(TIMES))
        values = pd.read_csv(features, parse_dates=list(TIMES))
        if (observations.utc_start.duplicated().any() or not observations.area.eq("DE-LU").all()
                or not observations.utc_start.between(DEVELOPMENT_START, DEVELOPMENT_END, inclusive="left").all()
                or not observations.as_of_utc.lt(observations.utc_start).all()
                or len(observations) != info["development_intervals"] or values.forecast_eligible.any()
                or not np.isfinite(observations[[ACTUAL, *MODELS]].values).all()):
            raise ValueError("Invalid matched development quarters")
        joined = observations[list(TIMES)].merge(values, on=list(TIMES), how="left", validate="one_to_one")
        if not joined[list(FEATURES)].equals(observations[list(FEATURES)]):
            raise ValueError("Model inputs differ from audited unit counts")
        controls[case] = observations.drop(columns=[*FEATURES, *MODELS[-2:]])
        scores = {}
        for model in MODELS:
            mae = float((observations[model] - observations[ACTUAL]).abs().mean())
            if not np.isclose(mae, info["metrics"][model]["mae_eur_per_mwh"], rtol=0., atol=1e-10):
                raise ValueError("Recomputed score disagrees with reported score")
            scores[model] = mae
        result[case] = {"mae_eur_per_mwh": scores, "sha256": hashes}
        metadata = {k: v for k, v in info.items() if k not in ("metrics", "generation_outages")}
        if case == "original":
            baseline = metadata
        elif metadata != baseline or not controls[case].equals(controls["original"]):
            raise ValueError("Changed prices, load, model timing, controls or development sample")
    days = observations.utc_start.dt.tz_convert("Europe/Berlin").dt.strftime("%Y-%m-%d")
    report = {
        "schema_version": 1, "forecast_eligible": False, "holdout_scored": False,
        "usage": "historical_development_only", "training_quarters": info["training_intervals"],
        "training_labels_available_as_of_utc": info["training_labels_available_as_of_utc"],
        "possible_training_quarters": info["training_expected_intervals"], "matched": len(observations),
        "possible": info["development_expected_intervals"], "quarters_by_local_day": days.value_counts().sort_index().to_dict(),
        "price_revisions_sha256": info["source_archives"]["prices"]["inputs"][0]["sha256"],
        "evaluation_source_sha256": info["evaluation_source_sha256"], "availability_basis": info["availability_basis"],
        "paired_unchanged_controls": True, "identical_repeated_exports": True, "results": result,
    }
    save(output, report)
    print("Paired quarters", len(observations), "training", info["training_intervals"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("first", "second", "audit", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    verify(**vars(parser.parse_args()))
