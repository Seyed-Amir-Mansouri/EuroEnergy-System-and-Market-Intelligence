# Price sensitivity in the 47-area March replay

The [23–29 March 2026 reconstruction](european-price-evidence.md) permits a controlled comparison of demand, available power, offer prices and transfer limits. All 672 UTC quarters enter each mean. An effect is the change in the modeled clearing price relative to the unchanged market. The original [33-area comparison](pilot-validation.md#controlled-price-driver-results) remains a separate benchmark.

## What changed

The [intervention file](../data/price-driver-cases.json) defines nine individual changes and four pairs. Gas and carbon sensitivities apply fixed increments to offers in €/MWh of electricity. The carbon case adds €10 for gas, €22.50 for hard coal, €27.50 for lignite and €18.75 for oil. The renewable offer change covers solar and onshore wind. The transfer case widens the Spain–France corridor by 1,000 MW in each direction.

| Intervention | Spain (€/MWh) | France (€/MWh) | Germany–Luxembourg (€/MWh) |
| --- | ---: | ---: | ---: |
| Spanish onshore wind availability +40% | −9.55 | −4.56 | −0.25 |
| Spanish solar availability +40% | −11.67 | −5.11 | −0.06 |
| Spanish demand +5% | +3.52 | +3.02 | +0.14 |
| French nuclear availability −1,000 MW | +2.04 | +2.97 | +0.22 |
| Gas offers +€20/MWh | +4.14 | +4.91 | +5.95 |
| Carbon cost increments | +3.75 | +6.39 | +15.25 |
| Reservoir availability +10% | −0.29 | −0.14 | −0.13 |
| Renewable offers −€15/MWh | 0.00 | 0.00 | 0.00 |
| Spain–France transfer limits +1,000 MW | −0.01 | +0.63 | 0.00 |
| Spanish wind and transfer limits | −6.30 | −4.53 | −0.25 |
| Spanish solar and transfer limits | −11.16 | −5.71 | −0.08 |
| French nuclear and gas offers | +6.21 | +8.38 | +6.40 |
| Gas and carbon offers | +6.48 | +9.93 | +19.78 |

Combined effects can differ from the sum of the individual changes. For Germany–Luxembourg adding the unrounded gas and carbon effects gives €21.21/MWh. Applying them together raises the mean by €19.78/MWh. Across all areas this pair differs from the sum of its parts in 6,509 of 31,584 area-quarters, by up to €12.50/MWh. Gas-fired generation falls by 1.98 TWh in the combined case.

## Limits on interpretation

The baseline leaves 38.47 GWh of demand unserved across six areas, with a shortfall somewhere in 602 quarters. Increasing reservoir availability reduces that total to 33.84 GWh. Switzerland accounts for 4.38 GWh of the 4.63 GWh reduction. Some modeled prices fall by as much as €3,910/MWh as scarcity pricing ends. This sensitivity applies a uniform increase in available MW without checking the corresponding water stock. Every case requires 951.68 MWh of artificial absorption across Moldova and Serbia in ten quarters. None uses artificial supply.

The replay uses realized inputs and retrospective schedules. The shocks test explicit modeling assumptions. They do not measure actual changes in fuel trades, establish the causes of historical prices or validate a trading forecast. The market uses the archived corridor limits and offers. The [Nordic flow-based experiment](nordic-domain.md) and [physical grid checks](balkan-grid.md) have different inputs and objectives.

## Reproduction

Use the pinned [March archive](european-price-evidence.md#reproduction) and two fresh output directories. The [independent audit](../euroenergy/joint_driver_audit.py) checks the source hashes, reconstructs the interventions and verifies each solution using market balance, bounds and marginal prices. It also checks fixed schedules, changes in dispatch, imports and exchanges, newly reached limits, price interactions and the summary statistics. The input archive contains runtime fields. A new archive with different bytes requires separate review.

```powershell
$replay = "outputs/data-foundation/market-geography/audited-march-2026/joint"
$work = "outputs/data-foundation/price-drivers-joint-2026"
python -m euroenergy price-drivers --replay-dir $replay --cases data/price-driver-cases.json --output "$work/run-01"
python -m euroenergy price-drivers --replay-dir $replay --cases data/price-driver-cases.json --output "$work/run-02"
python -m euroenergy.joint_driver_audit --runs "$work/run-01" "$work/run-02" --output "$work/audit-a.json"
python -m euroenergy.joint_driver_audit --runs "$work/run-02" "$work/run-01" --output "$work/audit-b.json"
Get-FileHash -LiteralPath "$work/audit-a.json", "$work/audit-b.json"
python -m pytest -q tests/test_joint_driver_audit.py
```

The [verified results](benchmarks/march-2026-joint-price-drivers.json) cover 427 offers and 92 corridors. Prices, dispatch, exchanges and summaries matched byte for byte between runs. Reversing the directory order gave the same audit file. Across 9,408 market solutions the maximum balance residual was below 0.000001 MW. The baseline reproduced all 31,584 archived prices exactly.
