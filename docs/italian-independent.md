# Independent Italian generation and flow checks

The [design](../data/italian-independent-2026.json) was committed at `7bbdd65` before requesting the new inputs. It uses 18–24 May and 23–29 November 2026 UTC, each with a separate seven-day calibration period. Both studies use the alternatives from the [March development replay](italian-generation.md). Results are conditional historical reconstructions. The DE-LU forecast holdout ends before the first requested interval.

## Source coverage

The [delivery audit](benchmarks/italian-independent-panel-2026.json) verifies 84 of 108 ENTSO-E documents against the required 1,344 UTC quarters per window. May has all 38 A44 prices and 16 A31 directional capacities. Late November has 30 prices and no complete capacity series. Six A44 requests initially returned HTTP 599. The second capture recovered BG, IT-North and LT for 11–24 May and FI, IT-Centre-South and LV for 16–29 November. The first Italian A75 requests for 11–24 May timed out for Centre-North and returned HTTP 599 for Sicily. Both retries succeeded. The original receipts remain alongside the successful captures.

All intervals below use UTC and exclude the ending timestamp. The [day-specific checks](benchmarks/italian-independent-day-check-2026.json) preserve the narrower requests, hashes and response details. The full [generation and load audit](benchmarks/italian-independent-allocation-2026.json) gives the individual gaps and directions.

| Source | Missing or ambiguous evidence | Consequence |
| --- | --- | --- |
| ENTSO-E A31 | All 16 Italian directions lack 18 November 23:00 through 19 November 23:00. | No complete late November commercial limits panel. |
| ENTSO-E A44 | DE-LU, FR, GR, HR, HU, NL, RO and SK lack the required series from 20 November 23:00 through 21 November 23:00. The single-day DE-LU response offered sequence 2 only. The FR acknowledgement gave code 999. | The design requires sequence 1 in DE-LU. No replacement auction or alternative delivery day was used. |
| ENTSO-E A75 | All seven zones lack readings from 19 November 09:45 through 23:00. The seven single-day requests confirmed the same 53 absent quarters. North B03 and Centre-South B01 drop out at 09:30. South B06 is missing for the entire local day. | No dispatchable technology has complete, unambiguous calibration evidence. |
| ENTSO-E A75 directions | During 16–29 November, South B05, Sicily B03 and Sardinia B06 have outgoing readings for non-storage technologies. Neither window reports waste B17. | The three outgoing series are quarantined. Unreported generation remains missing. |

Both A65 panels contain 9,408 valid zonal loads. The difference between Terna TotalLoad shares applied to the A65 national total and native A65 averaged 110.10 MW in May and 97.74 MW in November. This compares two source definitions. It does not establish which better represents nodal load. Storage retains both directions when both are fully published. A single observed direction allows an inactive counterpart only when the pair is unambiguous. Gaps in both directions remain missing.

## Allocation with observed totals

The May test compares 31,584 measured dispatchable cells across 47 zone and technology combinations. It assigns 1,685,989 MWh of observed output, holding the sum for each technology and quarter fixed. Applying 2024 Terna provincial capacity shares to all seven zones gives **95.84 MW MAE** on the reported cells. Preceding-week zonal peak shares give **49.57 MW MAE**. Eight of nine technologies improve. Gas worsens from 286.85 to 290.30 MW.

Annual shares assign 68,755 MWh outside the reporting zones. Peak shares give these locations zero weight by construction. The denominators include only measured cells, so the difference also reflects reporting coverage. Neither method identifies individual plant connections. Late November has no eligible complete series. The two-week transfer criterion remains unverified.

## Reproducing the input checks

Use the repository root and the original local snapshots. Follow the [March source instructions](italian-generation.md) for the Terna annual files and geographic inputs. Keep the ENTSO-E credential in `ENTSOE_API_KEY`. Raw XML, workbooks, settlement reports and time series remain local. The following commands show acquisition into fresh locations. Later releases can have different hashes or gaps. Never overwrite the original captures to match a benchmark.

```powershell
$it = 'outputs/data-foundation/italian-independent-2026'
$plan = 'data/italian-independent-2026.json'
python -m euroenergy.independent_inputs --italian --plan $plan
python -m euroenergy.independent_inputs --italian --plan $plan --danish-only
python -m euroenergy.italian_independent_inputs --acquire-terna
python -m euroenergy.nordic_panel --italian --acquire --attempts 1 --output "$it/panel-01.json"
python -m euroenergy.nordic_panel --italian --acquire --attempts 2 --output "$it/panel-02.json"
python -m euroenergy.italian_independent_actuals --attempt 1
python -m euroenergy.italian_independent_actuals --attempt 2
python -m euroenergy.italian_november_gaps --acquire --output "$it/day-check-01.json"
```

The two panel commands signal incomplete coverage with a nonzero exit. The second request retries transient failures only. The original second captures brought the count from 78 to 84 complete documents. The audit regenerates the May inventory from verified receipts and preserves the incomplete November evidence separately. The replay checks the original May inventory digest. On a machine with an existing inventory, use a fresh audit directory and compare hashes.

```powershell
python -m euroenergy.italian_panel_audit --output "$it/panel-audit-01"
python -m euroenergy.italian_allocation_check --attempts 2 --output "$it/allocation-repeat.json"
python -m euroenergy.italian_november_gaps --output "$it/day-check-repeat.json"
python -m pytest -q tests/test_italian_validation_plan.py tests/test_italian_allocation_check.py
```
