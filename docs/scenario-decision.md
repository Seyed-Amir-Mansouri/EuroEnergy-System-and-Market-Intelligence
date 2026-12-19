# G05 · Advance the reservoir stock case for independent review

**Delivery is complete.** The original and stock cases each cover 844,224
consecutive quarter-hours across 120 planning areas through 2050. The
[matched scorecard](benchmarks/scenario-calibration-v1.json) identifies the
exact inputs, dispatch, clocks, regional regressions and V04 handoff.

**The engineering price target was met.** Equal-weight mean absolute
error against four TYNDP National Trends+ reference years fell from
€35.28245 to €26.67674/MWh, a **24.39% improvement**. The unrounded
20% threshold was €28.225956344905597/MWh. Every anchor improved.
Leaving out one year at a time gives gains from 22.00% to 27.29%.
These are sensitivities of one conditioned trajectory.

**Qualification remains pending.** Advance the stock case for V04 review
only. The original remains available for rollback. The result measures
consistency with a published scenario. Future accuracy, investment
suitability and pilot release remain unverified. No qualification run
or V04 activation occurred. The DE-LU holdout and prospective outcomes
remain sealed.

## Price results

All prices use €/MWh. The two mean prices and the reference mean use the
same EU27 native demand weights as the price errors. Each matched hour
contributes four quarter-hour differences.

| Year | Original MAE | Stock MAE | Gain | Original mean | Stock mean | Reference mean |
|---|---:|---:|---:|---:|---:|---:|
| 2030 | 20.68 | 13.42 | 35.11% | 66.71 | 60.55 | 60.13 |
| 2035 | 30.54 | 20.44 | 33.06% | 67.65 | 59.63 | 62.29 |
| 2040 | 43.92 | 36.03 | 17.98% | 57.96 | 51.36 | 69.80 |
| 2050 | 45.99 | 36.82 | 19.94% | 62.06 | 51.85 | 70.58 |

The largest remaining concern is **underpricing in 2040 and 2050**.
In 2050 the signed error widened from −€8.52 to −€18.73/MWh.
Quarters priced below €250/MWh in the reference account for −€9.87/MWh
of the new gap. Reference prices at or above €1,000/MWh account for
−€7.81/MWh despite representing just 0.41% of matched load. Adjusting
only extreme prices would leave substantial error in ordinary hours.

Across the four years, local shortage, connected shortage and remaining
€4,000/MWh scarcity-price cells together contributed €9.18/MWh of
the original error and €1.80/MWh in the new case. This accounts for
€7.38/MWh of the €8.61/MWh reduction. The cells can move between
categories, so this is a breakdown by simultaneous system conditions.
A causal estimate for any particular line or generator would need
a separately controlled intervention.

In 2050 the native-load-weighted MAE in Portugal fell from €247.07 to
€68.83/MWh. SE1 fell from €933.28 to €117.38/MWh. Together their share
of EU27 weighted loss fell from 24.23% to 6.47%. Both still had modeled
shortages where the reference showed none. Portugal had 112.00 GWh
over 47 hours and SE1 had 35.51 GWh over 30.25 hours. Germany, Czechia,
Finland and France together contributed 47.13% of remaining weighted
absolute error in 2050.

| Year | Mean pair spread MAE, original → stock | Zones with higher MAE | Zones worsening by more than 5% |
|---|---:|---:|---|
| 2030 | 70.41 → 33.26 | 37 of 55 | NOM1, NON1, NOS1, NOS2 |
| 2035 | 80.45 → 35.29 | 6 of 55 | NOM1, NON1 |
| 2040 | 87.32 → 47.45 | 13 of 55 | AT00, NOM1, NON1 |
| 2050 | 95.88 → 53.91 | 6 of 49 | NON1 |

The regional screen above uses arithmetic quarterly MAE across all
matched price zones. The registered 5% veto applies to the EU27 weighted
annual score. A European improvement can hide large local regressions.
For example, NO4 (NON1) worsened 74.26% in 2030. The paired seasonal
mean MAEs improved in winter (57.82 → 44.67), spring (21.64 → 18.81),
summer (23.58 → 18.99) and autumn (36.11 → 22.72).

## Physical effect of the change

Adding explicit daily preferences for seven reservoirs changed how
much water the optimizer saved for later. The same hard reserve,
demand, starting water, physical fleet and network limits applied
throughout. Wind and solar availability stayed identical. The only
state-dependent variation in hard inputs was the verified rounding of
the same physical reserve against the incoming stock in each solve.

