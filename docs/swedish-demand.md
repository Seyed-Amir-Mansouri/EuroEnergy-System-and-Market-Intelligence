# Swedish demand and independently checked border flows

The 15 December 2026 acquisition recovered the previously inaccessible Swedish observations from the [ENTSO-E Transparency Platform](https://www.entsoe.eu/data/transparency-platform/). The [comparison report](benchmarks/march-2026-swedish-demand.json) tests the new demand observations across the nine existing [Nordic development cases](nordic-domain.md). The [source inventory](benchmarks/entsoe-delivery-evidence-2026.json) also covers the Norwegian March inputs and the frozen July and November price and Italian capacity panels.

## Source recovery

* **16–29 March 2026 UTC.** The original requests for Swedish A65 load, A75 generation and A09 day-ahead schedules returned 10 read timeouts and 26 HTTP 599 responses. All 36 replacement documents passed the registry, clock, unit and coverage checks. These contain four area loads, four sets of generation by production type and 28 directional schedules over 1,344 quarters. The earlier attempts remain in the local archive.
* **23–29 March 2026 UTC.** The original SE2–SE3 check had two A11 physical-flow timeouts and two A09 HTTP 599 responses. All 12 new A11 and A09 requests for both directions on SE1–SE2, SE2–SE3 and SE3–SE4 returned documents. All six schedules are complete. Net schedules agreed exactly with the corresponding week from the longer capture.
* **28 March 2026 from 04:00 to 22:45 UTC inclusive.** Both directions of all three physical borders lack 76 readings. The gaps coincide with those in [Svenska kraftnät's physical flow data](https://data.svk.se/dataset/net_cross_border_physical_flows) (CC BY 4.0). Both sources yield 596 paired observations per border and agree within 0.005001 MW. They may share upstream measurements. A missing physical reading remains unknown. Using a commercial schedule in place of a meter would change the comparison. For example, on SE2–SE3 the mean absolute difference between the two was 1,838.29 MW across the 596 shared quarters.

## Matched experiment

Only the allocation of Swedish load changed. The original cases allocate the national profile with eSett consumption shares. The alternative uses the four published A65 loads directly. Each quarter retains the national total within 0.000001 MW. The common total is 2,724.906 GWh. Half the sum of absolute zonal changes, integrated at 15 minutes, is 172.155 GWh or 6.32% of demand. Mean absolute changes were 343.06 MW in SE1, 682.07 MW in SE2, 648.08 MW in SE3 and 376.25 MW in SE4.

The evaluation re-solves the unmodified control against the original 47-area reference. It checks each new solution against the intended load, offer limits, retained transfers, net positions and network constraints. Offers, reservoir calibration, topology and all non-Swedish loads stay fixed. A75 supplies a separate check of total generation in each Swedish zone. It is excluded from the load change. The historical market still uses realised renewable production proxies. Results are retrospective and cannot support forecast acceptance.

Each pair below shows original shares → measured zonal demand. Price MAE covers 25,536 zone-quarters. Generation MAE covers 2,688 Swedish zone-quarters. Swedish physical MAE covers the 1,788 measured border-quarters. Full meter MAE covers 7,836 readings, with the original meter sources preserved. The report also checks SE3–SE4 with the parallel SouthWest Link included in the projection.

| Existing case | European price €/MWh | Swedish generation MW | Swedish physical MW | Full meter panel MW |
| --- | ---: | ---: | ---: | ---: |
| control | 44.105 → 44.111 | 1,117.75 → 1,117.40 | 1,198.35 → 1,240.47 | 705.98 → 713.70 |
| retain_external | 41.682 → 41.877 | 1,003.12 → 990.87 | 862.04 → 857.04 | 429.88 → 423.92 |
| nordic_only | 42.136 → 42.272 | 1,017.76 → 1,007.80 | 928.18 → 918.49 | 467.31 → 461.58 |
| water_control | 40.242 → 40.248 | 1,111.72 → 1,110.34 | 1,127.47 → 1,126.55 | 740.32 → 747.36 |
| water_retain_external | 37.638 → 38.257 | 864.24 → 858.61 | 828.87 → 825.55 | 570.29 → 566.13 |
| water_nordic_only | 37.922 → 38.556 | 869.06 → 865.89 | 915.01 → 906.13 | 612.76 → 606.96 |
| blocks_control | 40.648 → 40.652 | 1,117.40 → 1,117.33 | 1,085.87 → 1,080.16 | 700.96 → 706.99 |
| blocks_retain_external | 37.589 → 38.179 | 933.76 → 925.32 | 809.48 → 817.01 | 537.32 → 543.58 |
| blocks_nordic_only | 38.011 → 38.497 | 936.99 → 926.88 | 911.83 → 898.97 | 588.63 → 588.02 |

Measured loads improved Swedish generation in nine cases, Swedish physical flows in seven and the full meter comparison in five. European price MAE worsened by €0.004–0.634/MWh in every case. Only two cases improved the European spread comparison. All retained the same 38.47 GWh of unserved energy and 0.952 GWh of artificial absorption. Direct Swedish schedule MAE rose in all three transport controls. A flow-based clearing has no unique bilateral AC trade, so no such bilateral schedule score is assigned to those six cases. The full commercial exchange comparison remains available on the common panel.

The existing price benchmark remains the reference. The best full-meter result is the measured-load `retain_external` case. Its price error remains well above the original `blocks_retain_external` case. Keep both configurations available for a new independently frozen period. The current March evidence cannot establish out-of-sample improvement. The nine clearing and verification times sum to 109.14 seconds originally and 144.54 seconds for the measured case. These runs overlapped different local workloads and are unsuitable for inferring an algorithmic slowdown.

## Interface and scope

The [versioned ENTSO-E reader](../euroenergy/entsoe_evidence.py) validates 198 source documents over 190 distinct delivery scopes. Eight cross-border schedule directions are present in both the Norwegian and Swedish archives. The audit verifies the native cadence and every normalised MW value before counting each shared direction once. A second receipt with different values fails. Validation and reconstruction use separate roles and can cover some of the same dates.

| Product | Documents | Native intervals after duplicate checks | Missing directional quarters |
| --- | ---: | ---: | ---: |
| A65 actual load | 9 | 12,096 | 0 |
| A75 actual generation | 9 | 12,096 | 0 |
| A09 day-ahead schedules | 64 | 56,784 | 0 |
| A11 physical flows | 8 | 4,920 | 456 |
| A44 independent prices | 76 | 102,144 | 0 |
| A31 Italian offered capacities | 32 | 43,008 | 0 |

Counts use the document delivery clock, independent of the number of production categories. Fourteen distinct A09 scopes use hourly schedules. They retain their hourly designation after expansion onto a quarter-hour grid. A11 gaps above are counted per direction, equivalent to 228 missing signed readings. The [independent price and capacity observations](independent-replay.md) cover 29 June–12 July and 2–15 November 2026 UTC including calibration. This audit rechecks the frozen inputs without changing those experiments.

The local `documents.json` records dataset, unit, ordered areas and EICs, usage, terms reference, native cadence, delivery bounds, gaps, document ID, revision, source timestamps and SHA-256 digests. Documentation of retrieval and document creation cannot establish first publication or completeness of revisions. Every record is marked ineligible for forecasting. Review provider terms before redistribution. The tracked report contains aggregate counts and hashes. The interface covers six Web API products. Other providers, technical availability, weather, outages and commodities need separate source-specific checks.

## Reproduction

Use the repository root, original source archives and Nordic replay files listed in [the March study](nordic-domain.md). The following commands reuse the archived observations offline. Choose a new output directory. With a fresh baseline solve, keep its original benchmark and validation hashes together. The paired comparison below explicitly verifies the archived `market-03` results.

```powershell
$sw = 'data/raw/entsoe/sweden-20260316-recheck-20261215'
$meters = 'data/raw/entsoe/sweden-20260323-recheck-20261215'
$study = 'outputs/data-foundation/nordic-domain'
$out = "$study/swedish-demand-reproduction"
python -m euroenergy.nordic_replay --swedish-archive $sw --output $out
python -m euroenergy.nordic_validation --run $out --swedish-archive $sw --output "$out/validation.json"
python -m euroenergy.nordic_benchmark --run $out --validation "$out/validation.json" --output "$out/benchmark.json"
python -m euroenergy.entsoe_evidence --swedish-archive $sw --meters $meters --output "$out/evidence"
python -m euroenergy.swedish_benchmark --swedish-archive $sw --meters $meters `
    --baseline "$study/market-03" --original-scores "$study/validation-03.json" --trial $out --output "$out/comparison.json"
```

For a new vintage with a configured ENTSO-E API key, set `$sw` and `$meters` to unused folders and run these acquisition commands first. A later source revision may change the result. Retain the original capture.

```powershell
python -m euroenergy zonal-archive --registry data/sweden-market-march-2026.json --output $sw
foreach ($i in 1, 2, 3) {
    $from = "SE$i"
    $to = "SE$($i+1)"
    python -m euroenergy zonal-archive --registry data/sweden-market-march-2026.json `
        --meter-pair $from $to --meter-start 2026-03-23T00:00Z --output "$meters/$from--$to"
}
```
