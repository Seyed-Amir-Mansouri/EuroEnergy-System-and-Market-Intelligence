# Nordic settlement replay

The [47-area Nordic flow-based study](nordic-domain.md) tests published JAO constraints and reservoir offers on the same March week. It distinguishes commercial exchange, projected physical flows and independent metered observations.

## Scope and evidence

This development study covers 23 March 00:00 UTC through 30 March 00:00 UTC, exclusive of the end. Each case uses the same 672 quarters of preceding calibration and the Utsjoki correction. Norway uses the [ENTSO-E archive](zonal-replay.md). The Swedish and Danish cases use retrospective settlement observations. The [reserved July and November weeks](replay.md#independent-historical-checks) remain separate. No data from the Germany–Luxembourg forecast holdout enter these studies.

The joint calculation clears 41 market areas on 85 corridors. This is up from 33 and 69 for the national control. The [coverage report](replay.md#european-coverage-report) counts 30 of the 50 catalogued price zones as directly comparable, 10 approximated and 10 unsupported. The corresponding national counts are 19, 21 and 10. The extra 11 comparable areas are NO1–NO5, SE1–SE4 and DK1–DK2. Ten quarters with artificial market balance remain flagged. All figures below include these quarters unless otherwise stated.

### Geography

- [Svenska kraftnät's development plan](https://www.svk.se/49011f/contentassets/d92ea45b663f4e1f839d025479182f13/svk_natutveckling_nup_2026-2035_eng.pdf#page=29) identifies four Swedish zones. [Energinet's network description](https://www.energinet.dk/media/k0uhxdjk/technical-issues-related-to-new-transmission-lines-in-denmark.pdf#page=17) describes the two Danish systems and Great Belt link. See also the [Nordic JAO identifiers](https://publicationtool.jao.eu/PublicationHandbook/Nordic_PublicationTool_Handbook_v1.1.pdf#page=20). The registry records the regional market context. Individual interconnectors may involve other capacity calculation regions.
- The [Swedish](../data/sweden-boundaries-march-2026.csv) and [Danish](../data/denmark-boundaries-march-2026.csv) manifests use the pinned 16 April 2022 [community polygons](https://github.com/fboerman/entsoe-py/tree/12ce32fa56785c744367a1e506a488596d02f17d/entsoe/geo/geojson). The dates specify the period of this reconstruction. These geographic candidates lack operator confirmation at individual substations.
- The Swedish grid maps 205 buses geographically. Nine DC terminals inherit their local converter's area. The remaining DC terminal inherits a unique domestic neighbour. In Denmark 43 buses use geography and 17 use connectivity, including eight DC terminals. Resolving each converter before traversing a domestic HVDC link keeps its ends distinct. The combined grid has 15, 68, 115 and 17 buses in SE1–SE4 and 43 and 17 in DK1 and DK2.

### Data acquisition and quality

On 14 December 2026 the ENTSO-E Web API failed on all 36 Swedish requests for **16–29 March 2026 UTC**. The requested documents were actual total load (A65/A16) and generation by type (A75/A16) for SE1–SE4, plus day-ahead schedules (A09/A01) in both directions for every [registered Swedish border](../data/sweden-market-march-2026.json). Read timeouts affected A65 for SE1, SE2 and SE3, A75 for SE1 and SE3, and A09 for SE4→SE3, SE2→NO4, NO4→SE2, SE3→FI and SE3→DK1. The other 26 requests returned HTTP 599. The gateway also reported a connection timeout on a separate SE1 retry. Neither a timeout nor HTTP 599 establishes that the data are unpublished.

For **23–29 March 2026 UTC**, the separate SE2–SE3 check produced read timeouts on both A11 physical directions and HTTP 599 on both A09/A01 directions. Local acquisition evidence is in `data/raw/entsoe/sweden-20260316-20260330/source-receipt.json` and `data/raw/entsoe/se2-se3-20260323-20260330/source-receipt.json`. These incomplete archives cannot pass the standard ENTSO-E import checks.

On 15 December, a [new capture and matched rerun](swedish-demand.md) verified all 36 Swedish market documents and retrieved both directions of A09 and A11 for the three internal borders. The physical data still lack 76 observations per border on 28 March. The results below preserve the original settlement-based comparison.

- [eSett Open Data](https://api.opendata.esett.com/) provided EXP15 consumption and EXP16 production for all 1,344 quarter-hours in each of 11 Nordic market balance areas. See [eSett's CC0 statement](https://www.esett.com/app/uploads/2025/05/eSett-Customer-Committee-Spring-2025-presentations.pdf#page=34) and [settlement handbook](https://www.esett.com/handbook/). Each volume is interpreted as MWh for the interval. Multiply by four to obtain mean MW and reverse the negative consumption sign. Check MBA identifiers against the product lists, match UTC and local timestamps including the spring transition, and reconcile components with published totals to 0.00001 MWh. Report categories absent for the entire study separately. Reject partial gaps, duplicate times and failed checksums. Receipt timestamps indicate retrieval only. The API does not provide verified historical publication vintages here.
- The Norwegian eSett archive supplies a separate corroboration source. Norway's market runs continue to use A65/A75. In Sweden eSett consumption was 2,618.75 GWh against 2,724.91 GWh in the national replay. In Denmark the totals were 879.66 and 821.28 GWh. The share cases preserve each national load total in every quarter. The Swedish volume case replaces that total with absolute settlement consumption. Neither assumes settlement and transmission-system measurements are identical.
- The Danish EXP16 extract placed all production in `other`. [Energinet's hourly production settlement](https://www.energidataservice.dk/tso-electricity/ProductionConsumptionSettlement) supplies technology weights for DK1 and DK2 under [CC BY 4.0](https://www.energidataservice.dk/terms-and-conditions). The two original files cover 16–22 and 23–29 March UTC. They contain 336 area-hours each. Wind and solar use hourly production shares within the corresponding hour. Conventional generation uses the prior week's combined central, local and commercial generation shares. The production calculation excludes exchange columns.
- Swedish dispatchable capacity uses the preceding week's eSett energy shares by production category. Hydro includes all reported hydro, thermal generation is aggregated, and national wind combines the reported wind categories. Solar and wind shares vary by quarter. When their national production is zero, the share falls back to the calibration period. All cases retain the control's aggregate available MW for each technology at every quarter. These are reconstructed offers, with no plant-level assignment implied.
- The [Svenska kraftnät physical flow archive](https://data.svk.se/dataset/net_cross_border_physical_flows) supplies MW under CC BY 4.0. All three internal borders lack 76 readings from 28 March 04:00 through 22:45 UTC inclusive. The operator cautions that omissions may indicate either no flow or missing data. No zero filling was applied. Over those 76 quarters the mean absolute difference between the Swedish load sources was 3,356 MW, versus 479 MW in the other 596. This overlap does not establish a common cause. Great Belt uses both sides of Energinet's hourly settlement observations. Their signs are aligned west to east, and the measurements differ by 5.05 MW on average in absolute terms.

## Controlled experiments

The primary cases use the preceding calibration week for offer and capacity assumptions. A single inherited country connection retains its original limits and reference. Several connections to one neighbour share the national limit by nominal MW. Their individual signed observations stay missing. When the Norwegian archive provides an exact zonal A09 direction it takes priority. Internal borders without schedule evidence use the existing 30% engineering fallback capped at 2,500 MW. No validation meter supplies a market limit. The actual Nordic flow-based capacity domain remains unmodelled.

Two Swedish sensitivities address distinct assumptions. The transfer case uses [Svenska kraftnät's 2024 maximum NTCs, table 2](https://www.svk.se/49d467/siteassets/om-oss/rapporter/2024/uppdrag-att-satta-mal-for-okning-av-overforingskapacitet-delrapportering-1.pdf#page=14). The southbound and northbound MW values are 3,300 and 3,300 on SE1–SE2, 7,300 and 7,300 on SE2–SE3, and 6,200 and 2,800 on SE3–SE4. The hydro case uses each zone's preceding-week median price as a proxy for the reservoir offer. Neither input establishes the actual March 2026 operating limit or marginal water value.

All price and spread scores are MAE in €/MWh. Generation compares national totals to EXP16. Exchanges compare the sums of simulated free trades by neighbouring country against the same Energy-Charts series in every case. The latter is a national trade comparison and cannot verify each zonal day-ahead schedule. Generation, exchange and metered flow scores are MAE in MW. Elapsed seconds are individual local replay runs including one European grid snapshot. Concurrent activity varied.

| Swedish comparison | Price | Spread | Generation | Exchange | SE2→SE3 flow, 596 quarters | Seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| National | 66.57 | 18.47 | 4,587 | 1,022 | 5,909 | 29.8 |
| Sweden by settlement share | 66.41 | 17.88 | 4,090 | 1,005 | 4,598 | 31.7 |
| Absolute settlement demand | 66.45 | 17.87 | 4,400 | 959 | 4,630 | 41.1 |
| Transfer proxy | 66.57 | 18.46 | 3,554 | 961 | 3,529 | 30.2 |
| Hydro proxy | 28.18 | 28.09 | 1,471 | 698 | 3,342 | 35.1 |
| Both proxies | 36.09 | 16.36 | 2,456 | 546 | 1,200 | 42.0 |
| Joint Nordic split | 113.25 | 47.77 | 2,193 | 841 | 4,346 | 48.4 |
| Joint with both Swedish proxies | 43.08 | 18.44 | 2,716 | 838 | 2,113 | 49.0 |

The Swedish hydro case has the lowest price error but a worse spread than the control. Retain the Swedish split with both proxies for further testing because all five errors improve and all 672 Swedish regional solves respect the represented limits without unserved or artificial energy. It still has 1,200 MW flow error. Neither joint case passes that physical check. Of the 672 quarters, only 21 and 15 respectively were free of external rating excess, artificial balancing and unserved load. In the joint case with both proxies, NO3–SE2 and NO4–SE2 exceeded the represented ratings in 573 and 648 quarters. This identifies a problem with assigning simulated schedules to the modelled grid. It does not demonstrate actual overloads.

| Danish comparison | Price | Spread | Generation | Exchange | Great Belt west / east, 168 hours | Seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| National | 43.44 | 6.97 | 1,108 | 1,094 | 589.62 / 590.33 | 29.8 |
| Denmark by settlement share | 45.75 | 12.42 | 1,101 | 992 | 290.04 / 291.85 | 38.3 |
| Joint Nordic split | 89.82 | 105.42 | 1,132 | 1,082 | 341.92 / 344.58 | 48.4 |
| Joint with both Swedish proxies | 43.45 | 24.42 | 867 | 872 | 308.30 / 309.06 | 49.0 |

All market runs had 0.95 GWh of artificial balance and 38.47 GWh of unmet demand across Europe, except the plain joint case with 40.14 GWh of unmet demand. In that run SE3 accounted for 1.59 GWh and reached the €4,000/MWh scarcity price. The joint case with both proxies removed this SE3 shortage. Every selected European grid snapshot respected branch limits, with zero unserved or artificial energy. Full-week regional checks below are separate and use scheduled boundary injections.

### Danish boundary diagnostic

The bus `DK15-380` has only one branch, `way/1151967274-380`, to Germany, with a nominal model rating of 3,396.205 MW. No domestic branch or transformer appears in the source files. [Energinet announced 10 March 2026 for energising Endrup–Klixbüll](https://via.ritzau.dk/pressemeddelelse/14824445/efter-11-ar-vestkystforbindelsen-saettes-i-drift?lang=da&publisherId=10304728). The announcement alone does not establish a bus crosswalk, operating impedances, available ratings or actual switching states.

The optional diagnostic omits external paths with no domestic connection, excludes those terminals from regional load and generation allocation and preserves the market schedule on remaining paths for each border. A missing last path fails the comparison. Only the DK15 branch was omitted in these runs.

| Case | Artificial balance, GWh before → after | Unserved load, GWh before → after | Great Belt west / east MAE after, MW | Quarters without any issue after |
| --- | ---: | ---: | ---: | ---: |
| National | 117.59 → 7.19 | 44.18 → 63.86 | 611.83 / 612.68 | 3 |
| Denmark | 83.32 → 7.42 | 10.97 → 0 | 345.08 / 346.67 | 39 |
| Joint | 81.55 → 7.21 | 11.30 → 0 | 332.23 / 334.12 | 42 |
| Joint with both proxies | 83.88 → 7.08 | 11.59 → 0 | 317.81 / 318.92 | 54 |

In the last run, 6.10 GWh of remaining artificial balance came from `way/1271587268` and `way/1271587272`, the two terminals sharing the Norwegian Skagerrak connection. Further work needs verified operating limits, the missing Danish transmission path and more realistic site allocation. Keep all Danish and joint cases experimental. No replay default changes.

## Reproduction

Run in PowerShell with Python 3.11 or later and the spatial extra. Use a fresh study directory. Prepare the [national replay and Norwegian inputs](zonal-replay.md#reproduction), including its national `replay_seconds.txt`, crosswalk and ENTSO-E archive. Download the six pinned GeoJSON files from the exact `source_ref` URLs in the two boundary manifests to their `file` paths relative to `data/`. The crosswalk checks the digests. The Energinet input directory must contain the two settlement exports and their receipts. The commands below show the acquisition settings. Reuse complete local archives offline by skipping their downloads.

```powershell
$runs = 'outputs/data-foundation/market-geography/nordic-development'
$no = 'outputs/data-foundation/market-geography/no-march-2026'
$control = "$no/national"
$geo = 'data/raw/pilot-market-geography/norway-march-2026'
$common = @('--bus-country-assignments', "$geo/fingrid-utsjoki/replay-country-assignments.csv")
$belt = 'data/raw/energinet/march-2026-physical-exchange'
$svk = 'data/raw/svk/physical-20260323-20260330'
function Invoke-EuroEnergy {
    python -m euroenergy @args
    if ($LASTEXITCODE -ne 0) { throw "EuroEnergy failed for $args" }
}
```

```powershell
foreach ($country in 'sweden', 'denmark', 'norway') {
    Invoke-EuroEnergy settlement-archive --registry "data/$country-market-march-2026.json" --output "data/raw/esett/$country-20260316-20260330"
}
Invoke-EuroEnergy svk-meters --start 2026-03-23T00:00Z --end 2026-03-30T00:00Z --output $svk
```

For reproducible Danish inputs use the following Python snippet from the repository root. Files are created exclusively.

```python
import hashlib
import json
from pathlib import Path
import requests

folder = Path("data/raw/energinet/march-2026-physical-exchange")
folder.mkdir(exist_ok=True, parents=True)
for label, day in (("calibration", 16), ("week", 23)):
    dataset = "ProductionConsumptionSettlement"
    name = f"{dataset}-{label}-limit500"
    params = {"start": f"2026-03-{day}T00:00", "end": f"2026-03-{day+7}T00:00", "timezone": "UTC", "limit": 500}
    r = requests.get(f"https://api.energidataservice.dk/dataset/{dataset}", params=params, timeout=30)
    r.raise_for_status()
    receipt = dict(url=r.url, status=r.status_code, date=r.headers.get("Date"), last_modified=r.headers.get("Last-Modified"),
                   sha256=hashlib.sha256(r.content).hexdigest(), records=len(r.json()["records"]))
    with (folder / f"{name}.json").open("xb") as file:
        file.write(r.content)
    with (folder / f"{name}.receipt.json").open("x", encoding="utf-8") as file:
        json.dump(receipt, file, indent=2)
```

Build crosswalks, replay each case and score the same national control. The joint cases deliberately apply Norway first, followed by Sweden and Denmark. Each comparison checks source hashes, calendars, offer capacity by fuel, dispatch bounds and common exchange endpoints.

```powershell
foreach ($country in 'sweden', 'denmark') {
    Invoke-EuroEnergy grid-zone-crosswalk --grid-dir data/grid --boundaries "data/$country-boundaries-march-2026.csv" --at 2026-03-23T12:00Z --as-of 2026-03-22T23:59Z --output "$runs/$country-grid"
}
$seArgs = @('--settlement-market', 'data/sweden-market-march-2026.json', 'data/raw/esett/sweden-20260316-20260330', "$runs/sweden-grid")
$dkArgs = @('--settlement-market', 'data/denmark-market-march-2026.json', 'data/raw/esett/denmark-20260316-20260330', "$runs/denmark-grid", '--danish-folder', $belt)
$noArgs = @('--zone-registry', 'data/norway-market-march-2026.json', '--zonal-archive', 'data/raw/entsoe/norway-20260316-20260330', '--zone-crosswalk', "$no/crosswalk")
$cases = [ordered]@{
    'sweden' = $seArgs
    'sweden-volume' = $seArgs + '--settlement-demand'
    'sweden-ntc' = $seArgs + '--swedish-transfer'
    'sweden-hydro' = $seArgs + '--swedish-hydro'
    'sweden-both' = $seArgs + '--swedish-transfer' + '--swedish-hydro'
    'denmark' = $dkArgs
    'joint' = $noArgs + $seArgs + $dkArgs
    'joint-both' = $noArgs + $seArgs + $dkArgs + '--swedish-transfer' + '--swedish-hydro'
}
foreach ($case in $cases.Keys) {
    $options = $common + $cases[$case]
    $timer = [System.Diagnostics.Stopwatch]::StartNew()
    Invoke-EuroEnergy replay @options --output "$runs/$case"
    $timer.Stop()
    $timer.Elapsed.TotalSeconds.ToString([Globalization.CultureInfo]::InvariantCulture) | Set-Content "$runs/$case/replay_seconds.txt" -Encoding ascii
    Invoke-EuroEnergy scorecard --replay-dir "$runs/$case" --border-spreads
    foreach ($country in 'sweden', 'denmark') {
        if (!$case.StartsWith('joint') -and !$case.StartsWith($country)) { continue }
        Invoke-EuroEnergy zonal-compare --settlement --baseline $control --candidate "$runs/$case" --registry "data/$country-market-march-2026.json" --archive "data/raw/esett/$country-20260316-20260330" --output "$runs/$case-$country-comparison.json"
    }
}
Invoke-EuroEnergy replay-coverage --replay-dir "$runs/joint-both" --price-catalog data/raw/entsoe/prices/2026_03_EnergyPrices_12.1.D_r3.1.zip --output "$runs/joint-both-coverage.json"
```

Run the regional solves. Swedish reports include the omitted quarter starts. The Danish comparison averages the four modelled quarters inside each source hour and writes a separate `hourly_flows.csv`.

```powershell
foreach ($case in (@('national') + @($cases.Keys))) {
    $model = if ($case -eq 'national') { $control } else { "$runs/$case" }
    if ($case -ne 'denmark') {
        Invoke-EuroEnergy zonal-flow @common --replay-dir $model --zone-crosswalk "$runs/sweden-grid" --zone-registry data/sweden-market-march-2026.json --origin SE2 --destination SE3 --observations $svk --output "$runs/$case-cut"
    }
    if (!$case.StartsWith('sweden')) {
        $dkFlow = $common + @('--replay-dir', $model, '--zone-crosswalk', "$runs/denmark-grid", '--zone-registry', 'data/denmark-market-march-2026.json', '--origin', 'DK1', '--destination', 'DK2', '--observations', $belt)
        Invoke-EuroEnergy zonal-flow @dkFlow --output "$runs/$case-belt"
        Invoke-EuroEnergy zonal-flow @dkFlow --exclude-isolated-terminals --output "$runs/$case-interior"
    }
}
```

The original development outputs use `se-march-2026/` for the eight market cases, Swedish cuts, comparisons and joint coverage, `dk-march-2026/` for Great Belt runs and `no-march-2026/national-eur/` for the unit-checked control. These directories sit under `outputs/data-foundation/market-geography/`. The underlying archives and raw market series stay local.