| Full trajectory | Original | Stock |
|---|---:|---:|
| Unserved energy, TWh | 69.564 | 23.242 |
| System hours with unserved load | 42,322.25 | 15,885.50 |
| Sum of area shortage hours | 50,093.00 | 19,574.25 |
| Peak shortfall, GW | 48.281 | 47.482 |
| Reservoir spill, TWh of stored energy | 1,213.747 | 1,169.938 |
| Wind capture price, €/MWh | 47.13 | 42.23 |
| Solar capture price, €/MWh | 44.26 | 43.40 |
| Unused wind availability, TWh | 6,123.015 | 6,124.022 |
| Unused solar availability, TWh | 283.878 | 277.190 |
| Direct emissions on covered offers, Mt CO₂ | 4,097.05 | 4,081.27 |
| Artificial supply and absorption, MWh | 0 | 0 |

Shortage energy fell **66.59%** across the horizon. Net storage supply
rose 30.159 TWh and generation rose 38.496 TWh. Demand response fell
22.333 TWh. The net 46.322 TWh accounts for the entire reduction with
unchanged signed demand of 126,059.633 TWh. The stock case ended with
1.306 TWh more stored energy overall. Counting each depleted store
separately gives 1.803 TWh less deliverable energy, including 1.495 TWh
across Spain's HRI and HOL reservoirs. This separate accounting avoids
crediting a gain elsewhere against a local loss.

Unserved energy fell in 23 areas, led by SE1 (32.916 TWh), NO5
(6.704 TWh) and Portugal (4.140 TWh). Four areas worsened. The table
accounts for each increase using only quarters with changed shortages.
Positive values add to unmet load. Rounding can affect the final digit.

| Region | Added shortage, GWh | Less net imports | Less discharge | More charging | Less generation and response |
|---|---:|---:|---:|---:|---:|
| Switzerland | 333.860 | 192.749 | 89.098 | 52.013 | 0 |
| France | 210.728 | −63.779 | 309.435 | 0 | −34.928 |
| Netherlands | 7.817 | 1.908 | 5.909 | 0 | 0 |
| Northern Italy | 2.897 | 2.897 | 0 | 0 | 0 |

Across all area-quarters the gross reductions were 56.492 TWh and the
increases were 10.171 TWh. The maximum unexplained power difference
was below 6.25 × 10⁻⁹ MW. Both paths passed the physical and continuity
checks for 141 stores and 173,852 weighted response offer-days. The
largest stock mismatch across daily boundaries was below 7.65 × 10⁻⁸ MWh.

The new shortage total is below the earlier 34.78 TWh engineering
threshold. The [G04 decision](hydro-decision.md) remains unchanged.
It assessed a different policy. The [Nordic turbine limits and Portuguese
capacity discrepancies](hydro-replay.md#limits-of-the-input-evidence)
remain unresolved. Shortfall severity, closing stocks, local regressions
and the late-year price bias require review before using this path
to value a project.

## Evidence and next decision

The [reproduction guide](scenario-calibration.md) covers the clocks,
costs, output fields, hashes, rerun and rollback. The [March driver
ledger](scenario-drivers.md) reproduced both historical markets. The
stock run and native audit took 35,763.496 seconds without interruption.
The two annual reconstructions took 997.490 seconds, the additional
price diagnostics 136.764 seconds, and the paired report 78.782 seconds.
Including the two March panels and their separate verification gives
37,205.517 summed processing seconds. These timings exclude the prior
reference solve, repeat verification and tests. No purchases or external
requests were made.

The selected local inputs and archive are under
`outputs/data-foundation/g05/stock-v1/run-01`. Use the `v04` entry in
the scorecard to identify them. The 25 annual exports per scenario
are under `outputs/data-foundation/g05/analysis-v1/{original,stock}/run-01`.
All private evidence was checked again using
`python -B -m scripts.scenario_scorecard --verify`. All 73 focused
tests and 1,169 repository tests passed. The foundation verifier
confirmed all 25 reports.

**Next hypothesis for a separate experiment.** Test whether preserving
intertemporal scarcity value in ordinary hours reduces the 2040 and
2050 downward bias without restoring the extreme price errors.
Check the highest-loss regions, the Nordic regressions and the Spanish
closing stocks separately. Keep the four-year screen frozen and require
independent evidence before accepting any investment use.
