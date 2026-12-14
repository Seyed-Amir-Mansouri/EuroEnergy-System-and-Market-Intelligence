# Nordic flow-based market replay

This March development study evaluates how European prices, dispatch and power flows change when the market uses the Nordic day-ahead network constraints. All nine cases clear the same 47 areas on 672 quarters from 23 March 00:00 through 30 March 00:00 UTC, end exclusive. Only the transfer representation and Norwegian reservoir offers vary. The [audited European replay](european-price-evidence.md) supplies the common inputs and comparison panel.

## What the sources establish

The [Nordic RCC explanation of bilateral scheduled exchange](https://nordic-rcc.net/flow-based/qa-post-go-live/) describes why schedules between individual zones may exceed physical transfer capacities even when the net positions are correct. A schedule peak is a poor proxy for a physical branch limit. [JAO’s Nordic handbook](https://publicationtool.jao.eu/PublicationHandbook/Nordic_PublicationTool_Handbook_v1.8.1.pdf#page=14) defines the monitored constraints and synchronous groups. Its [post-coupling definition](https://publicationtool.jao.eu/PublicationHandbook/Nordic_PublicationTool_Handbook_v1.8.1.pdf#page=15) gives the expected flow calculation. The [January 2026 edition](https://publicationtool.jao.eu/PublicationHandbook/Nordic_PublicationTool_Handbook_v1.5.pdf#page=19) documents the publication interface.

The [JAO Nordic service](https://publicationtool.jao.eu/nordic/) supplied 126 successful response batches covering the spring clock change. The raw archive, including individual identifiers, stays local. Each receipt records endpoint, filter, UTC interval, unit, step, use, response SHA-256, retrieval time and source modification time. These historical snapshots cannot establish first publication or a complete revision history. Review JAO terms before reusing data.

| API product and filter | Batches | Rows | Role |
| --- | ---: | ---: | --- |
| `finalComputation`, NonRedundant | 56 | 79,228 | Constraints on dispatch |
| `finalComputation`, Border_CNEC_ | 28 | 49,728 | Project positions onto monitored flows |
| `fbDomainShadowPrice`, Netposition_ | 14 | 20,832 | Verify positions after solving |
| `fbDomainShadowPrice`, Border_CNEC_ | 28 | 49,728 | Check projection against published expectations |

For 23 March 2026 00:00–00:15 UTC the separate `netPos`, `borderFlowSDAC` and `nmba` queries returned HTTP 200 with no rows. This establishes only the result of that probe. The documented net-position and border monitors in the shadow-price product provided the complete retrospective comparison. No substitute non-market allocation series was inferred.

## Method

The market uses 12 bidding zones and 19 virtual terminals from [JAO table 1](https://publicationtool.jao.eu/PublicationHandbook/Nordic_PublicationTool_Handbook_v1.8.1.pdf#page=5). Exports increase a zone's real position. A terminal drawing power from it has a negative virtual position. The five paired links are Great Belt, Skagerrak, Konti-Skan, Fenno-Skan and SouthWest Link. Nine other terminals connect to external markets. The British Viking Link and North Sea Link remain fixed in the energy balance, outside the coupled positions. Their forecast effects are already represented in the published offsets.

For every quarter the market constrains the sum of shift factors times positions to the published remaining available margin. The raw domain keyed by mRID preserves distinct contingencies with repeated names. The solver uses ten independent AC transfer variables to represent all balanced injections in the connected Nordic AC system. DK1 balances separately. The AC variables have no unique bilateral interpretation and are discarded. The 100 GW numerical guard must remain inactive. Internal links are lossless, so terminal losses and ramping remain limitations.

The projection adds the published zero-position offset (`fall`) to each monitor's weighted net position. Opposite directions must agree after sign reversal. With the published positions, both the maximum flow reconstruction error and the maximum margin excess were 0.00003 MW, within the 0.0001 MW rounding tolerance. The post-auction files are read only by validation. A published expected flow is a separate benchmark from a meter observation.

### Controlled alternatives

- **Control** preserves all original bilateral limits, including [Swedish reference limits](nordic-replay.md). Its SE3–SE4 exchange is combined. The projection diagnostic assumes zero separate SouthWest Link flow. Any apparent constraint violations depend on that split.
- **Retain external** replaces the internal Nordic transfer limits with JAO constraints and intersects the nine external terminal limits with the previous bilateral bounds. This approximates constraints in neighbouring markets. The previous bounds can themselves be restrictive.
- **Nordic only** applies the published Nordic domain without those nine proxies. Non-Nordic corridors, fixed British schedules and time-varying Italian limits are the same in all cases. The full neighbouring capacity calculation regions are outside this experiment.

Each network is tested with three Norwegian reservoir assumptions. The original bids are €90/MWh. The median case uses the prior week's median zonal prices. The block case uses 16–22 March A75 B12 production quantiles at 10%, 30%, 50%, 70%, 90% and the maximum as cumulative MW thresholds. Remaining capacity forms the last block. The first bid is the lower of €1/MWh and the price tenth percentile, followed by price quantiles at 20%, 40%, 60%, 80%, 95% and 100%. The offers are divisible and preserve available MW. They approximate a rising supply curve. They do not identify actual producer bids, water budgets or reservoir constraints. Swedish offers retain their original zonal medians.

## Results and choice of configuration

Use **blocks with retained external limits** as the candidate for a fresh price reconstruction test. It reduced mean absolute error across 38 observed zones from €44.10 to €37.59/MWh. Nordic price error fell from €38.50 to €20.58/MWh. Real Nordic net position error fell from 1,143 to 797 MW. The median case was slightly stronger on domestic spreads. Keep **fixed offers with retained external limits** as the separate flow benchmark. It achieved the lowest errors for generation, common commercial exchanges and the combined quarterly meter panel. No case is approved for deployment.

These choices were made on the development week. The [July and November comparisons](independent-replay.md) concern earlier configurations. Both remain frozen. The [August and October study](nordic-independent.md) fixes the comparison of the revised methods before accessing those outcomes. The Germany–Luxembourg forecast holdout remains sealed under the [existing release rules](pilot-validation.md).

### Market and flow errors

Each price column reports MAE in €/MWh. The last three columns report MAE in MW. The common European panel has 25,536 zonal price observations and 11,424 domestic spreads. The Nordic subset covers 8,064 prices and 6,720 spreads. There are 197,049 nonnegative country and fuel generation observations and 18,144 free commercial exchanges. Each meter score covers the same 7,836 quarters across 12 cuts.

| Reservoir bid | Network | Europe price | Europe spread | Nordic price | Nordic spread | Generation | Exchange | Meter |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Fixed | Control | 44.10 | 18.78 | 38.50 | 23.31 | 334.26 | 1,393.02 | 705.98 |
| Fixed | Retain external | 41.68 | 17.60 | 32.10 | 21.30 | 328.14 | 1,369.79 | 429.88 |
| Fixed | Nordic only | 42.14 | 17.51 | 33.09 | 21.14 | 329.90 | 1,372.25 | 467.31 |
| Median | Control | 40.24 | 15.96 | 27.62 | 18.51 | 331.71 | 1,437.65 | 740.32 |
| Median | Retain external | 37.64 | 13.04 | 20.70 | 13.54 | 328.49 | 1,383.96 | 570.29 |
| Median | Nordic only | 37.92 | 13.22 | 21.34 | 13.86 | 329.77 | 1,399.03 | 612.76 |
| Blocks | Control | 40.65 | 16.97 | 29.08 | 20.22 | 331.73 | 1,409.70 | 700.96 |
| Blocks | Retain external | 37.59 | 13.20 | 20.58 | 13.82 | 331.25 | 1,400.09 | 537.32 |
| Blocks | Nordic only | 38.01 | 13.36 | 21.59 | 14.08 | 330.03 | 1,398.07 | 588.63 |

The [machine-readable benchmark](benchmarks/march-2026-nordic-domain.json) includes the common 662 quarters without market diagnostics, generation excluding realized output proxies, all cut scores, run times and source digests. The control reproduced the archived prices exactly. Generation and transfers matched within 0.00000000002 MW. The six constrained cases respected every margin within 0.00001 MW. All nine cases had 38,471.79 MWh unserved, 951.68 MWh artificial absorption, zero artificial supply and ten flagged quarters across Europe. Exported market balances reconciled within 0.000000002 MW. Unadjusted border projections retained up to 1.17 MW of nodal mismatch. The projection is a monitoring calculation, separate from market energy accounting and the regional grid solver.

### Meter interpretation and regressions

The eight external Norwegian cuts and NO2–NO5 use signed, bidirectional ENTSO-E A11 observations on all 672 quarters each. The three Swedish cuts use 596 [Svenska kraftnät observations](nordic-replay.md) each. Missing values are excluded. The Swedish SE3–SE4 comparison sums the AC monitor and the separate sending end of the SouthWest Link. Norway's three international converter links use the Norwegian terminal. Great Belt uses 168 [Energinet settlement hours](nordic-replay.md), separately at each end. Modelled MW are averaged within each observed hour.

- Comparing the fixed control's bilateral transactions directly with meters gives 1,015.21 MW MAE. Applying the same JAO projection used by the new cases reduces this to 705.98 MW. The additional reduction to 429.88 MW measures the effect of replacing internal transfer proxies. JAO's own post-clearing expected flows differed from meters by 139.11 MW. They are derived from market positions and cannot substitute for physical measurements.
- The fixed case with retained external limits improved NO4–SE2 from 228.6 to 84.5 MW and NO2–NO5 from 760.9 to 308.2 MW. At NO4 the reservoir bid was also the simulated price every quarter. Price MAE rose from €68.21 to €75.34/MWh. The block case brought it down to €8.99/MWh.
- The block case with retained limits performed best across the nine cuts that include AC paths, at 403.94 MW. It performed worse on all three international Norwegian converter links than the fixed case with the same network. For example, DE-LU–NO2 rose from 542.4 to 1,156.2 MW. Common commercial exchange error also rose above the original control.
- The fixed case with retained limits slightly worsened NL–NO2 from 208.3 to 210.0 MW. Releasing external bounds raised this to 445.7 MW and placed 597 quarters outside the previous 433 MW proxy. This supports checking the neighbouring capacity calculation region before removing the proxy.
- With fixed offers and retained external limits, Great Belt exceeded the earlier ±180 MW schedule proxy in 635 quarters. Mean signed error at the western end was −324.60 MW, indicating excess westbound transfer. MAE rose from 320.2 to 374.6 MW at that end and from 321.4 to 371.2 MW at the eastern end. The next comparison should distinguish bid effects, coupled losses and ramp limits before attributing the discrepancy to network capacity.

## Reproduction

Start from the [audited March experiment](european-price-evidence.md#reproduction), the [Norwegian archives and NO5–NO2 meter](zonal-replay.md) and [Swedish and Danish observations](nordic-replay.md). The default reference is `outputs/data-foundation/market-geography/audited-march-2026`. Use a new capture folder for a new snapshot. The commands below resume complete JAO batches, reject incomplete captures and write results to new paths. Retrieving the external Norwegian A11 files requires `ENTSOE_API_KEY` in the environment. Reading the local files requires no key.

```powershell
$study = 'outputs/data-foundation/nordic-domain/reproduction'
if (Test-Path -LiteralPath $study) { throw 'Choose a new study directory' }
$meter = 'data/raw/entsoe/norway-external-physical-march-2026'
if (Test-Path -LiteralPath $meter) {
    python -m euroenergy.nordic_meters --output $meter
} else {
    python -m euroenergy.nordic_meters --output $meter --acquire
}
if ($LASTEXITCODE -ne 0) { throw 'Incomplete Norwegian A11 meters' }
foreach ($kind in 'domain', 'monitor', 'positions', 'outcome') {
    python -m euroenergy.nordic_archive --kind $kind --acquire
    if ($LASTEXITCODE -ne 0) { throw "Incomplete JAO archive for $kind" }
}
python -m euroenergy.nordic_replay --output "$study/market"
if ($LASTEXITCODE -ne 0) { throw 'Incomplete March replay' }
python -m euroenergy.nordic_validation --run "$study/market" --output "$study/validation.json"
if ($LASTEXITCODE -ne 0) { throw 'Meter or domain check failed' }
python -m euroenergy.nordic_benchmark --run "$study/market" --validation "$study/validation.json" --output "$study/benchmark.json"
if ($LASTEXITCODE -ne 0) { throw 'Benchmark export failed' }
python -m pytest -q
```

The recorded local files are `outputs/data-foundation/nordic-domain/market-03/run.json` and `outputs/data-foundation/nordic-domain/validation-03.json`. A fresh solve changes the elapsed times and dependent hashes. Compare the source digests, individual solution hashes and error measures separately. Run times cover clearing, projection and per-quarter checks. They exclude acquisition, source loading, file export and meter validation. The recorded run overlapped other local work.

A second solve in `market-04` reproduced all 45 solution file hashes. All validation fields except the run digest were identical. A separate 16-document capture on 14 December 2026 reproduced all 5,376 external meter values with zero MW difference. Its receipt SHA-256 is `1cffa371307c28df2eb250b58a8392b2c90b9e0b1ac6b015f7bb6a256d4789cd`. Run the following check on the two local snapshots. To retrieve a later vintage, choose a new output directory and add `--acquire`.

```powershell
python -m euroenergy.nordic_meters --output data/raw/entsoe/nordic-external-meters-20260323/capture-01 --compare-with data/raw/entsoe/norway-external-physical-march-2026
```
