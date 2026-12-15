# Historical bidding zones and planning nodes

The [versioned registry](../data/planning-market-2026.json) links 18 historical bidding zones to separate planning nodes in six dated networks. The [benchmark](benchmarks/planning-bridge-2026-2050.json) records the historical export checks, a matched opening solve, an Italian network transition and an audit of 844,224 committed quarters. These checks support comparisons across studies. They cannot establish future market boundaries, grid connections or price accuracy.

## How to read the correspondence

| Historical market | Planning nodes in the same order |
| --- | --- |
| NO1, NO2, NO3, NO4, NO5 | NOS1, NOS2, NOM1, NON1, NOS3 |
| SE1, SE2, SE3, SE4 | SE01, SE02, SE03, SE04 |
| DK1, DK2 | DKW1, DKE1 |
| IT-North, IT-Centre-North, IT-Centre-South, IT-South | ITN1, ITCN, ITCS, ITS1 |
| IT-Calabria, IT-Sicily, IT-Sardinia | ITCA, ITSI, ITSA |

**NOS3 corresponds to NO5.** Numeric suffixes alone give the wrong match for several zones. The references come from enumerating one-to-one assignments consistent with domestic borders and external terminals in each planning network. The compiler rejects ambiguity or a change in the match between network phases. It uses no price, dispatch or flow observations. This is an inference conditional on the network and the assumptions below.

