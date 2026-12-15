"""Stress the registered uncertainty method on synthetic weeks before any future lock."""

import argparse
from pathlib import Path

import numpy as np

from euroenergy.validation_archive import write
from scripts.formation_selection import rank, read
from scripts.register_validation import SEASONS, design
from scripts.validation_controls import paired_uncertainty
from scripts.verify_foundation import require


def simulations(reference, model, *, trials=500):
    """Resample the five known pairs as a sensitivity only. They cannot establish future power."""
    spec = design()
    rules = spec["inference"]
    threshold = spec["targets"]["price_mae_reduction_vs_joint"]
    n = rules["minimum_blocks_per_season_per_panel"]
    require(reference.shape == model.shape == (5,) and (reference > rules["near_zero"]).all()
            and (model >= 0).all() and np.isfinite(reference+model).all(), "Need the five finite matched pairs")
    reduction = 1-model.mean()/reference.mean()
    # Leave the pooled residual noise around proportional improvement unchanged.
    residual = model-(1-reduction)*reference
    rng = np.random.default_rng(rules["seed"]+1)
    results = {}
    for effect in (0., threshold):
        synthetic = (1-effect)*reference+residual
        if synthetic.min() < 0:
            return dict(status="inconclusive", reason="negative synthetic loss")
        for dependence in ("independent", "one_repeated_pair_per_season"):
            positive = meets_both = 0
            for _ in range(trials):
                choices = rng.integers(len(reference), size=(len(SEASONS), n))
                if dependence != "independent":
                    # Measure the error of incorrectly assuming independence when a pair is repeated.
                    choices[:, 1] = choices[:, 0]
                blocks = {s: np.column_stack((reference[ix], synthetic[ix]))
                          for s, ix in zip(SEASONS, choices, strict=True)}
                trial = paired_uncertainty(blocks, independent_blocks=True)
                require(trial["status"] == "estimated", "Invalid synthetic rehearsal")
                positive += int(trial["positive_lower_bound"])
                meets_both += int(trial["positive_lower_bound"] and trial["relative_improvement"] >= threshold)
            results[f"{effect:.2f}_{dependence}"] = dict(positive_lower_fraction=positive/trials,
                                                        positive_and_effect_fraction=meets_both/trials)
    return dict(status="inconclusive", use="synthetic_sensitivity_only", trials_per_setting=trials,
                bootstrap_draws=rules["replicates"], outer_seed=rules["seed"]+1,
                observed_residual_sd=float(residual.std(ddof=1)), scenarios=results,
                limits="No development winter weeks. Pooled noise cannot establish seasonal power or independence.")


def report(folder, panel):
    plan, weeks, _ = read(folder, panel)
    selected = rank(plan, weeks)["development_choice"]

    def losses(name):
        return np.array([weeks[k][name]["all"]["prices"]["mae"] for k in plan["weeks"]])

    return dict(development_choice=selected, trial_eligible=False, sensitivity=simulations(losses("joint"), losses(selected)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--panel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = report(args.folder, args.panel)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    write(args.output, result)
    print(result)
