# Independent commercial routing comparison

Commit `6f2fd68` froze the [design](../data/routing-independent-2026.json) before acquisition for this study. The [March experiment](commercial-routing.md) reduced commercial exchange MAE by 12% when the second optimization minimized absolute trade at fixed generation. Replication requires a strict reduction in each new week on the same 27 free corridors. The change to [Bulgarian directional limits](bulgarian-capacity.md) is a separate comparison. These weeks are reserved for evaluation. Neither week may be replaced or used to select parameters.

| Calibration in UTC | Replay in UTC | Italian offers and European prices | Bulgarian limit case |
| --- | --- | --- | --- |
| 1–7 June 2026 | 8–14 June 2026 | Complete | All six series complete |
| 7–13 September 2026 | 14–20 September 2026 | Complete | Unavailable due to missing A31 offers |

## Verified coverage

The [ENTSO-E document inventory](benchmarks/routing-independent-entsoe-2026.json) verifies 108 requests. For each window, 38 A44 zonal prices and 16 A31 directional Italian offers cover all 1,344 quarter-hours of calibration and replay. The Italian price zones remain distinct. The through-transfer at IT-SACODC uses the weaker directional leg. Records identify the returned documents and revisions. Original publication times remain unverified. These data are ineligible for the Germany–Luxembourg forecast.

The [geographic audit](benchmarks/routing-independent-geography-2026.json) rebuilds 18 zones per window. It accounts for 294 Norwegian, 215 Swedish, 60 Danish and 592 Italian buses in each period. Of those 1,161 buses, 1,117 have polygon assignments, 41 use network connectivity, two have electrical terminal evidence and one is an Italian reporting cut. The French transit bus remains outside the Italian count. These totals describe the modeled grid. They cannot establish operator-confirmed injection locations.

The [regional delivery records](benchmarks/routing-independent-borders-2026.json) keep the six market inputs separate from 26 validation documents per week. Both directions of all seven A11 physical boundaries have 168 hourly measurements in each week. Six borders also have day-ahead schedules. Three use native quarter-hour schedules and three use hourly schedules. Greece–Albania enters only the physical comparison. Market inputs use A31 implicit offers and the daily A26/B08 nomination horizon on Bulgaria–Romania.

## Demand and production

The [source audit](benchmarks/routing-independent-inputs-2026.json) checks both 1,344-quarter windows. For 1–14 June, ENTSO-E returned HTTP 599 on NO4 demand (A65) and NO2 generation (A75). Repeating just those requests restored both series. The other 36 documents and their original receipts remain unchanged. Both weeks have all five Norwegian generation records and all 28 directional schedules over the full calibration and replay periods.

The [September demand rechecks](benchmarks/routing-independent-norwegian-load-2026.json) returned HTTP 200 and acknowledgement 999 with no observations for each of the 11 missing area-quarters. Every gap spans 06:00–06:15 UTC. The September joint comparison remains unscored.

| Date in September 2026 | Missing Norwegian A65 observations | Role |
| --- | --- | --- |
| 11 | NO2, NO5 | Calibration |
| 18 | NO1, NO2, NO3, NO4 | Replay |
| 19 | NO1, NO3, NO4, NO5 | Replay |
| 20 | NO2 | Replay |

eSett EXP15 consumption covers all five Norwegian zones, including the missing quarters. Across the 6,709 overlapping September area-quarters, mean absolute differences from A65 range from 24.7 MW in NO1 to 125.1 MW in NO3. Settlement consumption remains a cross-check. The comparison retains its specified A65 source.

The audit verifies 56 eSett documents for Norway, Sweden and Denmark. EXP15 supplies Swedish and Danish consumption shares. EXP16 supplies Swedish production. For June, exact reconciliation to reported totals implies zero for 1,052 missing SE3 offshore wind observations and 376 NO5 storage observations. The latter are only for corroboration. Entirely unreported categories remain flagged. Danish production shares use hourly Energinet ProductionConsumptionSettlement records. After HTTP 429 on 8–14 June, 7–13 September and 14–20 September, the retries succeeded with 336 area-hours each. Terna TotalLoad reconciles seven Italian areas to national demand within 0.01 MW per quarter. Terna GenerationPlants uses 2024 net capacity as an allocation proxy.

