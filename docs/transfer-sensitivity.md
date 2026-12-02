# Cross-border transfer limit sensitivity

The replay uses bilateral exchange bounds. A border with spare capacity in both directions gives the connected areas the same marginal price in this formulation. On 20–22 March 2026 UTC, observed day-ahead prices differed by more than EUR 1/MWh in 5,120 matched border-periods. The reference model had spare transfer capacity and equal prices in 2,189 of them. The diagnostic describes the model's transfer constraints. Physical congestion and published market capacities require independent evidence.

## Experiment

The reference sets both directional limits to the largest absolute trade in the pre-replay archive. The directional case uses the largest observed trade in each direction on optimized borders with at least 96 available quarter-hour slots and nonzero trades in both directions. Other borders use the reference rule. Borders with fixed commercial schedules use the same schedules in both cases.

The same rule was used for both windows. The early replay uses 16–19 March for calibration, and the later replay uses 16–22 March. The audit compares only border-periods with native quarter-hour prices at both exact bidding zones and finite estimates in both runs. It skips periods with diagnostic supply or absorption. Higher-price-side accuracy is scored when the observed difference exceeds EUR 1/MWh. Estimates within that threshold count as no separation.

## Results

All rows compare the same 26 borders. Spread MAE is pooled across matched border-periods. Exchange MAE here uses the same border sample.

| Replay window (UTC) | Limits | Matched border-periods | Higher-price-side accuracy | Spread MAE (EUR/MWh) | Exchange MAE (MW) |
| --- | --- | ---: | ---: | ---: | ---: |
| 20–22 March | Symmetric | 7,488 | 12.64% | 15.03 | 1,139 |
| 20–22 March | Directional | 7,488 | 13.24% | 15.36 | 1,040 |
| 23–29 March | Symmetric | 17,212 | 11.78% | 16.24 | 1,383 |
| 23–29 March | Directional | 17,212 | 14.33% | 17.20 | 1,201 |

Directional limits lowered exchange error and improved direction accuracy in both windows. They increased the average spread error in both windows. Modelled unserved energy was identical within each pair of runs, and neither case violated an assigned transfer bound. On the later sample, previous-week price persistence achieved 54.0% direction accuracy. The symmetric case remains the reference, with directional limits available as a sensitivity case.

## Reproduce

Use the [historical archive](replay.md). The following commands run both cases on the later window. For the earlier comparison set `--start 2026-03-20T00:00Z --end 2026-03-23T00:00Z` on both replay calls and choose separate output directories.

```bash
python -m euroenergy replay --output outputs/transfer-sensitivity/later-reference
python -m euroenergy replay --transfer-case directional_peak --output outputs/transfer-sensitivity/later-directional
python -m euroenergy transfer-audit --reference outputs/transfer-sensitivity/later-reference --experiment outputs/transfer-sensitivity/later-directional --output outputs/transfer-sensitivity/later-audit
python -m euroenergy scorecard --replay-dir outputs/transfer-sensitivity/later-directional --border-spreads
```

`transfer_audit.csv` gives the paired result by border. `transfer_audit.json` records the common source window, matched counts, pooled metrics and system totals.
