# G04 · Retain the original water policy for G05

The continuous replay reduced modeled unserved energy by **21.69%**.
The [registered rule](../data/validation/hydro-replay-v1.json) required at least
50%. The water-value case missed that threshold by **19.693 TWh**.

| Measure across the full chronology | Original | Water value |
| --- | ---: | ---: |
| Unserved energy, TWh | 69.563933 | 54.474965 |
| System hours with unserved load | 42,322.25 | 34,190.00 |
| Sum of area shortage hours | 50,093.00 | 39,348.50 |
| Planning areas affected | 32 | 31 |
| Peak system shortfall, GW | 48.281 | 37.948 |
| Artificial supply or absorption, MWh | 0 | 0 |

**Delivery** is complete for this engineering study. The
[scorecard](benchmarks/hydro-scorecard-v1.json) covers all 844,224 quarters
from 3 December 2026 at 23:00 UTC to 31 December 2050 at 23:00 UTC, end
exclusive. All 120 areas and 141 stores are present in every interval.
The [primary comparison](benchmarks/hydro-replay-v1.json) and
[contributor report](benchmarks/hydro-handoff-v1.json) preserve the missed
target, every region, both directions of change and the G05 handoff.

**Qualification** remains pending. These are conditioned planning
simulations with repeated profiles. They do not measure future forecast
accuracy, metered grid performance or investment suitability. No
qualification run was made. The DE-LU forecast holdout and prospective
validation outcomes remain sealed.

## Where the improvement came from

Both trajectories faced the same modeled demand of 126,059.633 TWh.
Changing only the terminal value of water at seven reservoirs added
**11.117 TWh of net storage supply** and **3.972 TWh of generation and
demand response** across the system. Transfers cancel across areas.
Discharge rose by 29.853 TWh and charging rose by 18.736 TWh.

Initial stocks and natural inflows were identical. In storage energy
units, spill fell by 13.538 TWh, stored charging rose by 15.471 TWh and
release rose by 29.971 TWh. Closing stock fell by 0.963 TWh net.
Counting only stores that finished lower and allowing for discharge
efficiency gives **1.526 TWh** of lost deliverable energy. That end effect
is reported separately from the registered service metric.

| Area | Original TWh | Water value TWh | Original hours | Water value hours |
| --- | ---: | ---: | ---: | ---: |
| SE01 · SE1 | 44.350 | 37.633 | 20,625.25 | 17,881.25 |
| NOS3 · NO5 | 9.530 | 5.128 | 12,657.50 | 6,151.75 |
| PT00 · Portugal | 5.595 | 4.508 | 2,065.25 | 1,606.00 |
| NOM1 · NO3 | 2.453 | 2.061 | 1,763.50 | 1,814.25 |
| NON1 · NO4 | 2.067 | 2.154 | 3,451.75 | 3,114.25 |
| FI00 · Finland | 1.355 | 0.583 | 410.00 | 231.75 |

SE1 and NO5 accounted for 73.68% of the net saving. Timing mattered.
During quarters when shortage changed, extra storage discharge in SE1
supplied 11.633 TWh, partly offset by 4.203 TWh less net imports and
0.712 TWh less local generation and response. NO5 delivered 16.956 TWh
more discharge in its changed quarters, while net imports fell by
12.465 TWh. Across **all** quarters, both areas actually discharged less
from their main reservoirs. In Portugal, higher discharge and less
charging helped during affected intervals even though imports from
Spain fell in those intervals.

The system peak fell, but the SE1 peak rose from 6.539 to 6.737 GW
and the Portuguese peak rose from 8.346 to 8.912 GW. NO3 experienced
more shortage hours despite a smaller energy deficit.

## Displacement and seasonal regressions

Of the 120 areas, 21 improved in energy and five worsened beyond
0.00001 MWh. The remaining 94 had no material net energy change.
The following figures cover the changed shortage quarters in each
regressing area. Values are rounded after the physical reconciliation.

| Area | Extra unserved GWh | Main contributors |
| --- | ---: | --- |
| NON1 · NO4 | 87.282 | A 347.155 GWh fall in net imports exceeded 259.873 GWh more reservoir output. |
| CH00 · Switzerland | 79.745 | Imports fell by 17.925 GWh and discharge by 31.195 GWh. Charging rose by 30.626 GWh. |
| FR00 · France | 43.566 | Lower discharge and response added 55.574 GWh, partly covered by 12.008 GWh more imports. |
| ITN1 · northern Italy | 1.256 | Net supply from ITCN fell by 1.256 GWh. |
| TR00 · Türkiye | 0.146 | Reservoir discharge fell by 0.146 GWh. |

Across individual area-quarters, decreases totaled 32.048 TWh and
increases totaled 16.959 TWh. Of the increases, 2.990 TWh coincided
with decreases elsewhere in the same quarter. Another 13.969 TWh
offset gains at other times. This arithmetic explains how much gross
movement cancels. It cannot trace individual units of energy through
time. All 138,860 changed area-quarters reconciled to named offers,
routes and stores, including 136,299 above 0.00001 MW.

