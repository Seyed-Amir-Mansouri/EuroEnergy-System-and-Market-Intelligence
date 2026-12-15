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
