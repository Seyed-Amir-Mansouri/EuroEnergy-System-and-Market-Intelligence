# Pre-auction day-ahead forecast

The `day-ahead-forecast` command clears a declared market from the inputs available at a single information cutoff. For each delivery quarter-hour and each declared area, offer, and corridor, it selects the latest input available at or before that cutoff. The cutoff must precede the auction close. Supply offer prices can change by interval.

The command accepts a normalized local archive. It can apply bilateral corridor limits and an optional flow-based domain in the same solve. The ENTSO-E importer prepares price revisions and day-ahead load. Supply the official auction calendar and the remaining inputs separately.

## Input archive

| File | Required fields |
| --- | --- |
| `market.json` | `available_at_utc`, `areas` (list of area IDs), `offers` (offer ID to area ID), and `corridors` (border ID to the ordered pair of endpoint areas) |
| `demand.csv` | `utc_start,available_at_utc,area,demand_mw` |
| `offers.csv` | `utc_start,available_at_utc,offer,available_mw,offer_eur_per_mwh` |
| `corridors.csv` | `utc_start,available_at_utc,border,lower_mw,upper_mw` |

Use explicit UTC timestamps and a delivery start and exclusive end on quarter-hour boundaries. For each input row, `available_at_utc` is the earliest time that exact value could be used, with source publication and input arrival times taken into account. Preserve native resolution and source provenance when preparing the archive. Keep realized observations and post-auction schedules in the evaluation archive. The CLI enforces the declared timestamps. Historical validity also depends on the source adapter recording the correct vintages and the operator providing the correct auction close.

For versioned inputs add `source_ref,published_at_utc,revision_id,native_minutes` together to a table. The output retains the selected metadata and the entire input archive is hashed. A publication timestamp later than its availability timestamp is invalid.

Use `--flow-based-domain` with a CSV containing `utc_start,available_at_utc,constraint,area,ptdf,ram_mw`. All rows for a delivery period in a full publication must share its availability timestamp. The command keeps the latest complete publication supplied by the adapter per period, including any removed constraints. A revision after the forecast cutoff is ineligible.

Use `jao-import` to normalize a Core Final Computation CSV, ZIP or complete API response in JSON or JSON.gz. Add `--hourly-capacity` when the source provides native hourly limits for quarter-hour delivery. Inspect the reported API response timestamp and obtain independent publication evidence for the exact snapshot before supplying its time with `--captured-at-utc`. A development import without a verified capture time writes a domain without an availability column.

Every declared entity needs an eligible row each quarter-hour, including explicit zero capacity or availability where appropriate. A market with no corridors uses an empty object in `market.json` and a header-only `corridors.csv`. A positive corridor flow means export from the first listed area to the second. Missing inputs and tied latest vintages cause the run to fail before any results are written.

```powershell
python -m euroenergy day-ahead-forecast --inputs data/local/forecast-inputs --as-of 2026-03-22T10:00Z --auction-close 2026-03-22T11:00Z --start 2026-03-22T23:00Z --end 2026-03-23T23:00Z --output outputs/day-ahead-forecast
```

The output contains zonal price and balance results, offer dispatch, corridor flows, and a summary with the cutoff, auction close, and hashes of the input files. CSVs preserve the timestamp of each selected input. The price file carries the cutoff and gate closure for each row and flags intervals with modeled unserved load or artificial balancing in any area. With a flow-based domain, `day_ahead_flow_based.csv` records its vintage, slack and marginal values.

### Generation-unit outage limits

Use the ENTSO-E `ProductionAndGenerationUnits_r3.1` CSV or ZIP with the monthly outage ZIPs. The adapter matches the outage asset and the generation-unit code exactly. It selects the capacity record that was available by the cutoff and valid at the start of delivery. Use `--registry-snapshot-utc` for a documented original capture, or `--verified-registry-update-times` after checking the exact records against their original publications. The archive's validity dates describe when a unit record applies. The documented capture or update records establish when that version was available. [Register columns](https://transparencyplatform.zendesk.com/hc/en-us/articles/48639290595601-ProductionAndGenerationUnits-r3-1)

