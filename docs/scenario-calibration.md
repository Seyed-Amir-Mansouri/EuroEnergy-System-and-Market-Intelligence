# G05 · Reproducing the continuous European scenarios

The question is whether a preference for keeping water in seven reservoirs
can improve long-term price calibration across four planning years. This
is a development comparison on local planning files. No future market
observation, held-out forecast, metered validation panel or buyer record
enters it. All input series and interval exports stay private.

## Which scenarios are being compared?

The [G04 decision](hydro-decision.md) retained the original allocation and
water policy. Its [handoff](benchmarks/hydro-handoff-v1.json) fixes the
original archive, index and inputs. G05 keeps all its shortages and uses
the original prices. The separate G04 terminal-value replay remains a
diagnostic.

The [G05 plan](../data/validation/scenario-calibration-v1.json) and
[dispatch manifest](../data/validation/scenario-calibration-lock-v1.json)
at `9520305` register one new full replay. It adds the existing
[stock preferences](benchmarks/hydro-guidance-v1.json) for SE01, NON1,
NOS3 and FI00 conventional reservoirs, and three PT00 reservoirs. The
model charges €30 per MWh below the desired stock at each designated
checkpoint. A checkpoint deficit measures distance from a preference.
A recurring deficit can incur the cost again. It creates no electricity.
The model keeps its original hard reserves, offer costs, dated stock limits,
starting water, inflows, weather, generation fleet, links and demand.

Earlier [short cases](hydro-episodes.md) found lower unmet load and greater
closing depletion with these preferences. A separate [2050 experiment](pilot-validation.md)
showed that lower mean absolute error could coexist with a larger mean
price bias. This study asks how those effects persist when each day
inherits the previous day's stocks across the entire chronology.
Using full-year planning profiles to construct water guidance conditions
the dispatch on those scenarios. It supplies no forecast at a market cutoff.

Both cases have 8,794 consecutive daily commitments, each of 96 quarters.
The optimizer sees 48 hours on all days except the final day, which has
24 hours available. The archive begins at 23:00 UTC on 3 December 2026
and ends just before 23:00 UTC on 31 December 2050. The dispatch never
reinitializes storage or response budgets on a change of calendar year.
An annual export splits the 23:00 UTC commitment at midnight UTC. The
first and last UTC years therefore contain 2,692 and 35,036 quarters.

## Matched reference

The [analysis registration](../data/validation/scenario-analysis-v1.json)
binds the source exports and the analysis code. The six phases use the
ERAA 2026 and 2028 inputs followed by four TYNDP 2026 National Trends+
profiles. Each intervening year repeats the applicable profile, with
dated storage interpolation. Demand includes fixed schedules from the
reference outputs, including EV charging, electrolysis and prosumer
exchanges. Nuclear availability is also conditioned. The original assembly
and scoring extracts come from the same dashboard archive. All 1,662
shared arrays agree element for element. The scoring extracts add 91
other non-renewable generation arrays.

| Reference | Weather | Matching hours | Physical quarters | Matched price quarters | Price zones | Positive EU27 weights |
|---|---|---:|---:|---:|---:|---:|
| 2030 | WS003 | 8,760 | 35,040 | 35,040 | 55 | 38 |
| 2035 | WS032 | 8,760 | 35,040 | 35,040 | 55 | 38 |
| 2040 | WS065 | 8,760 | 35,136 | 35,040 | 55 | 38 |
| 2050 | WS091 | 8,759 | 35,036 | 35,036 | 49 | 32 |

Keep 29 February 2040 in storage and energy accounting. The 365-day
weather reference has no corresponding prices that day. Berlin year-end
cuts off the last UTC hour of the 2050 reference. Only matching complete
hours enter the price comparison.

Compare each modeled quarter with its published hourly price. Weight
absolute error by published EU27 native demand in MWh. For the aggregate
Italian price in 2050, combine modeled areas using positive modeled
demand with an arithmetic fallback when all weights are zero. The
package comparison and a second calculation from the annual exports must
agree on the matched load to 0.001 MWh and on price statistics to
€0.0000001/MWh. Each anchor has a quarter of the primary score. The
screen requires a 20% reduction in the unrounded mean and permits at most
5% deterioration at any one anchor. Ties at those two thresholds pass.

The arithmetic regional MAE covers every matched quarter. Weighted
regional error uses the local native demand where available. Price spreads
use the left price minus the right price for each unordered pair of
reference nodes. Each pair gets the same weight in the reported mean.
DJF, MAM, JJA and SON refer to UTC calendar months. The analysis repeats
the mean comparison leaving out each anchor in turn. Four conditioned
years with repeated profiles do not support sampling probabilities.

The [secondary price study](../data/validation/scenario-price-states-v1.json)
groups areas only along equal-price routes with slack in both directions.
It distinguishes local shortages, connected shortages, the €4,000/MWh
scarcity price, matching offers dispatched inside their bounds and
storage activity. The first matching category takes precedence. An
aggregate national price stays in its own category. These are simultaneous
conditions. Neither an equal price nor a binding limit identifies the
effect of building a line or changing a plant. This diagnostic cannot
select a model. The [March interventions](scenario-drivers.md) have a
separate historical clock and no role in the annual price weights.