| Season | Change in unserved TWh | Change in system hours |
| --- | ---: | ---: |
| December–February | −9.123 | −3,752.75 |
| March–May | −4.312 | −2,125.75 |
| June–August | +0.488 | +546.25 |
| September–November | −2.142 | −2,800.00 |

NO4 accounted for 0.426 TWh of the summer increase. Each complete year
improved in energy. Omitting one full year at a time leaves the reduction
between 18.00% and 22.80%. These are sensitivities of one chronology.
The calculation preserves the initial 28 days and carries stocks without
restarting at calendar boundaries.

## What the physical checks establish

The [independent accounts](hydro-reference-v1.md) and production audit
found no unexplained energy imbalance above the registered tolerance.
The largest nodal residual was below 1.51 × 10⁻⁹ MW and the largest
interday stock difference below 7.70 × 10⁻⁹ MWh in the challenger.
All 173,852 weighted daily response budgets and 8,794 terminal
water-value vectors passed. All opening stocks, demand, offer availability,
weather, build-out and corridor limits were preserved.

The two paths used the same dated reserve. The production calculation
reconciles roundoff to each incoming stock. Relative to the original,
the effective floor was higher in 189,110 store-quarters by at most
0.00000819 MWh and lower in 173,753 by at most 0.00000557 MWh.
These differences explain the different effective input hashes.
The comparison reconstructed each adjustment from the shared floor.

| Optimistic simultaneous supply screen | Original TWh | Water value TWh |
| --- | ---: | ---: |
| Unmet with unlimited transfers, using inherited usable stock | 0.000 | 0.000 |
| Unmet with directional limits at rated turbine and battery power | 0.085 | 0.085 |
| Additional gap when discharge also respects inherited stock and reserves | 7.665 | 6.937 |
| Combined directional and usable-stock gap | 7.750 | 7.022 |
| Modeled shortage beyond that instantaneous lower bound | 61.814 | 47.453 |

The screen credits every available offer and relaxes competing uses
across hours. The last row is shortage whose cause this bound alone
cannot identify. The power balances close, and estimating the benefit of
grid expansion would require a separate study. In the water-value case, 44.491 TWh of
shortage coincided with maximum local imports, including 96.5% of
SE1's deficit, 39.0% of NO5's and all of Portugal's. The same events
can enter the simultaneous screen, so these amounts must not be added.

The [source discrepancies](hydro-replay.md#limits-of-the-input-evidence)
in Nordic weekly turbine limits and Portuguese capacity remain unresolved.
No missing energy was assigned to these discrepancies. Their effective
units, timing and capacity basis need confirmation before changing limits.

## G05 handoff and reproduction

G05 receives the original configuration and chronology in the
[handoff record](benchmarks/hydro-handoff-v1.json). Both archive indices
match exactly. The candidate remains available for diagnosis. G05 has
not been activated.

* Original inputs are in `outputs/data-foundation/commodities/other-non-res/continuous-inputs/scenario.json`.
* The original dispatch is in `outputs/data-foundation/commodities/other-non-res/continuous-2026-2050-resumed`.
* The challenge and its private ledgers are in `outputs/data-foundation/g04/full-v1/resumed-02`.
  The paired ledger is under `accounting/pairs-01` and the event trace
  under `handoff/trace-01`.

Use the [replay and rollback guide](hydro-replay.md) for a fresh run.
To verify the recorded reports against the original private files,
run `python -B -m scripts.hydro_scorecard` in the documented environment.
The complete solver chronology took 29,480.627 seconds, including the
recovered prefix. Recorded dispatch, recovery, failed retry and audit
work totaled 39,594.699 seconds. No external requests or purchases were
made. The [short diagnostic](hydro-episodes.md) records its costs separately.

The final checks passed all 53 focused tests and all 1,137 repository
tests. All 25 foundation reports agreed. The foundation check confirmed
that the forecast holdout was sealed and pilot release remained
unverified.

```powershell
python -B -m scripts.hydro_scorecard
python -m pytest -q -rs --tb=short tests/test_hydro_floor.py tests/test_hydro_episodes.py `
    tests/test_hydro_replay.py tests/test_hydro_ledger.py tests/test_hydro_reference.py `
    tests/test_hydro_guidance.py tests/test_hydro_chronology.py tests/test_hydro_registration.py `
    tests/test_hydro_handoff.py tests/test_hydro_recovery.py tests/test_hydro_scorecard.py
python -m pytest -q -rs --tb=short
python -S -m scripts.verify_foundation
```

**Next hypothesis for a separate study** — Test whether seasonal
carryover guidance reduces summer depletion in NO4 and the remaining SE1
deficit while preserving hard reserves and end stocks. The present
comparison cannot establish how much improvement is available.
