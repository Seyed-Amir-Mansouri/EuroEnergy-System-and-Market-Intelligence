# Swiss nuclear generation in the March 47-area replay

Accounting for the Gösgen restart reduced Swiss hourly price error and modeled unserved energy across 23–29 March 2026 UTC. The [four cases](benchmarks/march-2026-swiss-restart.json) reproduce the same 38-zone price and 17-spread scores. Switzerland has a separate hourly price series. Its four commercial borders have fixed schedules in this replay.

## Evidence and assumptions

The [archived unit observations](source-inventory.md#swiss-nuclear-unit-generation) cover four units. They are used only for evaluation. The [operator announced the restart](https://www.kkg.ch/de/uns/medienmitteilungen/kkg-stromproduktion-aufgenommen-755.html) at 15:10 UTC on 23 March, after production resumed at 12:00 UTC. The [net rating](https://api3.geo.admin.ch/rest/services/api/MapServer/ch.bfe.kernkraftwerke/2/extendedHtmlPopup?lang=en) is 1,010 MW. The [March net production report](https://www.kkg.ch/de/uns/medienmitteilungen/betriebsverlauf-maerz-756.html) appeared on 14 April. It gives 173,520 MWh. The ENTSO-E unit total exceeds that value by 5,431 MWh. The audit keeps both.

The [reference market](european-price-evidence.md) carries forward 1,753.73 MW of Swiss nuclear offers from the preceding week. Three variants change only that ceiling. The [existing recovery functions](../euroenergy/history.py) define both ramps.

- **Notice.** Assume a 72-hour linear increase from the restart. Apply it only when the announcement predates an assumed 11:00 Swiss local cutoff on the prior day. The first eligible delivery under that rule is 25 March at local midnight. This case still uses retrospective demand and schedules.
- **Fixed ramp.** Apply the same 72-hour assumption starting at the reported restart, with hindsight.
- **Monthly energy.** Fit a linear increase over 60.40 hours so the added profile integrates to the operator's net energy by the end of March in Switzerland. This is a retrospective constraint. The operator did not publish this assumed trajectory.

## Matched results

Each price comparison averages four simulated quarters before comparing with the original Swiss hourly price. Nuclear dispatch MAE uses the sum of the four observed hourly unit outputs. Shortfall counts and energy use all 672 simulated quarters.

| Case | Swiss price MAE (€/MWh) | Nuclear dispatch MAE (MW) | Hours with observed output above offer | Swiss shortfall quarters | Swiss shortfall (MWh) | European shortfall (MWh) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Reference | 376.42 | 707.98 | 156 | 59 | 8,766.12 | 38,471.79 |
| Notice | 272.86 | 329.22 | 45 | 40 | 5,762.45 | 35,468.12 |
| Fixed ramp | 244.69 | 287.90 | 44 | 35 | 5,136.91 | 34,842.58 |
| Monthly energy | 244.76 | 294.77 | 36 | 35 | 4,764.22 | 34,469.89 |

The fixed ramp has the smallest Swiss price and nuclear dispatch errors in this development week. The monthly constraint leaves less unmet demand. Both still have 35 scarcity quarters. The aggregate public production series averages 6.02 MW below the sum of the unit observations. Using that series gives the same ordering for nuclear dispatch MAE. Every case retains 951.68 MWh of artificial absorption and zero artificial supply.

The [older scarcity study](scarcity-audit.md) uses a different price panel. The hourly Swiss errors here are separate from the common European price MAE of €44.10/MWh and spread MAE of €18.78/MWh. None of these retrospective results changes the production defaults or establishes forecast performance.

## Why some exchanges moved

All 2,688 Swiss border schedules were unchanged. Nevertheless, the solver selected different dispatches outside Switzerland in 24 quarters for both retrospective ramps and 19 for the notice case. The largest trade change was 7,621.35 MW between Germany–Luxembourg and France on 26 March at 17:45 UTC. The largest change to an individual offer outside Switzerland was 11,243.32 MW.

The [audit](../euroenergy/swiss_restart_audit.py) retained only the Swiss dispatch changes, restoring the reference trades and every other area's dispatch. Both solutions passed the balance, quantity and marginal price checks in every quarter. The maximum difference in total quarter-hour cost was below €0.000001. With the original trades, exchange MAE stays at 1,393.02 MW across 18,144 comparisons. The raw solver outputs would have implied a rise to 1,395.03 MW for either retrospective ramp. The restored solution isolates the Swiss effect without using metered outcomes to select trades. See the [commercial routing analysis](commercial-routing.md) for the wider problem of non-unique solutions.

Across 197,049 production comparisons, holding other dispatch fixed reduces generation MAE from 334.26 MW to 331.59 MW with the notice, 331.35 MW with the fixed ramp and 331.31 MW with the monthly constraint. The physical grid was not re-solved in these cases. No improvement in metered flows is inferred.

## Reproduction

Use the [pinned unit captures](source-inventory.md#reproduction) and the [March 47-area archive](european-price-evidence.md#reproduction). Use fresh folders for both runs.

```powershell
$work = "outputs/data-foundation/swiss-units-2026"
python -m euroenergy.swiss_restart_replay --output "$work/run-01"
python -m euroenergy.swiss_restart_replay --output "$work/run-02"
python -m euroenergy.swiss_restart_audit --first "$work/run-01" --second "$work/run-02" --output "$work/verified-a.json"
python -m euroenergy.swiss_restart_audit --first "$work/run-01" --second "$work/run-02" --output "$work/verified-b.json"
Get-FileHash -LiteralPath "$work/verified-a.json", "$work/verified-b.json"
python -m pytest -q tests/test_swiss_unit_inventory.py tests/test_swiss_restart_replay.py
```

All twelve market files and the recovery profiles reproduced byte for byte. The two audits also matched. Clearing took 9.21–10.02 seconds per case. New runs will have different timings. Compare all remaining fields of the benchmark separately.