* The four historical registries provide the control areas, capacity calculation regions, coupling, market time units and zone identifiers. Their common evidence window covers 16–29 March 2026 UTC, including the calibration week. The EICs in long-term exports identify those historical references only. The registry does not extend their validity to 2050.
* The graph uses the 12 external aliases enumerated in `external_graph_assumptions`, including DE-LU to DE00. It excludes DKKF, ITCO and ITVI from the candidate bidding zones. The Centre-North to Sardinia route runs through ITCO for graph matching. The two individual corridors remain in the dispatch. The model also retains FR15 as a link endpoint. Fourteen source links per TYNDP phase fall outside this scenario's endpoint set and are listed in the registry.
* The compiler checks local archive hashes and receipts for [ERAA 2024 NTCs](https://eepublicdownloads.blob.core.windows.net/public-cdn-container/clean-documents/sdc-documents/ERAA/ERAA_2024/NTCs.zip), [ERAA 2025 NTCs](https://eepublicdownloads.blob.core.windows.net/public-cdn-container/clean-documents/sdc-documents/ERAA/ERAA_2025_NTCs.zip), [TYNDP nodes](https://2026-data.entsos-tyndp-scenarios.eu/input/model-input/national-trends/Nodes.zip) and [TYNDP lines](https://2026-data.entsos-tyndp-scenarios.eu/input/model-input/national-trends/Line-data.zip). Reuse terms require separate review. Original publication and revision histories remain unverified. These planning inputs are ineligible as evidence of what was available before a historical auction.

## Dated planning links for independent replays

The [independent registry](../data/planning-replay-windows-2026.json) adds 36 dated country records across nine calibration and replay windows. The [July and November assignment audit](benchmarks/independent-replay-assignments-2026.json) uses the registries built for those weeks. The earlier March-only geography check remains a record of what was available before preparing those inputs.

For each window, the compiler reopens 38 A44 price documents and 16 A31 directional capacity documents. It checks the 15-minute clock, the 18 split-market EICs, the control areas and the two Italian transit legs. It rebuilds the country correction and 1,161 bus assignments from the historical grid, crosswalks, electrical terminals and connectivity. It then infers the 18 planning correspondences from the active links in each of the six planning phases. All 54 comparisons give the same zone identities and 43 routes. No observed price or measured flow determines the match.

The dated country records have separate validity and source fingerprints. The bus assignments agree across all nine periods because the studies share a fixed grid and assignment assumptions. This is a consistency check. It cannot identify changes to the historical physical network or certify a generator connection. The replay summary preserves the active historical dates and separates them from the inferred planning phases.

The [replay audit](benchmarks/planning-independent-replays-2026.json) covers five independent weeks with complete 47-area controls. It checks 3,360 UTC quarters, including every original CSV field in 157,920 clearing, 309,120 exchange and 1,402,464 dispatch rows. The new columns label 60,480 area rows, 225,120 exchange endpoints and 527,520 offer rows. Other endpoints retain blank labels. Forty-five other files matched byte for byte, including native prices, grid results and price and spread scorecards. The only change to each summary is its planning assignment.

The first two runs produced identical numbers but wrote the inferred network terminals in different orders, which changed the summary and its recorded checksum. Sorting the bus identifiers before export fixed this. Two further runs with Python hash seeds 123 and 9017 matched all 16 non-timing files per week byte for byte. The ten solves took 59.7 to 66.2 seconds each on the local machine. The repeat check excludes only `replay_seconds.txt`.

| Delivery in 2026 UTC | Dated registry | Joint replay comparison |
| --- | --- | --- |
| 18–24 May, 6–12 July, 20–26 July, 24–30 August and 9–15 November | Verified | All five matched the original market, grid and price outputs. |
| 19–25 January | Verified | Two Italian calibration days are missing from [Terna](external-independent.md#winter-coverage). |
| 8–14 June and 14–20 September | Verified | The [routing study](routing-independent.md) lacks complete inputs. The June diagnostic has 45 areas and cannot pass the full-market check. |
| 19–25 October | Verified | [Nordic input gaps](nordic-independent.md) prevent the full comparison. |
| 23–29 November | Unavailable | [Missing A44 prices and A31 capacities](italian-independent.md) prevent a complete dated registry. |

### Reproduce the independent links

Use the original [independent](independent-replay.md), [Nordic](nordic-independent.md), [routing](routing-independent.md), [Italian](italian-independent.md) and [external trade](external-independent.md) source captures, assignment folders and control comparisons. Use fresh output paths. The original source documents stay local. The compiler checks the new index against the original planning graph. Runtime binding accepts the reviewed index only. Supply `--planning-registry` when solving a new joint case.

```powershell
$work = 'outputs/data-foundation/dated-planning-repeat'
python -m scripts.prepare_independent_geography --output data/local/independent-2026 --verify-assignments "$work/assignments.json"
python -m euroenergy.planning_windows --output "$work/replay-windows.json"
if ((Get-FileHash "$work/replay-windows.json").Hash -ne 'd3b7d12e46a27941730da10cacf22454d8b142476a304209e4810f53f6d2e8d5') { throw 'Different dated registry' }
$previousSeed = $env:PYTHONHASHSEED
try {
    foreach ($seed in '123','9017') {
        $env:PYTHONHASHSEED = $seed
        foreach ($name in 'may','july','summer_trade','august','november') {
            python -m scripts.run_independent_replay --window $name --case joint --planning-registry data/planning-market-2026.json --output "$work/controls-$seed"
            if ($LASTEXITCODE -ne 0) { throw $name }
        }
    }
} finally {
    $env:PYTHONHASHSEED = $previousSeed
}
python -m euroenergy.planning_window_audit --linked "$work/controls-123" --repeat "$work/controls-9017" --output "$work/audit.json"
python -m pytest -q tests/test_planning_identity.py tests/test_planning_windows.py
```

## Reconciliation

The March replay retained all 47 areas on 672 UTC quarters. It matched 43 historical routes touching the priority zones. All original fields matched on 31,584 clearing rows, 286,944 generation rows and 61,824 border rows. The benchmark checks both labels and EICs, including missing references. The price comparison, native prices, grid borders, grid branches and redispatch CSVs retained their exact file hashes.

The continuous archive runs from 3 December 2026 at 23:00 UTC to 31 December 2050 at 23:00 UTC, end exclusive. The audit checks demand, 1,224 generation offers, 141 stores and 192 ordered corridor labels across 120 planning nodes. In each quarter it verifies the applicable limits and reconstructs each node's balance from generation, charging, discharging, signed demand, exchanges, artificial balancing and unserved demand. The largest absolute balance residual was below 0.000000003 MW. The [separate physical audit](independent-replay.md) checks storage carryover.

| Phase from 1 January UTC | Limit basis | Quarters in archive | Corridors with nonzero limits | Nodes with an incident active link | Unserved TWh |
| --- | --- | ---: | ---: | ---: | ---: |
| 2026 | ERAA hourly | 37,732 | 109 | 57 | 8.013 |
| 2028 | ERAA hourly | 70,176 | 115 | 59 | 2.935 |
| 2030 | TYNDP static | 175,296 | 125 | 64 | 7.886 |
| 2035 | TYNDP static | 175,296 | 149 | 82 | 13.036 |
| 2040 | TYNDP static | 350,688 | 162 | 94 | 33.762 |
| 2050 | TYNDP static | 35,036 | 176 | 106 | 3.933 |

At the 2030 boundary, the ordered labels for Calabria–South and Calabria–Sicily reverse. In the export of four quarters on each side, only one label per pair carries nonzero limits per interval. Both directions of transfer are possible within those limits. The lower and upper bounds in MW change from −1,300 and +2,550 on ITCA–ITS1 to −2,650 and +1,400 on ITS1–ITCA. The Sicily pair retains ±2,000 MW. Counting both labels as independent links would overstate capability.

The 18 referenced nodes accounted for 21,237.16 of 126,059.63 TWh of signed demand and 61.00 of 69.56 TWh of unserved energy. SE01 alone contributed 44.35 TWh, NOS3 9.53 TWh and the unreferenced PT00 5.60 TWh. Artificial supply and absorption were both zero. The audit retains ten unused offshore labels. In the 2035 phase NL0K_OFF had no active link, 18.16 TWh of demand and 2,783.85 MWh unserved. In the 2028 phase UA00 had no load or active link but 144,910.58 MWh each of charging and discharging across its stores. This warrants checking interpolation and commissioning assumptions. Aggregate energy alone cannot establish simultaneous operation of a single asset.

A 48-hour solve using only its own reserve horizon changed the opening NOS3:HRI stock by 4,964.82 MWh. The effective minimum changed by 9,929.65 MWh. Retaining the full archive's storage envelope reproduced all 18 arrays of the opening window exactly, including the 96 committed and 96 lookahead quarters. The comparison re-solved this opening window and independently audited the full existing archive. A new full-horizon solve is required after material input changes.

## Reproduction from archived inputs

Run in PowerShell from the repository root with the archived source receipts, the [joint replay inputs](italian-replay.md) and the [continuous archive](independent-replay.md). Use a new work directory. Raw data and dispatch archives stay local. The first command rebuilds a candidate registry and checks its canonical digest against the reviewed version. The historical replay and both opening solves fail on a changed network assignment.

```powershell
$work = 'outputs/data-foundation/market-geography/planning-reproduction'
$base = 'outputs/data-foundation/commodities/other-non-res'
$inputFile = "$base/continuous-inputs/scenario.json"
$archive = "$base/continuous-2026-2050-resumed"
$registry = 'data/planning-market-2026.json'
New-Item -ItemType Directory -Path $work
python -m euroenergy.planning_registry --output "$work/registry.json"
python -c "from euroenergy.planning_identity import read_identity; read_identity('$work/registry.json')"
$env:PYTHONPATH = Join-Path (Get-Location) 'outputs/pilot/local-test-dependencies'
python -m euroenergy replay `
    --bus-country-assignments data/raw/pilot-market-geography/norway-march-2026/fingrid-utsjoki/replay-country-assignments.csv `
    --zone-registry data/norway-market-march-2026.json `
    --zonal-archive data/raw/entsoe/norway-20260316-20260330 `
    --zone-crosswalk outputs/data-foundation/commodities/other-non-res/norway-march-electrical `
    --settlement-market data/sweden-market-march-2026.json data/raw/esett/sweden-20260316-20260330 outputs/data-foundation/market-geography/se-march-2026/crosswalk `
    --settlement-market data/denmark-market-march-2026.json data/raw/esett/denmark-20260316-20260330 outputs/data-foundation/market-geography/dk-march-2026/crosswalk `
    --danish-folder data/raw/energinet/march-2026-physical-exchange `
    --swedish-transfer `
    --swedish-hydro `
    --italian-market data/italy-market-march-2026.json outputs/data-foundation/market-geography/it-march-2026/crosswalk `
    --validate-prices `
    --planning-registry data/planning-market-2026.json `
    --output $work/replay-01

python -m euroenergy.planning_audit --inputs $inputFile --scenario-dir $archive --output "$work/audit-01.json"
python -m euroenergy scenario --inputs $inputFile --start 2026-12-03T23:00Z --end 2026-12-05T23:00Z `
    --planning-registry $registry --compact --output "$work/solve-01"
python -c "from pathlib import Path; from euroenergy.planning_benchmark import opening_input; opening_input(Path('$inputFile'), Path('$archive'), Path('$work/matched-envelope.json'))"
python -m euroenergy scenario --inputs "$work/matched-envelope.json" --start 2026-12-03T23:00Z --end 2026-12-05T23:00Z `
    --planning-registry $registry --compact --output "$work/solve-02"
python -m euroenergy scenario-export --inputs $inputFile --scenario-dir $archive `
    --start 2029-12-31T23:00Z --end 2030-01-01T01:00Z --planning-registry $registry --output "$work/switch-01"
python -m euroenergy.planning_benchmark --inputs $inputFile --scenario-dir $archive `
    --original-replay outputs/data-foundation/market-geography/audited-march-2026/joint `
    --work $work --output "$work/benchmark.json"
```

The standard `scenario-audit` and `scenario-export` commands recheck the full archived identity automatically for a registry-enabled run. Supply `--planning-registry` explicitly to check an older archive. The planning audit also checks the transfer limits actually stored in every committed window. All dates in these commands use half-open UTC intervals.
