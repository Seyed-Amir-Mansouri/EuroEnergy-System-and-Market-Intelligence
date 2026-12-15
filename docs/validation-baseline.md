# Historical validation baseline v1

The [versioned comparison](benchmarks/validation-baseline-v1.json) records two independent builds
of the historical scores from the archived dispatch, original price exports, source inventories
and meter records for commit `d2b07bc`. It reuses solved dispatch. It does not rerun optimization.
All six windows have been examined. Their only future roles are development and regression testing.

## Reproduce

Use the repository root, the [historical study archives](european-evidence.md#reproduction),
the installed project environment and a fresh output directory.

```powershell
python -m scripts.rebuild_validation_baseline --output outputs/data-foundation/g01/repeat-01
python -m pytest -q tests/test_validation_baseline.py tests/test_european_evidence.py tests/test_european_dispatch.py tests/test_planning_windows.py tests/test_annual_capacity.py
python -S -m scripts.verify_foundation
```

The command verifies the pinned foundation, checks the seven days of calibration and seven
days of replay at each location, then starts separate Python processes with hash seeds 1 and 2.
Each rebuild must match the published market and dispatch SHA-256 digests. A failure leaves
no new `baseline.json`. Compare that file with the versioned report after normalizing line endings.
The console reports rebuild time. The JSON preserves the historical solve times separately.

## Findings and boundaries

| Sample | UTC quarters | Quarters after diagnostics | Zonal prices | Spreads | Free commercial exchanges |
| --- | ---: | ---: | ---: | ---: | ---: |
| 23–29 March 2026 | 672 | 662 | 25,536 | 11,424 | 18,144 |
| Five later weeks | 3,360 | 3,312 | 127,680 | 57,120 | 90,720 |

The last three columns use the full sample. They cover 38 zones, 17 spreads and 27 signed
corridors. The five weeks start on 18 May, 6 July, 20 July, 24 August and 9 November 2026.
The July replay ends exactly when the next calibration begins on 13 July at 00:00 UTC.
Intervals include their start and exclude their end.

Across the later weeks the 47-area model lowered zonal price MAE from €73.291 to €71.558/MWh
against the 33-area control. Spread MAE rose from €19.071 to €19.516/MWh.
There are 8,975 unobserved generation cells within the weekly country and fuel panels.
The report separates those gaps from excluded series, demand interpolation, diagnostic
quarters and unavailable exchanges outside the common panel. Neither model eliminates
the 499,031.308 MWh of unserved energy or 994.600 MWh of artificial absorption.
A balanced accounting identity includes these quantities.

The July and November physical comparisons preserve 14,784 quarter-hour meter readings
and 336 native hours at each Great Belt terminal. Each terminal is a separate measurement
of one link. Commercial exchanges and metered flows remain separate.

**Decision.** Retain the joint model as the historical incumbent with the national control.
No new model was selected. These matched scores carry no fresh-sample uncertainty claim,
forecast qualification, site investment approval or pilot release. The DE-LU holdout remains
sealed. Future comparisons must lock the models and dates before opening new results.
