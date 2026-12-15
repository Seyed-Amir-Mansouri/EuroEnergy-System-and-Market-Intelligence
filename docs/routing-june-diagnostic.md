# June 2026 commercial and physical diagnostics

**The frozen comparison rejected this week.** Missing demand in Bosnia and Herzegovina and Moldova reduced the joint market from 47 to 45 areas and from 92 to 88 corridors. The [coverage audit](routing-independent.md) records the gaps and source checks. June remains reserved for evaluation. This diagnostic cannot establish replication, change model defaults or qualify a forecast.

## Same observations, different routing

The [market report](benchmarks/routing-independent-june-partial-2026.json) covers all 672 UTC quarters on 8–14 June. Calibration used 1–7 June. Two solves produced identical reports and [eight matching pairs of exports](benchmarks/routing-independent-june-checks-2026.json). All cases use the same 38 price zones, 17 domestic spreads and 27 free commercial corridors. The two regional market configurations differ only in the Bulgarian directional transfer limits. Each uses the original solution and a second optimization that minimizes total absolute trade at fixed generation and net positions.

| Configuration | Price MAE, €/MWh | Spread MAE, €/MWh | Generation MAE, MW | Generation excluding realized output proxies, MW | Exchange MAE, MW |
| --- | ---: | ---: | ---: | ---: | ---: |
| National, 31 areas | 41.574 | 12.538 | 269.85 | 402.32 | 1,204.35 |
| Joint, 45 areas | 40.211 | 12.653 | 275.64 | 410.96 | 1,209.29 |
| Joint, minimum gross trade | 40.211 | 12.653 | 275.64 | 410.96 | 1,005.20 |
| Both Bulgarian limits | 40.228 | 12.652 | 275.39 | 410.58 | 1,199.13 |
| Both limits, minimum gross trade | 40.228 | 12.652 | 275.39 | 410.58 | 994.14 |
| Matched observations | 25,536 | 11,424 | 185,675 | 124,530 | 18,144 |

Splitting the market reduced price error by €1.363/MWh and increased spread and generation errors. For the original limits, minimizing gross trade reduced commercial exchange MAE by 204.09 MW (16.9%) and gross traded energy by 1.718 TWh. The maximum change in any net position was below 0.000001 MW. No fixed exchange changed. The second optimization had no access to the observed schedules. Changes to the limits separately reduced primary exchange MAE by 10.16 MW while increasing price MAE by €0.016/MWh. The lowest aggregate exchange error here does not establish a preferred model.

The 278 shared country and fuel series have partial coverage. Only observed values enter the denominator. The narrower generation panel excludes run-of-river hydro, marine, solar, onshore and offshore wind. No case used artificial balancing. Removing the union of artificially balanced intervals retained all quarters. Maximum market balance error was below 0.000001 MW. Full control runs took 45.4 seconds nationally and 61.8 seconds jointly. The repeated regional solves took 9.0–9.6 seconds for clearing and 8.7–9.4 seconds for rerouting, excluding input checks and scoring.

### Why demand went unserved in the model

Each case left 32.166 GWh of modeled demand unserved. Every affected area had fixed commercial exchanges. For each quarter, the positive part of demand minus net imports minus all available generation reproduced the local shortfall. No change in free commercial routing could remove it under those constraints.

| Area | Quarters | Modeled shortfall, MWh | Maximum, MW |
| --- | ---: | ---: | ---: |
| Ireland | 336 | 28,555.49 | 1,240.81 |
| Kosovo | 176 | 1,715.26 | 89.94 |
| Montenegro | 100 | 1,615.15 | 196.67 |
| Switzerland | 7 | 279.78 | 213.40 |

Ireland's largest calibration-week oil output was 0.10 MW. The existing 10% margin limited the oil offer to 0.11 MW. Reported oil output during replay reached 456.9 MW and exceeded modeled availability by 13.381 GWh in total. The model also lacks an offer for 10.260 GWh of reported peat generation. These energy totals can overlap demand already met by other generation. They cannot be subtracted directly from the shortfall. This finding concerns a historical offer proxy. It provides no evidence of actual customer interruptions. A future study should validate independently dated plant availability on development data.

