# German and Luxembourg pumped storage in the 2026 planning network

The [2026 comparison](benchmarks/eraa-closed-loop-2026.json) checks an alternative assignment for the DE00 and LUV1 planning nodes in ERAA 2024. The revised case recovers a usable 5,000 MWh energy stock and 1,100 MW of pumping at LUV1. It increases the number of storage records linked to positive generation from 115 to 116 of 119. LUG1 remains separate. These planning nodes do not identify a particular bus or establish a change to the historical DE-LU bidding zone.

## Evidence and interpretation

The local ENTSO-E ERAA 2024 `Dashboard_raw_data.zip` is pinned by SHA-256. The source members are `Dashboard_raw data/GenerationCapacities.xlsx`, `Hydro capacities.csv` and `Storage.xlsx`. All three refer to target year 2026. The generation and storage sheets use the final edition. The storage volumes are in TWh and are converted to MWh. The [source inventory](source-inventory.md) records the source coverage and reuse limits.

| Node | General generation table (MW) | Hydro turbine (MW) | Hydro pump (MW) | Closed-loop energy (MWh) |
| --- | ---: | ---: | ---: | ---: |
| DE00 | 7,623 | 6,322.84 | 6,428.6 | 336,129.7772 |
| LUV1 | No entry | 1,300 | 1,100 | 5,000 |

The two turbine ratings sum to 7,622.84 MW, within 0.16 MW of the general table's whole-MW figure. The 2026 HVAC limit is 1,300 MW in each direction throughout the 8,760 source hours. The revised case replaces the aggregate with the two turbine ratings. Adding LUV1 on top of the aggregate would count another 1,300 MW. Market participation is inferred from this reconciliation. The model requires the original capacity evidence, energy stocks, pump ratings and full transfer series.

The 2028 edition already lists LUV1 independently with 1,300 MW of discharge, 1,100 MW of charge and 10,000 MWh of storage. The new option leaves 2028 and all later anchors unchanged. In the 2026 anchor, FR00 pondage and NON1 and NOS1 open-loop stocks still have no matched positive generating capacity.

## Matched opening week

Both cases use the full reserve horizon from 3 December 2026 at 23:00 UTC to 31 December 2050 at 23:00 UTC. We solved eight days with 48 hours of lookahead and compared only the first seven days, through 10 December at 23:00 UTC exclusive. Each day contributes 96 committed quarters and has another 96 quarters of foresight. All 140 control arrays from the seven windows match the original full chronology within 1e-6 absolute tolerance. The comparison preserves the original 120 areas, 141 storage columns, offers, demand, transmission limits and inflows.

| Metric across 672 quarters | Archived assignment | Split assignment |
| --- | ---: | ---: |
| Opening LUV1 turbine limit (MW) | 600.06 | 1,300.00 |
| Opening LUV1 pump limit (MW) | 507.75 | 1,100.00 |
| Opening LUV1 energy limit (MWh) | 4,616.01 | 7,308.01 |
| LUV1 pumping energy (MWh) | 13,504.32 | 24,488.43 |
| LUV1 generation (MWh) | 12,014.82 | 22,156.95 |
| Absolute DE00–LUV1 exchanges (MWh) | 25,519.14 | 46,645.38 |
| Mean DE00 price (€/MWh) | 88.89 | 89.26 |
| Unserved energy and artificial balancing (MWh) | 0 | 0 |

The model interpolates storage limits between 1 January 2026 and 1 January 2028. The control already has part of the 2028 capacity in December 2026. The absolute price change averaged €0.363/MWh for DE00 and €0.031/MWh across all areas. The largest single change was €60.97/MWh. These are sensitivities between simulations. Neither case has an observed future price benchmark.

The eight-day solves took 31.30 and 29.55 seconds respectively, excluding input preparation and the audit. Both passed balance, stock continuity and capacity checks. Maximum market residuals were below 5e-11 MW and storage residuals below 4e-9 MWh. The comparison covers the opening week only. The [full comparison through 2050](closed-loop-trajectory.md#full-comparison-through-2050) supports keeping the original storage allocation as the reference.

The [180-day comparison](closed-loop-trajectory.md) extends the same experiment through 1 June 2027 at 23:00 UTC. It traces regional increases in unserved energy to changes in net imports and reservoir output.

## Reproduction

Use a fresh work directory and the local [planning archives](source-inventory.md#reproduction). The preparation step checks the full rebuilt case against the archived inputs with the specified split, removes the extra weather metadata for the paired experiment, restores the control ordering and binds the storage envelope. The solve and comparison commands check the resulting digests.

```powershell
$case = 'outputs/data-foundation/commodities/other-non-res'
$hourly = 'outputs/pilot/verification-2026-12-04/nt-plus-hourly'
$work = 'outputs/data-foundation/eraa-closed-loop/reproduction'
python -m euroenergy tyndp-scenario --reference-root "$case/reference-root" `
    --eraa-bridge --eraa-hydro-archive data/raw/eraa-bridge/Dashboard_raw_data.zip `
    --condition-on-nt-plus --hourly-root $hourly --weekly-reservoir-checkpoints `
    --weighted-daily-demand-response --output "$work/inputs"
foreach ($step in 'prepare','control','split','compare') {
    python -m euroenergy.closed_loop_benchmark $step --case $case --work $work
    if ($LASTEXITCODE -ne 0) { throw "Failed at $step" }
}
python -m pytest -q tests/test_eraa_hydro.py
```

The full chronology uses the same reviewed split and starts from the original opening time. It does not reuse any earlier dispatch states.

```powershell
python -m euroenergy scenario --inputs "$work/split.json" --start 2026-12-03T23:00Z `
    --end 2050-12-31T23:00Z --lookahead-hours 48 --compact --no-cache `
    --planning-registry data/planning-market-2026.json --output "$work/continuous"
python -m euroenergy scenario-audit --inputs "$work/split.json" --scenario-dir "$work/continuous" `
    --planning-registry data/planning-market-2026.json --output "$work/continuous-audit.json"
```
