# Swiss border flows in the European quarter-hour replay

The [five-case comparison](benchmarks/march-2026-swiss-grid-sequence.json) keeps the 47-area market schedules and the existing grid allocation as the reference. Changing Swiss generator and demand locations raised average error across the four Swiss borders in every case. The results apply to the development week of 23–29 March 2026 UTC. The study leaves market clearing, the production solver and the forecast holdout unchanged.

## Measurements

All 672 quarters use the [original European network](balkan-grid.md#full-week-comparison) with 6,737 buses and 9,974 branches. Positive Swiss flows point out of Switzerland. The [Swissgrid workbook](swiss-grid-validation.md) supplies four signed physical flows per quarter, for 2,688 observations. The IT frontier is mapped to IT-North and the German frontier to DE-LU. Net export error uses the sum of those four flows in each quarter. The separate A11 check averages four modeled quarters into each of 1,176 metered hours across seven Balkan borders. The two panels have separate denominators. Neither set of border observations enters the objective.

| Grid case | Swiss border MAE (MW) | Swiss net export MAE (MW) | Balkan MAE (MW) | Up + down redispatch (MWh) | Solver seconds, first / repeat |
| --- | ---: | ---: | ---: | ---: | ---: |
| Archived cold reference | 901.68 | 143.32 | 350.29 | 224,886.53 | 3,159.28 / — |
| Chronological reference | 900.00 | 143.26 | 349.20 | 224,886.53 | 81.47 / 82.37 |
| Nuclear, register voltage | 958.10 | 144.76 | 349.32 | 229,197.89 | 83.01 / 86.34 |
| Nuclear, documented voltage where available | 958.31 | 144.77 | 349.30 | 229,178.20 | 103.45 / 103.18 |
| Cantonal demand | 906.73 | 140.69 | 349.06 | 211,427.85 | 100.88 / 99.64 |
| Documented voltage and cantonal demand | 957.51 | 142.32 | 349.16 | 215,308.38 | 99.91 / 102.67 |

The physical dispatch added zero unserved energy and zero artificial balancing in every case. These figures exclude any shortfall already present in the commercial schedule. Prices, spreads, zonal generation and commercial exchanges are identical by construction. The experiment isolates physical allocation under fixed commercial schedules.

| Chronological case | Austria MAE (MW) | Germany MAE (MW) | France MAE (MW) | Italy MAE (MW) |
| --- | ---: | ---: | ---: | ---: |
| Reference | 564.72 | 1,048.11 | 1,250.62 | 736.55 |
| Nuclear, register voltage | 547.92 | 1,227.54 | 1,324.32 | 732.61 |
| Nuclear, documented voltage where available | 548.00 | 1,227.27 | 1,325.55 | 732.44 |
| Cantonal demand | 589.47 | 954.64 | 1,326.59 | 756.21 |
| Both changes | 565.12 | 1,117.14 | 1,402.09 | 745.68 |

Demand placement reduced the German border error by 93.47 MW and increased the French error by 75.98 MW. Opposing errors cancel in the national net export. The two nuclear cases differ by just 0.21 MW on the four-border average, too little to identify the Beznau connection from this experiment. Keep the export voltage evidence separate from the model's accuracy.

## Allocation and evidence

- The [dated configuration register and export evidence](swiss-configuration.md) provide four nuclear candidates. The register case uses 380 kV. The documented case uses 220 kV at Beznau and 380 kV at Gösgen and Leibstadt. Leibstadt has register evidence only. None of the model injection buses is operator confirmed.
- The [47-area replay](bulgarian-capacity.md) supplies the original 1,753.73 MW Swiss nuclear offer, its dispatch and its unused capacity. The separate [restart experiment](swiss-restart.md) is excluded. Distribute dispatch and headroom proportionally to available nameplate capacity. If the offer exceeds that capacity, keep the residual on the reference weights. The candidates receive 282,632.706 of 284,307.205 MWh of generation.
- The March 2026 ENTSO-E generation outage archive has eight Swiss nuclear records under the combined bidding zone and control area code. Applying the version visible at the previous UTC midnight uses version 3 for both affected units. Beznau 1 is unavailable for 672 quarters and Gösgen for the first 48. A missing restriction leaves nameplate capacity available by assumption. This single monthly archive cannot prove a complete revision history.
- Swissgrid's realized canton consumption only redistributes served demand. The 2025 polygons locate 185 of 193 Swiss buses. Sixteen of twenty reporting groups have usable bus weights, covering 1,298,544.286 of 1,393,839.583 MWh. Neuchâtel, the two Appenzell cantons as a group, consumption across cantons and foreign territories retain 95,295.296 MWh on reference weights. These are historical shares. They cannot serve as forward inputs.
- Each quarter preserves the Swiss totals for demand, generation, headroom and both artificial balance vectors. The original bus schedules must hash to the archived inputs before any change.

## Solver and routing checks

HiGHS 1.16.1 reuses a simplex basis across consecutive quarters within one case. Each repetition starts fresh. Across 6,720 solutions, both runs of each case produced identical primal and row dual vectors. The audit reconstructs the LP and checks primal feasibility, reduced costs, complementarity and the duality gap. It separately reconstructs balance, passive branch physics and thermal limits. The largest LP residual was 0.000098 MW and the largest objective gap was 0.000242 against tolerances of 0.0001 MW and 0.001. The documented, cantonal and combined sequences each needed one retry with the solver state cleared.

The first chronological reference took 117.00 seconds including construction, network checks and saving, after input preparation. The repeated run took 117.84 seconds. The ratio of archived to chronological solver time was 38.78 on the first run. Timings cover different solver methods, include certification in the chronological case and were collected with overlapping workloads. Treat the ratio as an observation on this machine. Both methods agree on each quarter's objective within 0.000064, yet one branch differs by 4,500 MW and the Swiss–Italian boundary by up to 916.39 MW. The [British control example](balkan-grid.md#a-british-control-explains-a-4500-mw-solver-difference) describes how an equal-cost routing can change flows.

A second check keeps all reference redispatch and controllable branch flows fixed and solves only the passive response to changed injections. It rejects overloaded branches and infeasible bus actions before scoring. The columns below compare the same quarters within each row.

| Change | Feasible quarters out of 672 | Of these, same minimum cost | Reference MAE (MW) | Held actions MAE (MW) | Reoptimized MAE (MW) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Register voltage | 1 | 0 | 2,332.26 | 2,395.93 | 2,397.12 |
| Documented voltage | 1 | 0 | 2,332.26 | 2,396.24 | 2,397.38 |
| Cantonal demand | 576 | 34 | 865.36 | 867.54 | 871.09 |
| Both changes | 251 | 26 | 842.40 | 890.45 | 891.62 |

In the documented nuclear case, the original decisions can overload a branch by 34.48 MW and exceed an action limit by 9.09 MW. A pure passive shift is therefore infeasible for nearly the whole week. On the 34 cantonal quarters with equal costs, Swiss border MAE changed from 1,208.50 MW to 1,204.50 MW with held actions and to 1,219.99 MW with reoptimization. Routing alone can reverse the apparent direction of improvement. These subsets cannot establish a full-week accuracy gain.

## Reproduction

Use the [Swiss source receipts](swiss-configuration.md#reproduction), the March outage archive and the Swissgrid workbook and boundary files identified in the [report](benchmarks/march-2026-swiss-grid-sequence.json). The example assumes the [two market runs](bulgarian-capacity.md#reproduction) and their [audited cold reference](balkan-grid.md#full-week-comparison) are in the folders shown. Set the three paths to the corresponding directories for a new build. Use a fresh destination. HiGHS versions and presolve choices can change the selected optimum.

```powershell
python -m pip install -e '.[test,sequence,spatial]' 'highspy==1.16.1'
$market = 'outputs/data-foundation/market-geography/bulgaria-march'
$inputs = @{'01' = "$market/run-01"; '02' = "$market/run-02"}
$archive = "$market/grid-week-01/original"
$root = 'outputs/data-foundation/swiss-units-2026/grid-repeat'
foreach ($case in 'reference','documented','canton','high_voltage','combined') {
    foreach ($id in '01','02') {
        python -m euroenergy.march_grid_sequence --case $case --runs $inputs[$id] `
            --archive $archive --output "$root/$case/$id"
        if ($LASTEXITCODE -ne 0) { throw "Grid run failed for $case $id" }
    }
}
foreach ($id in '01','02') {
    python -m euroenergy.march_sequence_audit --root $root --market $inputs[$id] `
        --archive $archive --output "$root/verified-$id.json"
    if ($LASTEXITCODE -ne 0) { throw "Grid audit failed for $id" }
}
if ((Get-FileHash "$root/verified-01.json").Hash -ne (Get-FileHash "$root/verified-02.json").Hash) {
    throw 'Market reconstructions disagree'
}
python -m pytest -q tests/test_grid_sequence.py tests/test_swiss_allocation.py
```

The two audits of the same sequences must produce byte-identical reports. For fresh solves compare point digests, meter scores and residuals. The cold reference digest binds the 672 reference rows including the flow and action hashes, excluding runtime and the file checksum that embeds runtime. Each actual file and the time in its receipt are verified separately. A fresh archive can have a different summary checksum. A change to the physical solution requires a new comparison.