```powershell
python -m euroenergy unit-availability --archive-root data/raw/entsoe --register data/raw/entsoe/ProductionAndGenerationUnits_r3.1.csv --area DE-LU --as-of 2026-03-22T10:00Z --start 2026-03-22T23:00Z --end 2026-03-23T23:00Z --verified-registry-update-times --output outputs/unit-availability
```

The output reports outages with unmatched asset IDs separately. Capacity loss sums the modeled reduction in MW times a quarter-hour for the matched units. If a notice covers part of a quarter-hour, the solver uses its capacity limit for that quarter. Unit limits are based on the register and the active version of each published outage notice. The adapter covers generation units and uses separate files for the exact notice versions and source hashes.

If a later revision moves the outage to another month, its record can disappear from the delivery month's file. Supply each additional UTC archive with `--outage-revision-month YYYY-MM` on `unit-availability` or `forecast-development --include-outages`. For example, `--outage-revision-month 2026-05` includes the May outage file in the [DE-LU development comparison](outage-revisions.md). Without extra months the commands reproduce their original archive selection. Include all relevant files and verify publication evidence before using a limit in a forecast.

Supply the exported `unit_availability.csv` to `day-ahead-forecast --unit-availability`, or set `unit_availability` to its path in the auction calendar. Match the market offer ID to the unit code for each offer the limits apply to. The optimizer uses the smaller of the offered MW and the selected unit limit. It rejects missing quarter-hours and bidding-zone mismatches for the matched offers. The summary records how many offers and delivery intervals the limit affected. `day_ahead_unit_availability.csv` and `forecast_unit_availability.csv` retain the selected limits, the original MW and the effective MW.

Run `python -m pytest -q tests/test_day_ahead.py` to reproduce the offline price-separation example and the cutoff tests.

Run a nodal check on one saved day-ahead forecast with:

```powershell
python -m euroenergy forecast-grid-check --forecast-dir outputs/day-ahead-forecast --grid-dir data/grid --output outputs/day-ahead-grid
```

By default the check uses the entire delivery window. Set `--start` and `--end` to select a shorter UTC window. The grid manifest retains the auction cutoff and source result hashes. For forecast runs that record output hashes, the check rejects price or dispatch files that differ from the manifest. The model distributes the forecast injections and redispatch headroom across substations, then calculates branch flows before and after applying grid limits. The output reports the market shortfall and artificial balance separately from the nodal quantities.

## Chronological benchmark

Install the optional benchmark dependencies. Supply a calendar CSV with `start_utc,end_utc,as_of_utc,auction_close_utc,inputs` and an optional `flow_based_domain` column. Paths are relative to the calendar file. The archive produces one forecast per area and interval and records source hashes for each auction. Supply an observed price archive with `area,utc_start,available_at_utc,observed_price_eur_per_mwh`. The latter keeps one row per revision. Use observed timestamps from the source archive.

Run `forecast-preflight` before solving a new archive. Provide the calendar and price revisions plus the bidding zone and delivery range. The check uses the auction solver's vintage rules for demand, offers, and capacity. It reports missing or overlapping delivery intervals, cutoff violations, missing observed prices, and prior-day or prior-week prices unavailable at the forecast cutoff. With `--feature-archive`, it also checks each archived feature at the actual cutoff in the supplied calendar. It writes the JSON report and exits with status 1 when data checks fail. Verify declared publication and auction times against the original sources.

For a sealed holdout, run preflight on the auction calendar and price revisions first. When selecting a model automatically, pass `--selection-start` and `--holdout-start` to check that at least 96 training price labels were available at the first selection cutoff and that every selection label was available at the first holdout cutoff. Once input preflight passes and the forecast archive is generated, use `--evaluation-prices` to verify outcome coverage before scoring. If input readiness fails, preflight leaves the evaluation file unopened and reports a null `evaluation_price_intervals` count.

