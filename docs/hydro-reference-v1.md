# G04 · Where the reference scenario runs short

The original allocation left **69.563933 TWh** of modeled demand unserved
during **42,322.25 system hours**. The 50% target is **34,781,966.35547003 MWh**
using the unrounded planning audit. This is the starting condition for the
engineering study. The [completed G04 comparison](hydro-decision.md)
retained this configuration after the water-value replay missed its target.

## Independent accounting

The [ledger specification](../data/validation/hydro-reference-v1.json)
at `dc3f8ea` binds the original [planning network](planning-bridge.md)
and [complete chronology](closed-loop-trajectory.md). Only the simulated
planning case is used. It spans 3 December 2026 at 23:00 UTC through
31 December 2050 at 23:00 UTC, end exclusive. Each day contributes 96
committed quarters. The second lookahead day contributes no duplicate
power or energy. A fixed daily boundary at 23:00 UTC applies throughout.
The 24 full simulation years follow 28 initial days attributed to 2026.

All 8,794 days reconciled across 120 areas, 1,224 offers, 192 directional
corridors and 141 storage assets including 96 reservoirs. The
[aggregate ledger](benchmarks/hydro-reference-v1.json) reports every
area and asset, annual and seasonal totals, numerical checks and hashes
of the two private daily exports. The reader accounts independently for
signed imports, positive and negative demand, unused capacity, storage
withdrawal and delivery. A system hour counts overlapping regional
shortages once. Regional hours can overlap.

| Area | Unserved TWh | Shortage hours | TWh coincident with maximum imports |
| --- | ---: | ---: | ---: |
| SE01, corresponding to SE1 | 44.35016 | 20,625.25 | 43.09725 |
| NOS3, corresponding to NO5 | 9.52955 | 12,657.50 | 5.97739 |
| PT00, Portugal | 5.59531 | 2,065.25 | 5.59531 |
| NOM1, corresponding to NO3 | 2.45296 | 1,763.50 | 0.10938 |
| NON1, corresponding to NO4 | 2.06662 | 3,451.75 | 0.94057 |

Thirty-two areas have shortages. December through February account for
35.77282 TWh. The geographical links come from the network crosswalk.
Suffixes alone can misidentify Norwegian areas.

## What the local calculation can establish

In each affected area and quarter, credit all available generation,
including demand response without its daily coupling, imports at every
directional bound, and discharge from every store. Then tighten the
discharge ceiling using stock carried into that quarter, natural inflow,
efficiency and finally minimum stock. The figures below partition the
original shortfall in this order.

| Limitation in the local calculation | TWh |
| --- | ---: |
| Demand exceeds all optimistic power ceilings | 0.05866 |
| Additional gap with inherited stock and inflow | 0.00183 |
| Additional gap after enforcing minimum stocks | 7.32881 |
| Shortage left unexplained by those ceilings | 62.17463 |

Only the first row is independent of the inherited water trajectory.
Minimum stock includes the model's provision for reaching future dated
floors. It does not identify a real operating restriction. The residual
represents modeled unmet load for which these local tests cannot establish
a cause. All nodal and storage balances close within tolerance.

**56.09719 TWh** of shortages occurred at the modeled import ceiling.
This overlaps the table above. A local upper bound allows the same
neighbor to export at capacity to several areas without checking its
own supply. Consequently it cannot demonstrate import deliverability or
the gain from a new line. The next comparison needs simultaneous
cross-border balances and unchanged physical inputs.

## Reservoir accounting

Each reservoir begins at the midpoint of its dated minimum and maximum
once. Batteries start at the dated minimum. Subsequent windows inherit
the committed closing stock. The ledger adds natural inflow and pumping
after charging losses and subtracts release before discharge losses
and spill. It multiplies MW by 0.25 hours and uses archived spill directly
in MWh. The private store ledger retains reserve, pumping, charge and
turbine limits, energy margins and hours at the limits.