### Commercial schedules

The separate ENTSO-E A09 comparison uses the native resolution on each border. For the original routing, changing both limits reduced error on Bulgaria–Greece from 1,014.80 to 924.64 MW and on Bulgaria–Romania from 1,221.41 to 1,133.87 MW. Error on Greece–southern Italy increased from 149.27 to 151.53 MW. These are 672 observations per border. The three fixed borders use hourly means of four complete quarters. Bulgaria–Serbia differed by 66.08 MW on average. Bulgaria–North Macedonia and Greece–North Macedonia matched exactly. Fixed schedules are inputs and carry no evidence of predictive skill.

## Physical dispatch and meters

The [paired grid audit](benchmarks/routing-independent-june-grid-2026.json) compares seven A11 boundaries over 12:00–13:00 UTC each day. Each row uses 49 border-hours formed from four-quarter modeled means and native hourly measurements. The original grid has 9,974 branches. The extension adds a second Bulgaria–Greece circuit with a proxy rating. The same bus allocations, generation, headroom and demand enter both networks for each market and quarter.

| Network | Market limits | Meter MAE, MW | Bulgaria–Greece MAE, MW | Redispatch, MWh |
| --- | --- | ---: | ---: | ---: |
| Original | Reference | 286.85 | 350.33 | 7,615.24 |
| Original | Both Bulgarian limits | 270.51 | 327.16 | 7,596.51 |
| Extended | Reference | 294.55 | 435.85 | 7,611.53 |
| Extended | Both Bulgarian limits | 275.52 | 401.93 | 7,593.14 |

Changing the market limits reduced meter MAE by 16.34 MW on the original grid and by 19.02 MW on the extension. The extra circuit increased aggregate MAE in both cases. Its rating remains unverified. Keep the candidate separate. Routing trades without changing net positions provides no additional physical observation.

HiGHS used its interior-point method for every solve. Each network needed 32 distinct solves for 56 market and quarter combinations. Reuse required the same time and all five bus input arrays to match exactly. Solver time totaled 145.1 and 145.5 seconds respectively. All archived flows and actions passed the repeated nodal balance, angle, branch rating and action checks. Maximum residuals stayed below 0.00003 MW. Constrained dispatch added zero unserved energy and zero artificial balancing to the market solution over the sampled hours.

## Reproduction

Use the [verified archives](routing-independent.md#reproduction), the [March candidate circuit sources](commercial-routing.md) and a fresh output directory. The regular comparison command must reject the missing areas. The diagnostic separately checks the exact omitted identities, dates, source plan, settings, counts and observation panel. It stores a partial report outside the control directory.

```powershell
$out = 'outputs/data-foundation/routing-independent-2026'
$controls = "$out/controls-01"
$ref = "$controls/june"
python -m scripts.run_independent_replay --window june --case national-eur --output $controls
python -m scripts.run_independent_replay --window june --case joint --output $controls
python -m scripts.run_independent_replay --window june --case compare --output $controls
```

After confirming the expected rejection, use the following commands. The physical checks pin the archived market and network hashes. Review any change in source bytes, numerical environment or output identity before comparing a fresh acquisition.

```powershell
$first = "$out/diagnostic-01"
$second = "$out/diagnostic-02"
$grid = "$out/grid-noon-01"
python -m euroenergy.routing_diagnostic --reference $ref --output $first
python -m euroenergy.routing_diagnostic --reference $ref --output $second
python -m euroenergy.routing_reconciliation --reference $ref --runs $first $second --output "$out/reconcile-01.json"
python -m euroenergy.routing_grid --reference $ref --runs $first --grid-root $grid --case original
python -m euroenergy.routing_grid --reference $ref --runs $first --grid-root $grid --case extended
python -m euroenergy.routing_grid --reference $ref --runs $first --grid-root $grid --case audit --output "$grid/checked-01.json"
python -m pytest -q tests/test_routing_diagnostic.py tests/test_balkan_grid_week.py
```

Both grid audits produced byte-identical reports from the same constrained solves. Fresh runs record their own timings and solution hashes. The June market report excludes elapsed times for exact numerical comparison. The reconciliation report retains both sets of timings.