The calendar run retains selected dispatch and offer vintages in `forecast_dispatch.csv`, schedules and eligible capacity inputs in `forecast_exchanges.csv`, and active domain constraints in `forecast_flow_based.csv` when supplied. Each row carries the forecast cutoff and auction close. The manifest lists the current export files and hashes the calendar and each day's original inputs.

```powershell
python -m pip install -e '.[benchmark]'
python -m euroenergy forecast-archive --calendar data/local/auction-calendar.csv --output outputs/pilot/forecast-archive
python -m euroenergy forecast-benchmark --forecasts outputs/pilot/forecast-archive/forecasts.csv --actual-revisions data/local/auction-prices.csv --holdout-start 2026-03-23T00:00Z --holdout-end 2026-03-30T00:00Z --output outputs/pilot/forecast-benchmark
```

### ENTSO-E price and demand exports

Use original tab-delimited UTF-8 files or their original ZIPs. The importer matches the requested bidding-zone EIC to records typed as a bidding zone, including combined types such as `BZN/CTA/CTY`. Use the actual zone label, such as `DK1`, `DE-LU`, or `IT-Calabria`. [ENTSO-E File Library](https://transparencyplatform.zendesk.com/hc/en-us/articles/35960137882129-File-Library-Guide) · [Data coverage and zone identifiers](data-sources.md#bidding-zone-identifiers-and-native-intervals)

Price exports must contain day-ahead values in EUR/MWh. Where the source contains multiple sequences, use `--price-sequence` with the identified positive sequence number or `unnumbered` for blank sequence fields. Confirm which auction the selected series describes. The default price mode requires native 15-minute prices. For retrospective archives, `--allow-coarser-prices` expands each 30- or 60-minute price to its constituent quarters and preserves `native_minutes`. The quarter-hour evaluation rejects those expanded prices when native resolution is declared. Load can be 15, 30 or 60 minutes. Each quarter of a coarser load interval inherits its average MW and source resolution. [Energy Prices schema](https://transparencyplatform.zendesk.com/hc/en-us/articles/47308268140689-EnergyPrices-12-1-D-r3-1) · [Day-Ahead Total Load Forecast schema](https://transparencyplatform.zendesk.com/hc/en-us/articles/36492900251281-DayAheadTotalLoadForecast-6-1-B-r3)

Use `--verified-update-times` only after confirming when the exact revision became available. Monthly files may omit earlier revisions. Use `--snapshot-utc` when the evidence establishes availability only at the documented capture time. For each delivery interval, snapshot mode keeps the latest source update present in the capture, sets availability to the capture time, and leaves original publication time empty. The importer retains the source update separately and rejects conflicting values at a tied latest update. [ENTSO-E value details and publication history](https://transparencyplatform.zendesk.com/hc/en-us/articles/33729752039441-Value-details-and-value-history)

With the required publication evidence in hand, place the corresponding monthly files in separate `data/local/entsoe-prices` and `data/local/entsoe-load` folders and run the import. Keep the printed JSON manifest with the source files and their SHA-256 hashes.

```powershell
$prices = @(Get-ChildItem 'data/local/entsoe-prices' -File -Filter '*.csv' | ForEach-Object FullName)
$load = @(Get-ChildItem 'data/local/entsoe-load' -File -Filter '*.csv' | ForEach-Object FullName)
python -m euroenergy entsoe-import --kind prices --area DE-LU --verified-update-times --output data/local/de-lu-observed-prices.csv --input $prices
python -m euroenergy entsoe-import --kind load --area DE-LU --verified-update-times --output data/local/de-lu-load.csv --input $load
```

Use `de-lu-observed-prices.csv` for preflight and benchmarking. The load export provides the DE-LU rows for the auction input folder's `demand.csv`. Include demand rows for every other modeled zone in that folder's market definition. The separate [wind and solar export](https://transparencyplatform.zendesk.com/hc/en-us/articles/36495298181649-GenerationForecastsForWindAndSolar-14-1-D-r3) groups multiple forecast horizons alongside one update field. Use publication evidence for the specific forecast value before adding it to a pre-auction archive.

### Dated ENTSO-E A44 price captures

Use the original A44 XML files with a manifest that records each file's documented public availability time and SHA-256. Paths in the manifest are relative to its directory. The delivery bounds are UTC, and the end is exclusive.

```csv
file,delivery_start_utc,delivery_end_utc,available_at_utc,sha256,source_ref
```

Set `--start` and `--end` to the permitted delivery window. The importer validates the manifest's windows before opening any XML file. It checks the checksum, bidding zone, auction sequence, document creation time and full native quarter-hour coverage before writing the revision CSV. Variable-block values carry forward from each declared starting interval. A capture time establishes when the captured value was available. It leaves the original market publication time unknown. [ENTSO-E time-series curve specification](https://www.entsoe.eu/Documents/EDI/Library/Introduction_of_different_time_series_v1.4.1.pdf#page=12)

```powershell
python -m euroenergy entsoe-price-snapshots --manifest data/local/price-captures.csv --area DE-LU --price-sequence 1 --start 2025-12-24T23:00Z --end 2026-04-12T22:00Z --output outputs/pilot/de-lu-development-price-revisions.csv
```

Pass the normalized revision CSV to `forecast-development --price-revisions` for pre-holdout comparisons. With `--include-merit-order`, use `--merit-calibration-end` to set the UTC split between offer-curve fitting and the separate residual fitting period. The input-only preflight reports any coverage gaps before the release benchmark.

### Prospective DE-LU price observations

This archive begins with delivery on 15 December 2026 in Berlin. Each invocation observes one delivery day once. Use an authorized ENTSO-E API key in `ENTSOE_API_KEY`. No scheduler is installed. Keep the underlying responses and price tables local. The [ENTSO-E price product](https://transparencyplatform.zendesk.com/hc/en-us/articles/16647234190100-Energy-Prices-12-1-D) supports updates. [Nord Pool](https://www.nordpoolgroup.com/en/services/power-market-data-services/faq/faq-premium-container/technical3/) distinguishes preliminary and confirmed results.

```powershell
$archive = 'data/raw/prospective/de-lu/paired'
python -m euroenergy de-lu-capture --archive $archive --delivery-date 2026-12-15
python -m euroenergy de-lu-capture-audit --archive $archive --from-date 2026-12-15 --through-date 2026-12-15 --output outputs/data-foundation/forecast/de-lu/verification
```

Choose the Berlin delivery date to monitor, up to tomorrow. Repeat the first command for additional observations within your access terms. It writes each pair of responses into a separate directory and records any failures. The offline audit accepts inclusive dates and a fresh output directory. It verifies source parameters, timestamps and file hashes, rechecks all quarters, and reports days without a complete final pair. Failed responses and preliminary results cannot supply a paired price curve. A conflicting value for a previously seen Nord Pool version stops the audit.

The comparison requires native 15-minute ENTSO-E A44 sequence 1 for DE-LU and Nord Pool GER in EUR/MWh. Each day has 92, 96 or 100 quarters. The later response receipt determines the earliest demonstrated availability of the pair. A changed curve creates a new observation, including a return to previous values. The exported `revision_id` identifies the local receipt. The operator version, operator update time and ENTSO-E document creation time are recorded separately.

The [15 December capture audit](benchmarks/de-lu-prospective-2026-12-15.json) verified two final pairs on 14 December at 17:56 and 17:57 UTC, each with 96 exact matches. Both recorded version 2. They yielded one observed curve. A separate schema check matched sequence 1 on 96 quarters and sequence 2 on zero. The [historical sequence comparison](pilot-validation.md#de-lu-weather-and-price-sequence-experiments) predates the new archive.

To reproduce the archive as it stood at a particular instant, use an explicit UTC cutoff. The version 2 report includes a pair only after both requests finish. It checks response status, failure times and source hashes. A timeout, an HTTP failure or an ENTSO-E acknowledgement cannot supply prices. Auditing without a cutoff retains the version 1 format and all attempts.

```powershell
python -m euroenergy de-lu-capture-audit --archive $archive --from-date 2026-12-15 --through-date 2026-12-16 --as-of-utc 2026-12-15T07:35:00Z --output outputs/data-foundation/forecast/de-lu/as-of-0735-check
```

The [07:35 UTC audit on 15 December](benchmarks/de-lu-prospective-as-of-2026-12-15T0735Z.json) reproduced the 96 matches for 15 December. For delivery on 16 December, ENTSO-E A44 returned HTTP 200 with acknowledgement 999 and no matching data at 07:34 UTC. Nord Pool DayAheadPrices for GER returned HTTP 204. No final pair was available in the archive for that day. This command therefore writes the report and exits with status 1. Later observations cannot fill a gap at the earlier cutoff. Two offline audits reproduced identical reports and exported curves.

The [11:39 UTC audit](benchmarks/de-lu-prospective-as-of-2026-12-15T1139Z.json) includes a later attempt for 16 December delivery. On 15 December, ENTSO-E returned an A44 document created at 11:38:00 UTC. The response completed at 11:38:01.062271 UTC and contained a complete 96-quarter **sequence 2** curve. Sequence 1 was absent. Nord Pool returned HTTP 204 at 11:38:01.872756 UTC. The audit identifies the excluded sequence without exporting its prices. At a cutoff of 11:38:00 UTC neither response was available. Both observations are visible at 11:39:00 UTC, with no eligible pair for 16 December. This provides no evidence of when the auction actually closed or when prices were first published.

Two offline audits at each cutoff reproduced the same results. The exported 15 December curve remains byte-identical to the earlier audit. Rerun the command above with `--as-of-utc 2026-12-15T11:38:00Z` and `--as-of-utc 2026-12-15T11:39:00Z` in separate fresh output directories. Both return status 1 for the missing final pair.

The [12:12:30 UTC audit](benchmarks/de-lu-prospective-as-of-2026-12-15T121230Z.json) matched all 192 quarters for 15–16 December. For 16 December, Nord Pool moved from preliminary version 1 (updated at 11:55:35 UTC) to final version 2 (12:02:41 UTC). Their 96 prices were identical. ENTSO-E still returned only sequence 2 at 12:06 UTC. HTTP 599 responses at 12:04 and 12:08 and a read timeout at 12:10 prevented those comparisons. The first local pair with sequence 1 completed at 12:12:19.978028 UTC. The maximum absolute difference between sources was €0/MWh.

When a dated audit sees multiple Nord Pool versions, `nord_pool_version_comparisons` counts changed quarters and reports any skipped version numbers. This includes preliminary versions for diagnosis. Only matched final pairs qualify for the exported capture file. Two offline runs with `--as-of-utc 2026-12-15T12:12:30Z` reproduced the report and export byte for byte. The timestamps establish what the collector had at each cutoff. Actual auction closure, first publication and complete revision history remain unverified.

Sampling can miss intermediate changes. The observations cannot certify a first publication, all revisions or the actual order-book closure. The April–May holdout and its acceptance rules are unchanged. The archive has no access to the dates in that holdout.

### Evidence for the protected Germany–Luxembourg benchmark

The [release procedure](pilot-validation.md#germany-luxembourg-acceptance-period) has separate checks for inputs and evaluation. For the April–May holdout, `forecast-preflight` needs the reviewed local index supplied via `--operator-evidence`. Keep source documents and normalized series under `data/local`. Never enter an indicative gate time or a polling timestamp as an actual event.

Use a JSON object with the following fields. Dates refer to delivery in Europe/Berlin.

| Field | Required contents |
| --- | --- |
| `schema_version`, `area`, `market` | `1`, `DE-LU`, `SDAC` |
| `purpose`, `last_delivery` | `operator_reviewed` after source review, `2026-05-10` inclusive |
| `closures.first_delivery`, `closures.calendar_sha256` | `2026-01-01` and SHA-256 of the normalized auction calendar |
| `closures.basis` | `actual_closure_log` or `certified_noon_exceptions` |
| `prices.first_delivery`, `prices.revisions_sha256` | `2025-12-25` and SHA-256 of the normalized price revision CSV |
| `prices.basis` | `original_and_all_revisions` |
| `closures.documents`, `prices.documents` | Nonempty arrays of original records. Each entry specifies `issuer`, `reference`, `file` relative to the index folder, and `sha256`. |

For certified exceptions include `closures.noon_confirmed_on_all_other_days` set to true and `closures.exceptions` as an object keyed by ISO delivery date with the actual closure timestamp in UTC for each exception. An operator must explicitly certify the remaining sessions. The checker converts local noon on the previous calendar date to UTC separately for every delivery day. A regular session uses an 11:00 Berlin cutoff. All sessions require at least one hour of lead time. A daily event log takes precedence over scheduled hours.

Reviewers must establish issuer authenticity, the meaning and coverage of the original event fields, and agreement between source documents and normalized records. Record an identifiable document or export reference. The program checks file integrity and temporal consistency. It cannot infer those facts from a checksum or prove a provider never omitted a revision.

The price table requires `area,utc_start,observed_price_eur_per_mwh,available_at_utc,published_at_utc,revision_id,source_ref,native_minutes`. Keep the initial version and every revision. A value cannot be available before publication. Publication cannot precede the verified gate for the 130 auction days. The prefix adds 672 quarters, giving 13,148 in all. Where supplied, `availability_basis` must identify `operator_publication` or `verified_update_times` with supporting evidence. ENTSO-E sequence identifiers must be 1. Neither a generic update field nor [paired prospective observations](#prospective-de-lu-price-observations) establish this history.

Only after input preflight succeeds, generate the archive and supply its `forecasts.csv` in the evaluation preflight. The adjacent `forecast_archive.json` must match the generated table, calendar, auction times and checked daily input hashes. The benchmark requires that evaluation preflight via `--release-preflight` and checks the four scoring files against the report. Changed files require a new check. The seven candidates, holidays, training and selection windows and persistence thresholds remain fixed.

To exercise the full command sequence without market outcomes, install the `benchmark` extra and run the following in a fresh directory.

```powershell
python -m scripts.rehearse_de_lu --output outputs/data-foundation/forecast/de-lu/generated-example
```

The rehearsal creates its own 130 daily inputs and artificial evidence. It sets `release_purpose` to `synthetic_rehearsal`, reports the numerical check separately, and always leaves `accepted` false.

### Model comparison

The optional `--evaluation-prices` file supplies `area,utc_start,observed_price_eur_per_mwh` for holdout scoring. Use `smard-prices` to normalize an English DE-LU quarter-hour SMARD export. The scoring file has no input availability timestamps. Lagged prices, training labels and candidate selection continue to use `--actual-revisions` and the relevant cutoff times. Preflight can check evaluation coverage independently of revision coverage.

Previous-day and previous-week prices use UTC lag slots and the latest revision available at the corresponding prediction cutoff. Training labels are frozen at the earliest holdout forecast cutoff. The evaluation uses the final price revision supplied in the archive. The comparison fits ridge and gradient boosting models on lagged prices, calendar features and the pre-auction demand input. A second ridge corrects the structural forecast. Hyperparameters are fixed in the implementation.

Use `--selection-start` with `--required-area` to choose a model on the earlier delivery window ending at the holdout start. This selection requires every quarter-hour in that window. Initial fitting uses labels available by the first validation forecast cutoff, and validation scoring uses revisions available by the first holdout forecast cutoff. The benchmark selects the model with the lowest validation MAE, then refits on the full eligible development period. The output records the choice, selection scores, coverage, and cutoffs under `pre_holdout_model_selection`. For a model declared in advance, use `--candidate` instead. The best holdout score is reported for comparison.

With automatic selection, the benchmark checks that every holdout quarter in the required area has a forecast, both eligible persistence prices and any requested archived features before it opens the evaluation file.

With `--feature-archive`, pass `--persistence-weather-features` followed by the archived weather feature names to include `weather_adjusted_persistence`. This model starts from the 24-hour persistence price and learns a correction from changes in expected load, weather and weekday status. It uses the same bidding zone's forecast for the delivery quarter 24 hours earlier when that forecast was already available at the current cutoff. Each correction fit needs 96 earlier quarters with eligible labels and inputs. The model uses a separately fitted correction without load when the prior load is unavailable and falls back to the previous-day price when the correction inputs or fit are unavailable. The report counts training and corrected intervals for each fit. Automatic selection compares it on the same validation quarters as the existing candidates, and the original acceptance criteria apply.

Add `--boosted-weather-residual` to also include `boosted_weather_residual` in the same model selection. It fits the median correction to the 24-hour price using the local delivery clock, available load and weather forecasts, and changes since the prior day's forecast. It keeps missing previous-day forecast inputs explicit and uses the previous-day price if the current archived weather is unavailable or fewer than 96 eligible training quarters are available. The fitting and evaluation cutoffs are the same as for the other candidates.

Add `--weather-price-blend` to include `weather_price_blend` in the same model selection. It averages weather-adjusted persistence with a direct boosted price forecast fitted on the delivery clock, demand, weather, the 24-hour price and the changes since the previous day's forecast. The direct fit uses the same archived weather feature names and timestamp rules as the persistence correction. When the direct fit lacks at least 96 eligible training quarters or current archived weather, the blend uses the weather-adjusted persistence result.

Use `--training-start` to set the earliest eligible training delivery interval, `--required-area` to reject a holdout that omits its declared bidding zone, and `--min-lead-minutes` to enforce the forecast lead time relative to the archived auction close.

Set `--market-timezone Europe/Berlin` for Germany-Luxembourg. The benchmark uses local hour and weekday features and scores the spread only on complete local delivery days, including 92- and 100-quarter-hour clock-change days. Quarter-hour timestamps and persistence lags stay in UTC. The benchmark rejects a price revision timestamp earlier than the known gate closure for the same delivery interval and area.

Use `--borders` with an `origin,destination` CSV to compare spreads at identical cutoffs. Optional `--commercial` inputs use `area,utc_start,available_at_utc,forecast_price_eur_per_mwh`. The scorecard compares vendors only on rows shared with all internal forecasts. Results include MAE, RMSE, negative price events, absolute price spikes, and the error in daily high-low spreads.

Use `--feature-archive` to include additional numeric inputs such as forecast wind generation, solar generation, temperature, or thermal availability in the statistical, machine-learning, and hybrid models. Supply one row per area, delivery interval, feature, and available vintage using these columns.

```csv
area,utc_start,available_at_utc,published_at_utc,feature,value,source_ref,revision_id,native_minutes
```

Give each feature a distinct name that states its units where applicable, such as `wind_forecast_mw`. The benchmark selects the latest eligible revision independently for each feature. If any declared feature is unavailable at the cutoff, the row is excluded from the common comparison and the matching coverage falls. The report hashes the feature archive and the comparison CSV records the selected numeric values. For weather data, document the original run initialization, field availability, and any resampling when preparing the inputs.
