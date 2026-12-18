# G03 · Generator mapping and physical grid

**Keep the joint model unchanged.** Moving Norwegian hydro generation and
reserve to plausible locations reduced NO5 → NO2 flow MAE by 42.94 MW
(9.49%) versus the joint model. It still missed the stronger national
benchmark by 118.27 MW. Reweighting demand alone increased the error.
SE3 → SE4 remains the larger problem. No site or congestion claim is supported.

| Decision | Evidence |
| --- | --- |
| Engineering delivered | Two identical historical runs, a dated register, native signed comparisons and isolated sensitivities. |
| Performance missed | Neither priority boundary stayed within 5% of its strongest comparator. Norway missed the 10% improvement target. Calendar coverage was below 98%. Physical checks passed. |
| Qualification pending | Development evidence only. No independent trial, forecast, commercial release or change to the incumbent. |

The [frozen study](../data/validation/grid-development-v1.json) and
[implementation lock](../data/validation/grid-development-lock-v1.json)
at `42faafd` precede the solves. The [aggregate results](benchmarks/grid-development-v1.json)
include both weeks, daily changes, signed biases, common diagnostic exclusions,
bounds, uncertainty and hashes of private exports. The [source log](../data/validation/grid-development-access-v1.json)
lists unavailable records, precise dates and permissible alternatives.

## Evidence and location assumptions

The [23–29 March 2026 register](physical-assignments.md) reproduced from two
sets of source exports. All three tables and the report were identical to the
[earlier checksums](benchmarks/march-2026-transformer-groups.json). Across
the five cohorts, 593 of 2,825 records have candidate assignments to 304
buses in 296 transformer groups. No injection bus is operator-confirmed.
Capacity bases differ across countries. Keep MW totals within cohorts.

| Norwegian hydro evidence | Plants | MW |
| --- | ---: | ---: |
| Operator-confirmed substation, inferred voltage | 1 | 250.00 |
| Geographic bus candidate | 294 | 18,864.63 |
| Unresolved bus | 1,492 | 14,795.95 |
| All positive NVE entries | 1,787 | 33,910.58 |

