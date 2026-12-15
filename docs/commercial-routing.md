# Which commercial exchanges does the market solution determine?

In the [March 2026 replay](european-price-evidence.md), the solver could change 23,397 of 44,352 freely cleared corridor-quarters while keeping every generator's output and each zone's net position unchanged. An observation-free second optimization reduced mean absolute error against the common 27-border commercial panel by **12.00%**, from 1,393.02 to 1,225.82 MW. Keep this as a development alternative. It still needs an independent test and does not determine physical power flows.

The [independent comparison](routing-independent.md) specified two evaluation weeks before acquisition. Incomplete inputs prevent a replication verdict. The [June diagnostic](routing-june-diagnostic.md) measures the changes on a smaller network and keeps that result separate.

## What routing can explain

The [reproduced results](benchmarks/march-2026-trade-ranges.json) cover 23–29 March 2026 UTC. All calculations preserve the 47 areas, 92 corridors, fixed trades, demand, unserved load and artificial balancing in each of 672 quarters. The commercial observations cover 27 of the 66 freely cleared corridors, giving 18,144 comparisons.

| Assumptions | Variable trades among 18,144 | Separate minima averaged (MW) | Lowest simultaneous MAE (MW) |
| --- | ---: | ---: | ---: |
| Fixed dispatch, vary commercial routing | 11,403 | 892.92 | 1,102.45 |
| Also allow equally optimal generation | 15,253 | 577.74 | 799.21 |

Each separate minimum is the distance from a reported value to its own feasible interval. The corresponding endpoints can require incompatible flows elsewhere. The simultaneous calculation minimizes the sum of absolute errors across all 27 borders together. **Both minima use observed outcomes** and serve only to diagnose errors. Even the second row leaves 799.21 MW of error under the original market assumptions.

The alternative solves for minimum total absolute commercial exchange on all corridors at fixed generator dispatch. It uses no observed exchanges or prices to select the routing. Gross traded energy fell from 18.05 to 15.91 TWh, summing absolute exchanges across corridors. The resulting solution improved 21 borders and left two unchanged. Errors increased on EE–FI, CZ–DE-LU, EE–LV and LT–LV by 1.81, 5.68, 13.69 and 27.50 MW respectively. The largest reductions were 598.84 MW on BE–NL and 563.39 MW on HU–SI. Other routings can attain the same gross total.

### Bulgaria and Greece

Against the separate [day-ahead schedule](greek-demand.md#border-diagnosis), Bulgaria–Greece had 314 quarters of opposite flow in the original solve. Rerouting at fixed dispatch could change that trade in only 54 quarters. **313 quarters had to retain the opposite direction.** Only three original schedules were individually feasible with that dispatch. The lowest achievable single-border MAE was 1,250.80 MW against 1,269.34 MW originally.

The modeled prices were equal in 570 quarters. With cost-preserving changes in generation, 545 trades could vary and 213 published schedules became feasible in total. The error floor fell to 674.85 MW and 156 quarters still required the opposite direction. The observed exchange mismatch cannot be resolved solely by choosing a different optimal solution. The minimum gross alternative had 316 opposite quarters and MAE of 1,268.47 MW.

The [Bulgarian capacity experiment](bulgarian-capacity.md) changes directional limits independently of this routing rule. It reduces the magnitude of the Bulgarian schedule errors while leaving the number of opposite Bulgaria–Greece quarters unchanged.

## Checks and reproduction

[The range calculation](../euroenergy/trade_ranges.py) applies to this lossless market with individual transfer bounds and linear bids. It checks market balance, bounds and complementary slackness at the archived prices. With those prices, a variable with nonzero reduced cost must remain at its active bound for every optimum. A target trade can increase only if a return path restores balance. Remove that corridor in both directions, give each other direction its unused capacity, and compute the maximum return flow up to the target's remaining headroom. Reverse the calculation for the minimum. The generation variant also allows output to move across marginal offers at a common price. This construction excludes losses, coupled constraints and physical angle equations.

An independent LP holds either dispatch or total offer expenditure fixed and solves each Bulgaria–Greece endpoint directly. All 2,688 endpoint comparisons agreed within 0.000001 MW. The first run took 4.11 seconds for the graph calculation across the whole market and 31.73 seconds for the full LP checks on this one corridor. Different scopes preclude a direct speed ratio. Two builds reproduced the complete limits CSV and all non-timing metrics.

Use the [audited market exports](european-price-evidence.md#reproduction) and [Greek border capture](greek-demand.md#reproduction) with a fresh directory for each run.

```powershell
$work = 'outputs/data-foundation/market-geography/march-trade-reproduction'
python -m euroenergy.march_trade_ranges --output "$work/first"
python -m euroenergy.march_trade_ranges --output "$work/second"
(Get-FileHash "$work/first/limits.csv").Hash -eq (Get-FileHash "$work/second/limits.csv").Hash
python -m pytest -q tests/test_trade_ranges.py
```

Compare each `summary.json` with the [report](benchmarks/march-2026-trade-ranges.json), excluding elapsed seconds. The expected limits digest is `bd90aa305c8289ea14cb7e4869f460935fabaaaa2ce25f7d2f34461761fe1df0`. Unrounded individual trades stay local.