## September capacity gaps

The [four focused ENTSO-E rechecks](benchmarks/routing-independent-gaps-2026.json) each returned HTTP 200 with acknowledgement 999 and no series. All intervals below use UTC with the end excluded. Simultaneous gaps count separately in each direction.

| A31 implicit day-ahead offer | From | Until | Hours |
| --- | --- | --- | ---: |
| Bulgaria to Greece | 14 September 00:00 | 14 September 22:00 | 22 |
| Bulgaria to Greece | 16 September 22:00 | 18 September 22:00 | 48 |
| Bulgaria to Greece | 19 September 22:00 | 20 September 22:00 | 24 |
| Greece to Bulgaria | 19 September 22:00 | 20 September 22:00 | 24 |

The primary comparison retains the frozen reference limits. Reconstructing missing offers from realized schedules or meters would leak evaluation outcomes. No such substitution is allowed. No price, dispatch or metered-flow result is implied by these coverage checks.

## Reproduction

Run from the repository root with the original March geographic sources, grid, network overrides and Shapely available. The [source inventory](data-sources.md) and [prior independent studies](independent-replay.md#reproduction) describe the source terms and local prerequisites. For initial acquisition only, set `ENTSOE_API_KEY` and add `--acquire` to the first three commands. The geographic setup uses fresh folders. The verification commands can be repeated offline against the original archives with new report filenames.

```powershell
$geo = 'data/local/routing-independent-2026'
$out = 'outputs/data-foundation/routing-independent-2026'
$plan = 'data/routing-independent-2026.json'
python -m euroenergy.nordic_panel --routing --output "$out/entsoe-check.json"
python -m euroenergy.routing_borders --output "$out/borders-check.json"
python -m euroenergy.routing_gaps --output "$out/gaps-check.json"
python -m scripts.prepare_independent_geography --routing --output $geo
python -m scripts.prepare_independent_geography --routing --output $geo --crosswalks
python -m scripts.prepare_independent_geography --routing --output $geo --verify-assignments "$out/assignments-check.json"
python -m pytest -q tests/test_routing_plan.py tests/test_routing_sources.py
```

All four offline reports reproduced byte for byte. New retrievals have new identities and require review. The collection commands for the separate national and Danish archives read the exact calibration and replay dates from the design.

```powershell
python -m euroenergy.independent_inputs --routing --plan $plan
python -m euroenergy.independent_inputs --routing --plan $plan --danish-only
```

For initial multi-zone acquisition, run the following after preparing the registries. Only repeat transient failures in their own directory. The June retry below is specific to the archived failures. Keep both receipts. Terna's 2024 GenerationPlants workbook is a prerequisite.

```powershell
$raw = 'data/raw/nordic-independent'
foreach ($w in 'june','september') {
  python -m euroenergy zonal-archive --registry "$geo/$w/NO.json" --output "$raw/$w/no"
  python -m euroenergy settlement-archive --registry "$geo/$w/NO.json" --output "$raw/$w/no-esett"
  python -m euroenergy settlement-archive --registry "$geo/$w/SE.json" --output "$raw/$w/se"
  python -m euroenergy settlement-archive --registry "$geo/$w/DK.json" --output "$raw/$w/dk"
}
python -m euroenergy.zonal_retry --registry "$geo/june/NO.json" --source "$raw/june/no" --output "$raw/june/no-retry-1" --acquire
python -m euroenergy.routing_load --acquire --output "$out/load-acquired.json"
python -m euroenergy.routing_inputs --acquire-italy --output "$out/inputs-acquired.json"
```

The following offline checks reproduced both linked reports byte for byte.

```powershell
python -m euroenergy.routing_load --output "$out/load-check.json"
python -m euroenergy.routing_inputs --output "$out/inputs-check.json"
python -m pytest -q tests/test_routing_inputs.py
```