| Reservoir | Opening TWh | Natural inflow TWh | Stored pumping TWh | Release TWh | Spill TWh | Closing TWh |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| SE01:HRI | 8.55285 | 540.39129 | 0.00000 | 538.18651 | 4.12927 | 6.62836 |
| NOS3:HRI | 7.12397 | 410.36565 | 0.00000 | 374.00350 | 38.25527 | 5.23086 |
| PT00:HRI | 0.75987 | 112.92691 | 0.00000 | 113.07244 | 0.27556 | 0.33878 |

Spill and shortage may occur in different seasons. Water spilled earlier
cannot automatically be saved for later. The diagnostic preserves the
original magnitudes and signs down to solver precision. The maximum
quarterly market residual was below 2.2 × 10⁻⁹ MW and the largest
handoff discrepancy below 7.7 × 10⁻⁸ MWh. Artificial energy was zero.
Summing the long daily demand columns with ordinary floating-point
addition initially differed from the archive by 0.0001755 MWh.
Compensated summation recovered agreement within the original 0.00001
MWh tolerance. The archive and the acceptance tolerance were unchanged.

## Reproduce the baseline

Use the [documented environment](validation-protocol.md#reproduce-the-checks)
and the existing private `continuous-inputs/scenario.json` and
`continuous-2026-2050-resumed` archive in
`outputs/data-foundation/commodities/other-non-res`. Use a fresh name
to rebuild. The first run used 451.431 seconds without purchases or
external requests. The second command verifies the existing daily
exports against the recorded regional results and the annual totals.

```powershell
python -B -m scripts.hydro_reference baseline-02
python -B -m scripts.verify_hydro_reference baseline-01
python -B -m scripts.verify_hydro_reference baseline-02
python -B -m pytest -q -rs --tb=short tests/test_hydro_ledger.py
```

The reference remains available in place. No dispatch code, planning
assumptions, release criteria, validation registrations or source files
changed. This diagnostic cannot establish forecast accuracy, future
scarcity or qualification for investment decisions.

## Daily guidance for the next experiments

The [daily planning specification](../data/validation/hydro-guidance-v1.json)
uses seven reservoirs across SE01, NON1, NOS3, FI00 and PT00. Each
phase uses one representative UTC year. The 2026 profile uses its first
complete simulated year, 2027. The remaining profiles use 2028, 2030,
2035, 2040 and 2050. Only modeled planning inputs and stock boundaries
are used. No realized 2027 series enter the calculation.

Each daily LP retains signed transfers, weighted demand-response limits,
natural inflows, charging and release efficiencies, and all stores.
For the seven reservoirs it requires at least the original closing stock
of the representative year. The resulting daily marginal values and
end-of-day stock preferences are separate policy inputs. Neither changes
the initial water available to the actual chronological simulation.
An annual policy can repeat within a phase. The subsequent quarter-hour
tests must check actual limits and carryover, including leap days and
phase transitions. Daily averaging obscures intraday shortfalls.

The [preparation record](benchmarks/hydro-guidance-v1.json) retains
both attempts. The first stopped in 7.861 seconds before any phase ran.
The receipt reader normalized line endings when the archived checksum
covered the original bytes. Commit `41ac4ea` corrected the reader.
The second attempt completed in 266.479 seconds. The 2050 calculation
reproduced all 2,555 end stocks and 2,548 next-day water values exactly.
The final day uses the retained water value and ends at 23:00 UTC.
These checks do not establish any improvement at quarter-hour resolution.

The original daily archive and input receipt reside under
`continuous-2050-nordic-seasonal-water-values` beside `continuous-inputs`.
The following commands verify the existing evidence and rerun it in a
fresh directory.

```powershell
python -B -m scripts.verify_hydro_guidance curves-02
python -B -m scripts.hydro_guidance curves-03
python -B -m scripts.verify_hydro_guidance curves-03
python -B -m pytest -q -rs --tb=short tests/test_hydro_guidance.py tests/test_hydro_ledger.py tests/test_hydro_reference.py
```
