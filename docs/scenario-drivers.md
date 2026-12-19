# G05 · Reproducing the March price sensitivities

All 14 historical cases reproduced on each of the two frozen markets. The
five CSVs and summary for the [33-area pilot](pilot-validation.md#controlled-price-driver-results)
and the three CSVs and summary for the [47-area reconstruction](joint-price-drivers.md)
matched the original bytes. Each baseline price matched the corresponding
archived price exactly. These comparisons use realized generation proxies
and retrospective schedules. They provide no information about forecast skill.

Each experiment holds its own geography and fixed exchanges constant.
The table reports mean price changes in €/MWh over the same 672 quarters of
23–29 March 2026 UTC. The [ledger](benchmarks/scenario-drivers-v1.json)
covers every area, with the original [interventions](../data/price-driver-cases.json)
and the [frozen inputs](../data/validation/scenario-drivers-v1.json).

| Intervention | Spain, 33 | Spain, 47 | France, 33 | France, 47 | DE-LU, 33 | DE-LU, 47 |
|---|---:|---:|---:|---:|---:|---:|
| Spanish wind +40% | −9.68 | −9.55 | −4.67 | −4.56 | −0.35 | −0.25 |
| Spanish solar +40% | −11.71 | −11.67 | −5.11 | −5.11 | −0.04 | −0.06 |
| Spanish demand +5% | 3.54 | 3.52 | 3.10 | 3.02 | 0.14 | 0.14 |
| French nuclear −1,000 MW | 2.06 | 2.04 | 2.96 | 2.97 | 0.19 | 0.22 |
| Gas offers +€20/MWh | 4.14 | 4.14 | 4.79 | 4.91 | 5.78 | 5.95 |
| Carbon +€25/tCO₂ | 3.52 | 3.75 | 6.08 | 6.39 | 14.57 | 15.25 |
| Reservoir availability +10% | −0.28 | −0.29 | −0.13 | −0.14 | −0.12 | −0.13 |
| Renewable offers −€15/MWh | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| Spain–France limits +1,000 MW each way | −0.01 | −0.01 | 0.65 | 0.63 | 0.02 | 0.00 |
| Wind and transfer changes | −6.42 | −6.30 | −4.66 | −4.53 | −0.36 | −0.25 |
| Solar and transfer changes | −11.18 | −11.16 | −5.72 | −5.71 | −0.04 | −0.08 |
| French nuclear and gas changes | 6.24 | 6.21 | 8.21 | 8.38 | 6.16 | 6.40 |
| Gas and carbon changes | 6.25 | 6.48 | 9.55 | 9.93 | 19.00 | 19.78 |

For example, the DE-LU joint gas and carbon effect in the 47-area market
is €19.78/MWh. The two separate effects add up to €21.21/MWh before
rounding. The interaction exceeded €0.00001/MWh in 6,509 area-quarters.
In the 33-area market it exceeded the same threshold in 5,292 cells.
A change in the marginal offer can alter the response to a second intervention.
The carbon case uses fixed, illustrative emissions intensities. The long-term
study independently checks the dated cost components of its planning offers.

## Verification and limitations

Both historical baselines left 38.472 GWh unserved. All cases absorbed
951.677 MWh artificially in Moldova and Serbia and used zero artificial
supply. These quantities remain in the historical ledger. The continuous
planning study requires exactly zero artificial energy in both directions.
Increasing reservoir headroom in the March experiment imposes no stock test.
The long-term water study carries the actual modeled stock between days.

The second reader checked 18,816 market solutions across both panels.
It independently applied the changes, checked bounds and marginal prices,
reconstructed imports, held fixed trades constant and reconciled interactions.
The largest market balance residual was below 4.4 × 10⁻¹¹ MW.
The national run also includes a physical grid snapshot at 12:00 UTC
on 23 March. This check provides no new metered evidence.

| Output rows | National | Joint |
|---|---:|---:|
| Prices | 310,464 | 442,176 |
| Offer dispatch | 2,794,176 | 4,017,216 |
| Exchanges | 649,152 | 865,536 |

The two runs and additional verification took 118.073, 74.264 and 36.648
seconds respectively. The documented pandas version warns when the
independent reader adds a fractional carbon cost to integer national offers.
The resulting changes passed the price and offer checks.

Use the [local environment](validation-protocol.md#reproduce-the-checks).
Verify the archived pair with the first command. The remaining commands
produce and verify a fresh pair. Use a new directory for each repeat.
No production setting changes.

```powershell
python -B -m scripts.verify_scenario_drivers
$drivers = 'outputs/data-foundation/g05/drivers-v1/run-02'
python -B -m scripts.scenario_drivers --output $drivers
python -B -m scripts.verify_scenario_drivers --root $drivers
```