## Local rerun

Use the repository root, the private archives and the [documented Python
environment](validation-protocol.md#reproduce-the-checks). Keep the original
lock files. Each fresh computation uses a new directory. A change to a
frozen input or executable requires its own reviewed study. The following
commands use `run-02` for a new comparison. Stop on any failed command.

```powershell
$env:PYTHONPATH = (Join-Path (Get-Location) 'outputs/data-foundation/italian-geo-dependencies') + ';' + (Join-Path (Get-Location) 'outputs/data-foundation/solver-test-dependencies') + ';' + (Join-Path (Get-Location) 'outputs/pilot/local-test-dependencies')
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
python -B -m scripts.hydro_scorecard
python -B -m scripts.verify_scenario_drivers
python -B -m scripts.scenario_review original --name run-02
python -B -m scripts.scenario_price_states original --name run-02
python -B -m scripts.scenario_calibration --name run-02
python -B -m scripts.scenario_review stock --name run-02 --dispatch run-02
python -B -m scripts.scenario_price_states stock --name run-02 --dispatch run-02
python -B -m scripts.scenario_scorecard --name run-02 --dispatch run-02
python -m pytest -q -rs --tb=short
python -S -m scripts.verify_foundation
```

The retained reference is an existing immutable solve. The original
analysis rereads all its committed windows and rebuilds all four KPI
comparisons. The stock command solves the whole horizon and runs the
native physical audit. The analysis commands check the six price stacks,
all original commitment clocks, physical balances and capacity limits.
Each path must reproduce the effective hard floor calculated from the
same underlying reserve and its own incoming stocks. The comparison
also hashes every other physical input across the complete lookaheads.

For a confirmed interruption only, retain the failed directory. Use
`python -B -m euroenergy scenario-recover` with that run's single stopped
staging directory and unchanged configuration, following the [recovery
procedure](hydro-replay.md). Store the new checkpoint inside
`outputs/data-foundation/g05/stock-v1`. Supply it to the same G05
calibration command using `--checkpoint` and a fresh `--name`. Verify
the recovered indexed prefix, its boundary stocks and response usage
before accepting a resumed solve. Never restart at a later year with
new stocks.

## Reading the private output

Within `outputs/data-foundation/g05/analysis-v1` each scenario has a
separate directory, manifest and checksums. The original 48-hour source
windows include uncommitted lookahead data. For analysis use the
annual files below. They contain only committed observations.

| File under each UTC year | Contents |
|---|---|
| `quarters.npz` | UTC seconds, ordered area IDs and quarter × area matrices. Prices use €/MWh. Power uses MW. Positive imports enter an area. Generation excludes response and storage discharge. |
| `areas.csv` | Prices, negative-price hours, wind and solar capture prices, unused available renewable energy, imports, storage, response and shortages. |
| `offers.csv` | 1,224 offer rows with phase, costs, operating quantities, partial dispatch, price matches and supported direct CO₂. |
| `routes.csv` | Positive and reverse MWh for each of the 192 ordered corridor labels. Respect [direction changes](planning-bridge.md) between phases. |
| `storage.csv` | 141 opening and closing stocks, inflow, stored pumping, release and spill in MWh. |
| `annual.json` | Annual totals and matched reference diagnostics where available. |
| `zone_season.csv`, `spreads.csv` | All regional and seasonal price comparisons and signed pairs at anchor years. |
| `kpi.comparison.json` | Benchmark calculation and source digests at anchor years. |

For a zone, multiply the sum of quarter-hour MW by 0.25 to get MWh.
Capture price equals the sum of generation times price divided by the
sum of generation. Missing generation leaves the capture price undefined.
Unused renewable availability is a modeled curtailment proxy. It does
not establish metered curtailment, compensation or cause. The thermal
emissions factors reproduce the offer carbon component divided by the
dated CO₂ price, including the applicable fuel share. Other non-RES uses
its published factor. Blank factors indicate unsupported or inapplicable
rows. Totals cover modeled direct emissions for the supported offers
only. They exclude upstream and lifecycle emissions.

The paired directory holds the annual regional changes, price and
spread regressions, seasonal shortage changes and a signed physical
decomposition. More generation, imports, demand response or discharge
reduce net shortfall. More charging increases it. Count the positive
loss of deliverable closing stock for each store without crediting a
gain at a different store. Report system shortage hours once per
affected quarter and area-hours once per affected area-quarter.

## Rollback

Nothing changes the production defaults. To verify and select the
original G04 paths without deleting any results or rewriting history,
run these commands in the same environment.

```powershell
python -B -c "from scripts.hydro_reference import control, evidence; control(evidence()[1])"
$case = 'outputs/data-foundation/commodities/other-non-res'
$inputs = "$case/continuous-inputs/scenario.json"
$dispatch = "$case/continuous-2026-2050-resumed"
```