The [NVE and Statnett evidence](norwegian-spatial.md) supports a connection
from NVE plant 266 to Mauranger substation. Its 300 kV model bus
`relation/7805329-300` is inferred. The [register comparison](zone-configuration.md#norwegian-site-candidates)
also flags 256 MW versus NVE's 250 MW. A station link gives no unit-specific
terminal, switching state or operating cap. Of the 1,492 unresolved bus
assignments, 1,458 have a registry site and 34 lack a resolved site.

The private `connections.csv` traces identifiers, site evidence, model bus,
voltage, transformer component and incident branch ends in both networks.
Every operator terminal remains unresolved. The March proxies cover 16.51%
of plants and 56.37% of capacity. The model distributes the remaining
share equally across eligible sites in each zone. It holds the market
hydro generation and headroom totals fixed. Neither the end-2024 inventory
nor the later registry snapshot establishes the July or November configuration.

For the separate load test, [Elhub municipal evidence](norwegian-spatial.md)
provided March weights for 290 sites, covering 2,777.14 of 2,881.26 GWh
of served demand (96.39%). Applying those fixed zonal shares allocated
2,017.20 of 2,091.71 GWh in July and 2,934.77 of 3,046.32 GWh in November.
The residual retains the original weights. This test does not observe
actual load at a transmission bus.

## Signed power and coverage

The study covers 6–12 July and 9–15 November 2026 UTC. Each starts at
Monday 00:00 and ends at the following Monday 00:00, exclusive.
All measured quarters are included. Each Norwegian and Swedish cut has
672/672 readings per week. Available calendar coverage is 672/2,976
(22.58%) for July and 672/2,880 (23.33%) for November. Great Belt has
168/744 and 168/720 hours at each end. No observations were rejected.
The remaining dates lack a paired registered panel. No data were filled.

ENTSO-E A11 is forward minus reverse. The simulated NO2 → NO5 trade is
negated for comparison. Svenska kraftnät provides signed internal flows
under CC BY 4.0. We checked direction and Stockholm time against UTC.
The three-line Norwegian cut and the five Swedish AC elements plus SouthWest
Link reproduce the [archived branch signs](independent-replay.md). Each
regional LP takes the unchanged joint market schedules and national net
exchange. The solver minimizes physical adjustments and then path deviations.
Market targets need not equal the power on individual physical paths.

| Boundary and period | National MAE | Joint MAE | Schedule MAE | Candidate MAE | Candidate bias |
| --- | ---: | ---: | ---: | ---: | ---: |
| NO5 → NO2 July | 308.47 | 459.04 | 1,267.74 | 415.03 | −299.36 |
| NO5 → NO2 November | 274.42 | 446.27 | 1,030.68 | 404.39 | −186.41 |
| NO5 → NO2 pooled | 291.44 | 452.65 | 1,149.21 | 409.71 | −242.88 |
| SE3 → SE4 July | 1,851.37 | 2,235.13 | 1,002.27 | 2,235.13 | +1,959.88 |
| SE3 → SE4 November | 1,883.61 | 3,357.22 | 1,096.35 | 3,357.22 | +3,112.07 |
| SE3 → SE4 pooled | 1,867.49 | 2,796.18 | 1,049.31 | 2,796.18 | +2,535.98 |
| SE1 → SE2 pooled | 1,826.83 | 1,460.21 | 1,658.62 | 1,460.21 | +437.78 |
| SE2 → SE3 pooled | 5,898.07 | 2,829.70 | 905.90 | 2,829.70 | +2,319.81 |

All values are MW. Bias is modeled minus measured power. Only Norway
receives the candidate mapping. Sweden tests the existing physical model
separately. Opposite signs occurred in 506 of 1,344 Norwegian and 110 of
1,344 southern Swedish quarters. Removing the 36 common November diagnostic
quarters leaves pooled MAEs of 411.51 and 2,765.27 MW respectively.

Resampling matched whole UTC days within each week gives descriptive
95% ranges for improvement over the best comparator of −187.60 to
−47.69 MW in Norway and −2,548.16 to −972.86 MW in southern Sweden.
These ranges describe two previously used weeks. They cannot establish
independent performance.

## What materially moves the flow

Materiality is a mean absolute flow change of at least 1% of the nominal
cut rating sum, 30.16 MW in Norway and 101.37 MW in Sweden. Each row
changes one assumption. Positive changes in MAE are worse.

| Cut and change | July movement MW | November movement MW | July MAE change MW | November MAE change MW |
| --- | ---: | ---: | ---: | ---: |
| Norway hydro locations | 61.03 | 59.03 | −44.00 | −41.88 |
| Norway municipal load | 76.83 | 103.02 | +38.24 | +57.57 |
| Norway transformer reactance | 12.49 | 3.75 | +5.73 | +1.30 |
| Norway forward rating | 2.57 | 8.24 | −1.02 | −8.24 |
| Norway open one AC path | 276.91 | 450.70 | +20.03 | −23.83 |
| Sweden transformer reactance | 119.79 | 78.68 | +94.61 | +66.77 |
| Sweden forward rating | 30.33 | 8.02 | −15.83 | −4.13 |
| Sweden open SouthWest Link | 485.36 | 400.74 | −478.41 | −294.16 |

The first two rows use all quarters. Other rows use 56 matched samples
per week at three-hour UTC intervals. Transformer reactance changed
from 0.12 to 0.15 pu. Only the forward rating fell by 10%. The open-path
tests removed `way/289304152-300` or `relation/8184633-300-DC`.
They show sensitivity to network assumptions. No matching operational
outage log establishes that either line was open. Event counts and
curtailed energy are unknown.

Equally optimal physical solutions can reverse the hydro ranking.
Keeping primary action budgets and minimum path deviation within the
registered tolerances gave possible MAE gains from −111.87 to +184.55 MW
in July and −47.56 to +143.77 MW in November on the diagnostic subsets.
The joint range averaged 155.39 and 94.04 MW in Norway. On SE3 → SE4 it
averaged 490.46 MW in July and under 0.01 MW in November. All 56 November
Swedish observations were over 1 MW outside that range. Choosing a different
solver cannot explain that discrepancy. No meter selected a dispatch.

The two Energinet Great Belt ends measure one link. Negate DK1 and retain
DK2 for west-to-east positive MW. Both ends agreed in direction and no
hour had negative net loss. Their differences totaled 522.70 MWh in
July and 663.60 MWh in November. Adding and subtracting 1% of absolute
quarterly flow before hourly averaging implied 867.20 and 679.30 MWh.
Pooled west MAE moved from 276.58 to 275.33 MW and east MAE from 275.45
to 276.69 MW. This is terminal accounting only. No Danish parameter
transfers to the priority cuts.

## Limits and next hypothesis

All modeled dispatches respected thermal and balance tolerances with no
regional shedding or artificial energy above tolerance. The largest
checked constraint error was below 0.000001 MW. Commercial targets
exceeded represented boundary ratings on GB–NO2 (512 and 568 quarters),
NO4–SE2 (647 and 610), NO3–SE2 (0 and 465) and DK1–GB (284 and 404).
These are differences between market targets and grid capacities.
Physical paths were allowed to reroute under the fixed national balance.
The hydro case rerouted 199.40 and 150.51 GWh in Norway. The experiment
cannot establish actual line loadings, simultaneous cross-country
feasibility or that a historical limit was violated.

The next hypothesis is that independently documented exterior routing
and converter setpoints explain more of the SE3 → SE4 error than local
ratings or solver selection. A separate study would need dated switching,
loss and availability records and full-month native measurements.
Keep all release rules, registrations and protected outcomes unchanged.

## Reproduction and rollback

Use the [G01 environment](validation-protocol.md#reproduce-the-checks) with
Python 3.11.9, NumPy 2.3.4, pandas 2.3.3 and SciPy 1.17.1. Use the source
versions in the lock. The private G01 joint outputs, Nordic captures,
grid and crosswalks, both March physical registries, Italian location
exports and verified zone configurations must be present. The runner
restores missing March register exports from these inputs. It does not
download or replace any source. Choose a new run name for every rebuild.

```powershell
python -B -m scripts.reproduce_grid run fresh-check
python -B -m scripts.reproduce_grid verify first
python -B -m scripts.reproduce_grid verify repeat
python -m pytest -q -rs --tb=short tests/test_grid_evidence.py tests/test_grid_study.py tests/test_grid_decision.py
python -m pytest -q -rs --tb=short
python -S -m scripts.verify_foundation
```

The two complete builds under `outputs/data-foundation/g03/v1` produced
identical detailed reports, signed exports and dispatch hashes. Their
summed regional and scoring times were 503.07 and 508.81 seconds.
Jobs overlapped. Each run stores timings in `scorecard/costs.json`
outside the deterministic results. Direct purchases and network
requests were zero.

No production code path changed. To recover the original national and
joint physical traces in a separate directory, run the following command.

```powershell
python -B -m scripts.reproduce_grid controls rollback-check
```
