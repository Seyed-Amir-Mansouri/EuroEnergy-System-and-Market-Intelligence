# EuroEnergy pilot validation

## Active milestone

Benchmark a demand-based Germany-Luxembourg market-clearing proxy and its hybrid on the same March-April development quarters as the statistical models. Fit the offer curve and residual model on separate earlier periods. Keep the 13 April through 10 May holdout sealed until the preflight passes.

The previous work blocks finished the daily forecast refits, the JAO sample import, the 21–22 March Swissgrid comparison, the full-week chronology test, the paired 2050 scenario comparison and the supply-limit checks for Kosovo, Moldova, Switzerland and Ireland. The results and commands are below.

Run the Germany–Luxembourg market-clearing optimizer on the same March–April development quarters as the statistical forecasts. Verify the generation units and capacity limits as of each auction, complete the source coverage audit, and compare the optimizer and hybrid against both persistence models. Keep 13 April through 10 May sealed until the preflight passes.

The outage-to-offer adapter is implemented and tested with known generation units and future-dated revisions. The historical match still needs the ENTSO-E `ProductionAndGenerationUnits_r3.1` extract, with original revision or snapshot evidence for the 1 January–10 May 2026 delivery dates. The exact data product contains both production and generation unit identifiers. The plant-level `InstalledGenerationCapacityPerProductionUnit_14.1.B_r3.1` extract covers a different level of the asset hierarchy. Requests from the workspace for the ENTSO-E register and German regulator plant list failed at name resolution. The auction input and optimizer commands are in the [day-ahead forecast workflow](day-ahead-forecast.md#generation-unit-outage-limits). [ENTSO-E File Library](https://transparencyplatform.zendesk.com/hc/en-us/articles/35960137882129-File-Library-Guide)

An integration check used an original ENTSO-E outage notice in the 23 March 12:00 UTC quarter-hour with an illustrative register, bids and demand. A zero-MW outage limit moved 60 MW of dispatch to the backup and changed the sample price from 30 to 80 EUR/MWh. The smoke-test inputs and outputs are in `outputs/pilot/unit-availability-integration-smoke/`. The latest archive readiness result is in `outputs/pilot/de-lu-milestone-preflight.json`.

The pilot is ready for release when the frozen holdout meets the price criteria below, the calibrated European scenarios run continuously through 2050, and the forecast, scenario and metered grid results can be reproduced from the documented inputs.

The latest preflight still requires verified DE-LU auction revisions and a gate calendar. The holdout remains sealed. The meter and controlled price-driver checks reproduced locally. Both conditioned European dispatch cases ran all 844,224 quarter-hours through 2050. The comparison with published prices and adequacy still leaves calibration open.

The latest TYNDP imports add duration-limited demand response, fixed generation reductions, zonal prosumer input profiles and dated electrolyzer connection limits. The duration-only and thermal-plus-prosumer cases have passed the full 2050 balance and duration audits. Their price and adequacy errors leave calibration open. The electrolyzer allocation has passed two February replays. The new annual and continuous results are separate from the earlier archives.

The pilot links timestamped day-ahead clearing, controlled price-driver tests, chronological dispatch, and nodal checks. The archived replay supports historical reconstruction. The long-term test cases use documented illustrative assumptions. A market-ready forecast requires an independent test on genuine pre-auction input vintages.

## Reproduce the core runs

Run from the repository root with Python 3.11 or later. The European examples use the cached archive in the [replay guide](replay.md).

```powershell
python -m pip install -e '.[test,benchmark,metered]'
python -m pytest -q
python -m euroenergy price-drivers --replay-dir outputs/europe-march-2026 --cases data/price-driver-cases.json --grid-dir data/grid --grid-interval 2026-03-23T12:00Z --output outputs/pilot/price-drivers-carbon
python -m euroenergy scenario --inputs data/illustrative-scenario.json --start 2027-01-01T00:00Z --end 2028-01-01T00:00Z --output outputs/pilot/illustrative-2027
python -m euroenergy scenario --inputs data/illustrative-scenario.json --start 2027-01-01T00:00Z --end 2028-01-01T00:00Z --variant low_wind_dry --output outputs/pilot/illustrative-2027-dry
python -m euroenergy scenario --inputs data/illustrative-scenario.json --start 2026-12-03T23:00Z --end 2050-12-31T23:00Z --output outputs/pilot/illustrative-through-2050
```

The last command covers 4 December 2026 through 31 December 2050 in Europe/Berlin. The exclusive end is 1 January 2051 at local midnight. All exports use explicit UTC timestamps.

## Forecasting and data access

The [day-ahead workflow](day-ahead-forecast.md) explains the normalized input archive, cutoff, source provenance and benchmark. The tests exercise price revisions received after prediction, replacement of whole flow-based constraint vintages, and matched-cutoff commercial and cross-border comparisons. The candidate must be declared before the holdout is scored.

The local March archive provides observed market prices and generation. Its historical reconstruction used realized fundamentals. An earlier Swiss hourly development sample of 72 hours produced the following errors. Its archive has limited evidence of original input publication times and the period has already been inspected.

```powershell
python -m euroenergy swiss-price-forecast --archive data/market/2026-03-16T0000Z_2026-03-30T0000Z --train-start 2026-03-23T00:00Z --holdout-start 2026-03-27T00:00Z --holdout-end 2026-03-30T00:00Z --output outputs/pilot/swiss-development-price-check
```

| Swiss development case | MAE (EUR/MWh) |
| --- | ---: |
| Previous day | 24.42 |
| Previous week | 18.60 |
| Price-only ridge | 18.07 |
| Fundamentals ridge | 19.27 |

The Germany–Luxembourg development check uses native 15-minute day-ahead prices from Bundesnetzagentur (SMARD) for 23–29 March 2026 in Europe/Berlin. It compares each delivery interval with the archived price for the same clock slot on the previous day or week. The clock-change day has 92 delivery intervals. The price archive covers all 668 delivery intervals, and 664 are common to both benchmarks. The earliest four intervals lack a previous-week price because the archive starts at 00:00 UTC on 16 March.

| Germany–Luxembourg persistence benchmark | MAE (EUR/MWh) | Negative-price intervals detected (out of 49) |
| --- | ---: | ---: |
| Previous day, same local time | 50.06 | 10 |
| Previous week, same local time | 43.41 | 22 |
| Previous day, fixed 24-hour lag | 48.88 | 10 |
| Previous week, fixed 168-hour lag | 41.95 | 26 |

The fixed UTC lags match the current chronological benchmark. The local-clock comparison uses the lag lookup from the historical scorecard. The archived price JSON lacks the original publication and revision times. These figures are development references. The forecast target must be tested separately with verified input availability and an untouched holdout. The interval pairs and scores are in `outputs/pilot/de-lu-price-persistence/`.

A price-only development experiment fitted a ridge and gradient boosting regressor on 476 earlier quarter-hours. Inputs were the prices 24 and 48 hours earlier, two daily clock harmonics, and a local weekend flag. On the common 664 March intervals their MAEs were 35.23 and 40.90 EUR/MWh. The ridge detected 1 of 49 negative-price intervals and gradient boosting detected 7. The previous-week benchmark detected 26. The comparison used archived market prices with unverified historical revision timing. See `outputs/pilot/de-lu-price-only-development/` for the scores and interval pairs.

### Germany-Luxembourg acceptance period

The acceptance window is 13 April through 10 May 2026 in Europe/Berlin, inclusive. The UTC bounds are `2026-04-12T22:00Z` and `2026-05-10T22:00Z` (exclusive), with 2,688 quarter-hours expected. This period was selected before acquiring or scoring it. Use 1 January through 15 March 2026 local time for initial fitting and 16 March through 12 April for model selection. The selection window contains 2,684 quarter-hours, including the spring clock change. Compare the structural, ridge, gradient boosting, and hybrid models on those same intervals and select the lowest mean absolute error. Refit the statistical models on all eligible data before 13 April and score the chosen candidate on the holdout. The previously inspected March development results fall in the model selection window.

Run the holdout benchmark after the preflight reports `ready: true`. Acceptance requires 2,688 matched quarters, candidate MAE of 25 EUR/MWh or lower, and strictly lower MAE than both 24-hour and 168-hour persistence on those same quarters.

For the weekly price lag at the start of training, include archived price vintages from 25 December 2025 onward. Use an 11:00 local forecast cutoff for a standard 12:00 gate on the preceding day. Verify actual gate closures and use a cutoff at least one hour earlier for any earlier auctions.

Normalize the original December 2025 through May 2026 ENTSO-E monthly files with [the price and demand importer](day-ahead-forecast.md#entso-e-price-and-demand-exports). December contains the weekly price lag and the first UTC delivery slots of 1 January local time. Verify the availability of the exact revisions. Prepare the remainder of the timestamped auction inputs and calendar as described in the [day-ahead workflow](day-ahead-forecast.md), then run:

```powershell
$preflight = @('--calendar', 'data/local/de-lu-auction-calendar.csv', '--actual-revisions', 'data/local/de-lu-observed-prices.csv', '--start', '2025-12-31T23:00Z', '--end', '2026-05-10T22:00Z', '--area', 'DE-LU', '--min-lead-minutes', '60', '--output', 'outputs/pilot/de-lu-preflight.json')
python -m euroenergy forecast-preflight @preflight
if ($LASTEXITCODE -ne 0) { throw 'Forecast input preflight failed. Keep the holdout sealed.' }
python -m euroenergy forecast-archive --calendar data/local/de-lu-auction-calendar.csv --output outputs/pilot/de-lu-forecast
if ($LASTEXITCODE -ne 0) { throw 'Forecast archive generation failed.' }
python -m euroenergy smard-prices --input data/raw/smard/Day-ahead_prices_202512250000_202605120000_Quarterhour.csv --output data/local/de-lu-smard-evaluation-prices.csv
if ($LASTEXITCODE -ne 0) { throw 'SMARD outcome import failed.' }
python -m euroenergy forecast-preflight @preflight --evaluation-prices data/local/de-lu-smard-evaluation-prices.csv
if ($LASTEXITCODE -ne 0) { throw 'Forecast evaluation coverage check failed.' }
python -m euroenergy forecast-benchmark --forecasts outputs/pilot/de-lu-forecast/forecasts.csv --actual-revisions data/local/de-lu-observed-prices.csv --evaluation-prices data/local/de-lu-smard-evaluation-prices.csv --training-start 2025-12-31T23:00Z --selection-start 2026-03-15T23:00Z --required-area DE-LU --min-lead-minutes 60 --market-timezone Europe/Berlin --holdout-start 2026-04-12T22:00Z --holdout-end 2026-05-10T22:00Z --output outputs/pilot/de-lu-holdout
```

The 3 December 2026 preflight verified SMARD observations for all 12,476 expected delivery intervals, including all 2,688 holdout intervals. The import maps the native local clock to UTC and preserves the 92-quarter-hour spring clock-change day. The SMARD file supplies holdout outcomes. Training, model selection, and persistence still require publication times for earlier prices. The remaining files are `data/local/de-lu-auction-calendar.csv` and `data/local/de-lu-observed-prices.csv`. The readiness result is in `outputs/pilot/de-lu-preflight.json`. [SMARD time conventions](https://www.smard.de/en/switch-to-summer-time-on-smard-216450)

The ENTSO-E File Library archives for December 2025 through May 2026 are in `data/raw/entsoe/`. All 30 ZIP files passed CRC and copy verification. Their paths, hashes and coverage are recorded in `outputs/pilot/de-lu-entsoe-archive-audit.json`. [ENTSO-E File Library guide](https://transparencyplatform.zendesk.com/hc/en-us/articles/35960137882129-File-Library-Guide)

| Archive | Evidence from the downloaded files |
| --- | --- |
| Day-ahead load forecast value history | The files record `EvolutionDateTime(UTC)` and the revision label. DE-LU has a recorded evolution for all 12,476 intervals. Of those, 11,328 have an evolution strictly before 11:00 local on the preceding day. |
| Day-ahead auction prices | The files cover all 12,476 intervals. The recorded update timestamps precede the forecast cutoff for 6,620 previous-day lags and 6,716 previous-week lags. |
| Wind and solar forecasts | The export shares an update timestamp across forecast horizons. No DE-LU shared timestamp precedes the 11:00 cutoff in the audited period. The precise availability of the day-ahead forecast remains unverified. |
| Generation outages | The files include the version publication timestamp and the outage status. Reconstruct the applicable version for each cutoff before using the availability values. |
| Implicit cross-border capacity | The March DE-LU day-ahead records cover both directions with DK1 and NO2. The remaining Core borders still need verified market-coupling domains. |

The cutoff above assumes a standard 12:00 local gate. The audit checks the recorded archive fields. Confirm the original meaning of each timestamp and verify gate exceptions before scoring the holdout.

A JAO Core Final Computation sample for `2026-03-19 00:00-01:00` CET is in `data/raw/jao/finalComputation 2026-03-19 0000 - 2026-03-19 0100.zip`. The 13,106 source rows have one timestamp, `2026-03-18T23:00Z`. The [JAO importer](flow-based-domain.md#published-core-data) retained 104 active constraints with populated PTDFs at 15 hubs. Nine hub columns are empty. The exported domain and its checksums are in `outputs/pilot/jao-core-sample/`. This sample requires a documented publication time and matching Core net positions before it can support a pre-auction backtest. [JAO Core publication tool](https://publicationtool.jao.eu/core/)

An offline test confirmed that price revisions released after the model decision cutoff were excluded from model selection. A separate command-line run scored 288 synthetic validation intervals and 288 synthetic holdout intervals. Selection across all model types and the holdout scores remain pending.

When available, add `--feature-archive data/local/de-lu-features.csv` for timestamped weather and availability predictors, plus `--borders` and `--commercial` for matched comparisons with neighboring areas and an archived vendor forecast.

Requests to ENTSO-E, SMARD, Energy-Charts, JAO, the TYNDP scenario site, and the Open-Meteo weather archive failed to connect from the execution workspace. The DE-LU acceptance run requires the following inputs for the selected dates.

| Input | Required evidence |
| --- | --- |
| Demand, wind and solar forecasts | Delivery interval, zone, source publication and revision. For raw weather forecasts, record run initialization and actual availability separately. |
| Available generation and offers | Unit outages or zonal availability, fuel and carbon prices, and any offer and interconnector assumptions known before the auction. Record the timestamp of each. |
| Coupling constraints | Published directional capacities or a complete PTDF and RAM domain for each delivery interval with its publication time. |
| Auction outcomes | Native quarter-hour clearing price and its publication revisions. Archive auction cutoff times and boundary agreements. |
| External forecasts | An archived commercial forecast with the same market, delivery intervals and known issue times if available. |
| Long-term scenarios | Regional demand and technology buildout paths, conditional commodity prices, multi-year weather and hydro inflows, and dated grid reinforcements. |

An ENTSO-E product labeled day-ahead can be published after the auction. Archive eligibility depends on the issue time of the exact forecast. Archived individual ECMWF IFS runs can provide wind and solar weather inputs for the March pilot if the required fields and forecast steps have documented pre-auction availability. Record when those fields were available as well as when the model was initialized. [ENTSO-E generation publication rules](https://transparencyplatform.zendesk.com/hc/en-us/articles/16648445340180-Generation-Forecasts-for-Wind-and-Solar-14-1-D) · [Open-Meteo run archive](https://open-meteo.com/en/docs/single-runs-api) · [JAO data access](https://www.jao.eu/publication-tool) · [TYNDP scenario data](https://2024.entsos-tyndp-scenarios.eu/download/)

TenneT's published wind series is based on 08:00 forecasts and released at 18:00. Its release time falls after the pilot's 11:00 cutoff. A trial request for a historical NOAA GFS run also failed at the workspace's DNS lookup. An original weather run can support the model when the availability of its exact forecast fields is documented. [TenneT wind forecast publication](https://netztransparenz.tennet.eu/de/strommarkt/transparenz/transparenz-deutschland/netzkennzahlen/tatsaechliche-und-prognostizierte-windenergieeinspeisung/) · [NOAA GFS archive](https://registry.opendata.aws/noaa-gfs-bdp-pds/)

The specific external inputs for the acceptance window are DE-LU load forecasts and eligible generation forecasts or original weather runs for delivery from 1 January through 10 May 2026, published availability and fuel and carbon cost inputs as of the corresponding cutoffs, and complete eligible market coupling domains on the included borders for the same delivery dates. The lagged-price inputs and training labels need timestamped DE-LU price vintages from 25 December 2025 through 10 May 2026. A dated long-term case requires the TYNDP 2026 Supply Tool workbooks, Demand and Hydro Inflow tables, PECD weather series, Fuel and CO2 Prices, and Line Data and Nodes. Both the official file host and the Open-TYNDP mirror were unreachable from the workspace. [TYNDP 2026 scenario files](https://2026.entsos-tyndp-scenarios.eu/download/) · [Open-TYNDP data catalog](https://open-tyndp.readthedocs.io/en/latest/tyndp_2026/)

The `forecast-grid-check` integration uses dispatch from a saved pre-auction forecast and retains its cutoff and export hashes. An offline check used two synthetic DE-LU and NL quarter-hours on the 6,737-bus European grid. Both intervals balanced within 0.000001 MW, with zero modeled overloads and zero market or grid shortfall. A separate two-bus test verified that the check traced a 60 MW schedule to a 40 MW branch limit, recorded 20 MW of redispatch in each direction, and rejected a dispatch export that failed its manifest hash. The full-grid example is in `outputs/pilot/forecast-grid-smoke/`.

### Statistical development comparison

```powershell
python -m euroenergy forecast-development --archive-root data/raw/entsoe --evaluation-prices data/local/de-lu-smard-evaluation-prices.csv --output outputs/pilot/de-lu-recorded-time-development
```

The run fitted on 384 of 7,104 expected quarter-hours from 1 January through 15 March. All four models were scored on the same 1,824 of 2,684 quarter-hours from 16 March through 12 April. Inputs were 24- and 168-hour price lags, day-ahead demand, and local calendar features. The run used ENTSO-E `UpdateTime(UTC)` for lagged prices and training labels, and `EvolutionDateTime(UTC)` for demand. It excluded ambiguous prices at the same recorded time and price rows with timestamps before the assumed auction gate. For example, February contains different price sequences with the same update in November. That timestamp cannot establish availability in February. SMARD supplied the observed development outcomes only. The April–May holdout was excluded from training and scoring.

| Model | MAE (EUR/MWh) | Negative-price intervals detected (out of 231) | MAE on 62 price spikes (EUR/MWh) |
| --- | ---: | ---: | ---: |
| Previous day | 47.55 | 95 | 63.99 |
| Previous week | 58.30 | 27 | 102.75 |
| Ridge regression | 40.40 | 35 | 77.53 |
| Gradient boosting | 45.54 | 4 | 57.02 |

A spike is an observed price of at least 200 EUR/MWh in absolute value. Ridge lowered overall error by 15% relative to the previous-day benchmark and detected fewer negative-price intervals. The benchmark remains a development result based on partial coverage and recorded timestamps. The structural and hybrid comparisons still require verified auction inputs. The command writes interval forecasts with each input's selected archive timestamp, individual scores, source file hashes and exclusions.

#### Daily model refits

```powershell
python -m euroenergy forecast-development --archive-root data/raw/entsoe --evaluation-prices data/local/de-lu-smard-evaluation-prices.csv --include-outages --walk-forward --output outputs/pilot/de-lu-walk-forward
```

On the same 1,824 scored quarters, daily refits changed boosting MAE from 45.54 to 40.65 EUR/MWh and ridge MAE from 40.40 to 41.73 EUR/MWh. The 21 daily fits used between 384 and 2,016 training quarters. Each fit used price revisions recorded by its forecast cutoff from earlier auctions. The original fixed ridge retains the lowest development error. The daily comparison did not use April–May holdout outcomes. The JSON reports the cutoff and coverage for every fit.

#### Generation outage comparison

```powershell
python -m euroenergy forecast-development --archive-root data/raw/entsoe --evaluation-prices data/local/de-lu-smard-evaluation-prices.csv --include-outages --output outputs/pilot/de-lu-outage-development
```

The run selects the highest published version of each notice at the assumed 11:00 local cutoff, then applies its status and effective window. It counts distinct generation units with an active notice that overlaps each quarter-hour and the subset reported at zero capacity. If multiple active notices cover a unit in the same quarter, it uses the smallest reported capacity to determine whether the unit counts as zero. The counts cover generation-unit notices. A full measure of available MW requires matching production and generation assets to a dated unit register and resolving overlap across asset levels. [ENTSO-E outage definitions](https://transparencyplatform.zendesk.com/hc/en-us/articles/16652173943828-Planned-Unavailability-Changes-in-Actual-Availability-of-Generation-Production-Units-15-1-A-15-1-B-15-1-C-15-1-D)

| Model | MAE with previous inputs (EUR/MWh) | MAE with outage features (EUR/MWh) |
| --- | ---: | ---: |
| Ridge regression | 40.40 | 53.30 |
| Gradient boosting | 45.54 | 41.36 |

Both comparisons use the same 384 training and 1,824 development quarter-hours. The two outage features improved boosting by 4.18 EUR/MWh and raised ridge error by 12.90 EUR/MWh. The best development result remains 40.40 EUR/MWh for the original ridge. The output preserves 5,961 selected notice segments from 135 units, along with their versions, publication timestamps, capacity and source hashes. The independent holdout remains unscored. The observed date range and publication assumptions are the same as in the original comparison.

The directional capacity spot check for 16 March through 12 April found 2,684 delivery records per direction linking DE-LU with DK1 and NO2. Only 1,440 records per direction had a recorded update at or before the assumed 11:00 cutoff. A complete structural comparison still needs verified renewable and fuel inputs and the Core coupling domains.

#### Demand-based market-clearing proxy

```powershell
python -m euroenergy forecast-development --archive-root data/raw/entsoe --evaluation-prices data/local/de-lu-smard-evaluation-prices.csv --include-merit-order --output outputs/pilot/de-lu-merit-order-development
```

The local renewable archive's shared update field provides zero eligible pre-cutoff wind or solar records in the source audit. The public ENTSO-E, JAO, ECMWF, Open-Meteo and DWD hosts again failed name resolution from the workspace. The development case fits aggregate monotone offer blocks from 576 earlier DE-LU load forecast and price pairs as recorded by 11:00 Berlin time on 7 March. There is one supply curve per six-hour Berlin delivery band. Offered MW use demand quantiles and an upper bound of twice the maximum demand observed in that band's fit. Each new demand forecast clears the frozen bid blocks in the market optimizer. The blocks approximate the single-zone price response to demand and include no verified generator or cross-border offers. A ridge model estimates clearing residuals on a separate set of 384 earlier quarters using the same clock, demand and lagged price features as the statistical baseline. [ENTSO-E generation publication rules](https://transparencyplatform.zendesk.com/hc/en-us/articles/16648445340180-Generation-Forecasts-for-Wind-and-Solar-14-1-D)

| Model on the same 1,824 development quarters | MAE (EUR/MWh) | Spike MAE (EUR/MWh) | Negative-price intervals detected (out of 231) |
| --- | ---: | ---: | ---: |
| Previous day | 47.55 | 63.99 | 95 |
| Previous week | 58.30 | 102.75 | 27 |
| Ridge regression | 40.40 | 77.53 | 35 |
| Gradient boosting | 45.54 | 57.02 | 4 |
| Market-clearing proxy | 44.70 | 88.38 | 0 |
| Market clearing with ridge correction | 40.24 | 73.19 | 32 |

The hybrid beat ridge by 0.16 EUR/MWh overall and had lower MAE on 15 of 21 scored Berlin delivery days. When one day is omitted at a time, the hybrid's MAE gain ranges from -0.05 to +0.81 EUR/MWh. The small overall gain therefore depends on which days are included. The clearing proxy alone missed every negative-price interval. The output includes the estimated bids, as-of timestamps, interval predictions and paired diagnostics. `outputs/pilot/de-lu-forecast-milestone-preflight.json` records that the acceptance archive still lacks the verified auction calendar and observed price revisions. The April-May holdout was excluded from fitting and scoring.

## Controlled price-driver results

The baseline reproduced all 22,176 archived prices exactly across 33 modeled areas and 672 delivery intervals. The experiment ran nine individual changes and four combined cases. Each run uses the same archived window and holds the designated fixed exchange schedules constant. Effects are changes in model outcomes under the declared assumptions. The inputs include technology-level offers and realized renewable proxies.

| Change from baseline | Spain mean price change (EUR/MWh) | France mean price change (EUR/MWh) |
| --- | ---: | ---: |
| Spanish wind availability ×1.4 | −9.68 | −4.67 |
| Spanish solar availability ×1.4 | −11.71 | −5.11 |
| Spanish demand ×1.05 | +3.54 | +3.10 |
| French nuclear availability −1,000 MW | +2.06 | +2.96 |
| Gas offers +20 EUR/MWh | +4.14 | +4.79 |
| Carbon costs +25 EUR/tCO2 in four fossil groups | +3.52 | +6.08 |
| Increase Spain-France transfer limits by 1,000 MW in each direction | −0.01 | +0.65 |
| Spanish wind increase and transfer reinforcement | −6.42 | −4.66 |

In this setup the effect of Spanish wind depends on the transfer constraint. The joint wind and reinforcement case has a nonzero price interaction in 255 zone-intervals. The combination output records the joint price change minus the sum of the individual changes, at every zone and interval. The study also tests lower renewable offers and more reservoir headroom.

The carbon case uses illustrative direct emission intensities of 0.40, 0.90, 1.10, and 0.75 tonnes of CO2 per electrical MWh for gas, hard coal, lignite, and oil. In DE-LU the mean modeled price rose by 14.57 EUR/MWh. Hard coal and lignite output fell by a combined 1.24 TWh over the week, gas output increased by 0.33 TWh, and net imports increased by 0.77 TWh. With both the gas offer and carbon increases, the DE-LU price rose by 19.00 EUR/MWh and gas output fell by 0.13 TWh. The combined case has a nonzero price interaction in 5,292 zone-intervals. These comparisons use hard-coded offer adjustments and the archived week's other assumptions.

`prices.csv` includes the price, difference from baseline, net imports, and balance diagnostics. `dispatch.csv` records the changing generation, availability, and offers. `exchanges.csv` records flow changes and any newly reached upper or lower limits. With `--flow-based-domain`, a separate table lists the PTDF constraint slack and marginal values. With a grid interval, grid exports list branch loading and post-clear redispatch for that interval. The nodal corrections are a physical check after zonal pricing.

The [historical replay](replay.md#reference-run-results) writes `coverage.csv` with the 33 market areas and the 36-country and territory physical inventory. Albania and Ukraine have grid-only coverage in the archived replay, Germany and Luxembourg share a modeled area, and the aggregate area proxies in the replay remain in effect. The cached archive supports historical reconstruction.

## Chronological scenarios and storage

The example defines two zones, phased capacity and corridor assumptions, hourly seasonal profile shapes, and a battery and reservoir. The 2027 tests each produced 35,040 quarter-hours. The renewable capture price was 65.97 EUR/MWh in the base case and 85.36 EUR/MWh in the low-wind and lower-inflow case. The baseline run through 2050 produced 844,224 quarter-hours. All three served all modeled load, with every expected quarter-hour present in both zones on an independent scan of the exports. The through-2050 run took 182 seconds and solved 38 unique windows. The default horizon solves up to 48 hours and commits the first 24, then passes the end-of-window storage state into the next solve. If the LP schedules simultaneous charging and discharging, the engine solves an exclusive-mode dispatch and computes prices from the fixed-mode LP.

Each zone, offer, corridor and storage asset must have its required profile fields. A profile can hold a constant, an hourly day, a quarter-hourly day, a Monday-starting UTC week of 672 quarters, or a full UTC weather year at hourly or quarter-hour resolution. An hourly value is held constant over the four constituent quarters. Weekly profiles are matched by UTC weekday and time. Annual profiles are matched by UTC month and day. A non-leap profile supplies 28 February values for 29 February. The scenario phase selects known profile names for each month. The input JSON and applied variants identify the case. Each window uses the load, supply, prices, directional capacity, inflow, and initial storage state declared for that case.

The monthly performance check used the same January 2027 input and horizon with and without the cache. Caching reduced the number of solves from 31 to 2. All four decompressed export tables matched byte for byte. The measured elapsed times on the local Windows executor were 0.79 and 0.56 seconds. Exact matching of inputs and storage states determines reuse. Distinct weather and grid paths can have less reuse.

The European scale test covered all 35,040 delivery intervals in 2027 across 33 modeled areas, 297 offers and 69 corridors. It repeated one archived day to stress the full-width output path. The run calculated 1,156,320 zonal price rows, took about 450 seconds, and reported 2.71 TWh of modeled unserved energy under those repeated assumptions. Those scarcity flags reflect the inherited template and show why the European case needs calibrated capacity and market inputs.

```powershell
python -m euroenergy scenario-seed --replay-dir outputs/europe-march-2026 --template-date 2026-03-23T00:00Z --start 2027-01-01T00:00Z --output outputs/pilot/europe-inputs-2027.json
python -m euroenergy scenario --inputs outputs/pilot/europe-inputs-2027.json --start 2027-01-01T00:00Z --end 2028-01-01T00:00Z --output outputs/pilot/europe-2027
```

The full European scale run used the same repeated historical day and covered 4 December 2026 through 31 December 2050 in Europe/Berlin. It verified 844,224 consecutive quarter-hours and 27,859,392 area-price values, with matching dispatch and exchange arrays. The run took about 57 seconds and used two distinct optimizer windows. The archive index and data total about 0.52 MB for this repeated input. The modeled unserved energy was 65.2 TWh over the full horizon under the repeated assumptions. Storage, demand growth, weather variation, capacity changes, and grid projects require separate scenario inputs.

A second scale run used the full 23–29 March 2026 UTC profile and aligned it by UTC weekday. It verified all 844,224 quarters across 33 modeled areas, 297 offers and 69 corridors. The eight distinct optimizer windows took about 83 seconds to run with archive reuse. Fixed exchanges required artificial absorption in 12,560 quarters, with 1.20 TWh across Moldova and Serbia under the repeated weekly assumptions. Modeled unserved demand totaled 48.33 TWh. The fallback keeps the declared flow limits and writes artificial absorption and generation separately from physical supply and unserved demand. These figures measure consistency of the illustrative inputs. Seasonal profiles, dated generation and grid changes, storage, and verified transfer capacity are still needed for a calibrated European scenario.

```powershell
$weekly = 'outputs/pilot/europe-inputs-week-through-2050.json'
python -m euroenergy scenario-seed --replay-dir outputs/europe-march-2026 --template-date 2026-03-23T00:00Z --template-days 7 --start 2026-12-03T23:00Z --output $weekly
python -m euroenergy scenario --inputs $weekly --start 2026-12-03T23:00Z --end 2050-12-31T23:00Z --compact --output outputs/pilot/europe-week-through-2050
```

A sensitivity changed only fixed exchanges touching Moldova or Serbia. For every fixed value `x`, it made the lower bound `min(0, x)` and the upper bound `max(0, x)`, so the archived value limited the flow in its original direction. On the same 844,224 quarters, artificial absorption fell to zero and modeled unserved energy was 48.02 TWh. This comparison tests the effect of flexibility in the inherited fixed schedules. The bounds are derived from past exchanges. The exact case and run are in `outputs/pilot/europe-inputs-week-flexible-boundary.json` and `outputs/pilot/europe-week-flexible-boundary-2050/`.

### Paired scenario comparisons

`scenario-compare` aligns compact archives by UTC delivery quarter and market area, then reports prices and energy by area. The price columns use only quarters where both cases balance without modeled unserved load or artificial injection or absorption in any area. Energy totals include every selected quarter. The summary records the common sample size, each scenario's diagnostic count, and source checksums.

```powershell
python -m euroenergy scenario-compare --baseline outputs/pilot/europe-week-through-2050 --candidate outputs/pilot/europe-week-flexible-boundary-2050 --output outputs/pilot/europe-week-boundary-comparison
```

The fixed and flexible exchange cases had 81,640 paired diagnostic-free quarters out of 844,224 (9.7%). Across the 33 areas on those quarters, the unweighted mean absolute price change was 0.27 EUR/MWh. The flexible case removed 1.20 TWh of artificial absorption and reduced modeled unserved energy from 48.33 to 48.02 TWh. A separate local capacity screen added each area's available generation and maximum permissible net imports for each quarter. Even under that optimistic import assumption, the resulting minimum shortfall accounted for the flexible case's entire modeled deficit. The shortfalls in this case concentrate in Kosovo, Moldova, Switzerland and Ireland. The area tables and `local_capacity_screen.csv` are in `outputs/pilot/europe-week-boundary-comparison/`.

The dated sensitivity starts from the flexible case. It adds 5% to demand and 20% to available wind and solar in 2035, then raises those increases to 10% and 40% in 2045. Each phase applies its factors to the original weekly profile, with the same exchange limits. Archive checks verified all 844,224 quarters and the four quarters immediately before and at the two UTC phase boundaries. This scenario uses illustrative growth factors and inherited capacity and exchange assumptions.

| Compared period | Paired diagnostic-free quarters | Mean absolute price change (EUR/MWh) | Baseline unserved (TWh) | Dated case unserved (TWh) |
| --- | ---: | ---: | ---: | ---: |
| 2035–2044 | 26,092 of 350,688 | 2.60 | 19.95 | 28.01 |
| 2045–2050 | 11,268 of 210,332 | 10.54 | 11.96 | 22.38 |

To recreate the dated inputs, copy `replay_week` into a separate profile for each phase. Scale the demand and the 69 wind and solar availability series by their declared factors. In `phases`, use that profile for all months from 1 January of the respective year at 00:00 UTC. The exact generated case is in `outputs/pilot/europe-inputs-week-dated-boundary.json`.

```powershell
python -m euroenergy scenario --inputs outputs/pilot/europe-inputs-week-dated-boundary.json --start 2026-12-03T23:00Z --end 2050-12-31T23:00Z --compact --output outputs/pilot/europe-week-dated-through-2050
$cases = @('scenario-compare', '--baseline', 'outputs/pilot/europe-week-flexible-boundary-2050', '--candidate', 'outputs/pilot/europe-week-dated-through-2050')
python -m euroenergy @cases --start 2035-01-01T00:00Z --end 2045-01-01T00:00Z --output outputs/pilot/europe-week-dated-2035-comparison
python -m euroenergy @cases --start 2045-01-01T00:00Z --output outputs/pilot/europe-week-dated-2045-comparison
```

For `2050-12-24T23:00Z`, the fixed case carried 686 MW of artificial market absorption into the nodal audit as a separate diagnostic. The grid calculation cleared all ten modeled overloads without additional nodal shortfall or artificial nodal balance in that quarter. Its artifacts are in `outputs/pilot/europe-week-2050-diagnostic-grid/`.

The compact archive stores full-precision numerical results in `scenario_windows.zip` and every committed quarter-hour span in `window_index.csv`. A repeated window references the payload from the same exact inputs, including the initial storage state. The index includes committed intervals only. Export any selected UTC range to the standard CSV files before running a nodal check. The tests compare the decompressed compact export with the default CSV export byte for byte.

```powershell
python -m euroenergy scenario-seed --replay-dir outputs/europe-march-2026 --template-date 2026-03-23T00:00Z --start 2026-12-03T23:00Z --output outputs/pilot/europe-inputs-through-2050.json
python -m euroenergy scenario --inputs outputs/pilot/europe-inputs-through-2050.json --start 2026-12-03T23:00Z --end 2050-12-31T23:00Z --compact --output outputs/pilot/europe-through-2050
python -m euroenergy scenario-export --scenario-dir outputs/pilot/europe-through-2050 --inputs outputs/pilot/europe-inputs-through-2050.json --start 2050-12-31T12:00Z --end 2050-12-31T12:30Z --output outputs/pilot/europe-2050-extract
python -m euroenergy scenario --inputs data/illustrative-scenario.json --start 2026-12-03T23:00Z --end 2050-12-31T23:00Z --variant low_wind_dry --compact --output outputs/pilot/illustrative-dry-through-2050
```

In the two-zone low-wind and lower-inflow case, the compact archive also covered 844,224 quarter-hours. An independent check recomputed the zonal balances and verified the battery and hydro energy transitions within and across all 8,794 committed windows. The case served all modeled demand. Its renewable capture price was 76.86 EUR/MWh under the illustrated assumptions. See `outputs/pilot/scenario-archive-audit.json` for the index and balance checks.

### Local supply limits and 2050 sensitivities

`scenario-adequacy` reads the committed quarters of a compact archive. It subtracts modeled available generation, maximum permitted net imports and optimistic storage discharge from area demand, with a floor of zero. Mandatory exports reduce the import term. The envelope uses each area's directional limits and ignores competition with neighboring areas for imports. Storage can contribute its full discharge rating in this screen, even during periods when its stored energy may be insufficient. The result is a lower bound on local supply gaps under the given inputs.

```powershell
python -m euroenergy scenario-adequacy --scenario-dir outputs/pilot/europe-week-flexible-boundary-2050 --inputs outputs/pilot/europe-inputs-week-flexible-boundary.json --output outputs/pilot/europe-flexible-adequacy
python -m euroenergy scenario-adequacy --scenario-dir outputs/pilot/europe-week-dated-through-2050 --inputs outputs/pilot/europe-inputs-week-dated-boundary.json --output outputs/pilot/europe-dated-adequacy
```

The lower bound matched total modeled unserved energy in both archives, at 48.02 TWh in the flexible case and 66.49 TWh in the dated case. The archived zonal offer availability and transfer limits therefore account for the shortfall totals in these tests. The dated case peaks below report load and supply at the same quarter. Positive net imports aid supply and negative values reflect required exports. These are assumptions and results inside the dated case.

| Area | Demand at peak gap (MW) | Available generation (MW) | Maximum net imports (MW) | Peak local gap (MW) |
| --- | ---: | ---: | ---: | ---: |
| Switzerland | 10,101.96 | 9,649.89 | −2,103.00 | 2,555.07 |
| Ireland | 5,434.77 | 3,245.14 | 1,043.00 | 1,146.63 |
| Kosovo | 1,183.82 | 797.28 | −1.00 | 387.54 |
| Moldova | 864.60 | 410.90 | 94.00 | 359.70 |
| Montenegro | 473.11 | 911.66 | −450.00 | 11.45 |

The firm-capacity cases add one fully available diagnostic offer per named area at 1,000 EUR/MWh throughout the modeled horizon. Size each offer at the named fraction of `peak_minimum_shortfall_mw` in `scenario_area_adequacy.csv`. Montenegro stays outside the four-area sensitivity. The Swiss exchange cases use columns B–I from the archived Swissgrid annual CSV over the same template week, with the Austria-boundary signs reversed to match the model's `AT--CH` direction. They replace the four fixed schedules with historical intraday NTC repeated through 2050. The year, market horizon and nominal nature of these inputs are part of the sensitivity definition. [Swissgrid cross-border data](https://www.swissgrid.ch/en/home/operation/grid-data/cross-border-load-flows.html)

| Dated 2050 sensitivity | Hypothetical firm capacity (GW) | Modeled unserved energy (TWh) | Quarters with a market diagnostic |
| --- | ---: | ---: | ---: |
| Reference | 0 | 66.495 | 775,702 |
| Half of screened peaks | 2.224 | 9.494 | 305,844 |
| Full screened peaks | 4.449 | 0.004 | 1,252 |
| Swiss intraday NTC | 0 | 47.336 | 775,702 |
| Swiss intraday NTC and full peaks in Ireland, Moldova and Kosovo | 1.894 | 0.004 | 1,252 |

Each case covers the same 844,224 quarters and reports zero artificial injection or absorption. The four alternatives had 68,522 diagnostic-free quarters in common with the reference. On that subset, the firm-capacity cases had zero average absolute price change. The two Swiss NTC cases averaged a 0.61 EUR/MWh absolute price change across the 33 areas. The roughly 3.58 GWh left in the full and combined cases came from Montenegro. The generated inputs, scenario archives and comparisons are under `outputs/pilot/`, with prefixes `europe-inputs-dated-` and `europe-dated-`.

At the dated Swiss peak quarter on 4 January 2045 at 18:00 UTC, the NTC sensitivity reduced market unserved load across the model from 2,974.71 to 419.64 MW. Both runs resolved all modeled line overloads after redispatch without additional nodal shortfall. This is a one-quarter physical check of the two dispatches under the scenario topology. The output directories are `outputs/pilot/europe-dated-swiss-peak-fixed-grid/` and `outputs/pilot/europe-dated-swiss-peak-swiss-ntc-grid/`.

For calibration, replace generation availability and transfer bounds with dated vintages. Swissgrid already supplies the intraday series tested here. A pre-auction case needs the matching day-ahead capacity and auditable Swiss plant availability. For Ireland, align EirGrid generation and load with the geographic zone and obtain availability by interconnector. For Moldova, reconcile the Romania and Ukraine flow and allocation products with unit availability. For Kosovo, use KOSTT unit availability and border allocations. The ERO electricity balance provides annual context. Direct requests to the EirGrid, Moldelectrica and ERO hosts failed at name resolution from the workspace. [EirGrid system reports](https://www.eirgrid.ie/grid/system-and-renewable-data-reports) · [Moldelectrica flows](https://moldelectrica.md/en/electricity/cross_border_flows) · [ERO 2026 consultation](https://ero-ks.org/zrre/sites/default/files/Publikimet/Bilancet/Consultation%20Report%20-%20TSO-MO%20MAR%202026.pdf)

### Montenegro export schedule sensitivity

Every remaining shortfall in the Swiss NTC and three-firm-offer case occurred while Montenegro was required to export 600 MW to Italy and received 150 MW from Bosnia and Herzegovina. These obligations left a 450 MW net export from Montenegro. At the largest gap, on 4 January 2045 at 20:00 UTC, the case supplied 911.66 MW of available generation against 473.11 MW of modeled demand. After the fixed net export, 11.45 MW remained unserved. All 1,252 affected quarters trace back to four quarters in the repeated weekly profile.

`fixed_schedule_relief_mw` permits a fixed flow to decrease toward zero in one selected direction. `forward` refers to positive flow from the declared origin to destination. `reverse` refers to negative flow. The sensitivity retains the original maximum in its direction and applies to fixed schedules only. It leaves limits already defined as ranges and the opposite direction unchanged. Relief from multiple selected variants adds within each direction. The test case adds the following `variants` entries to `outputs/pilot/europe-inputs-dated-swiss-and-three-firm.json` and saves the result in `outputs/pilot/europe-inputs-dated-montenegro-relief.json`.

```json
{
  "montenegro_relief_6mw": {"fixed_schedule_relief_mw": {"IT--ME": {"reverse": 6}}},
  "montenegro_relief_12mw": {"fixed_schedule_relief_mw": {"IT--ME": {"reverse": 12}}}
}
```

| Sensitivity | Modeled unserved energy (GWh) | Quarters with a shortage | Artificial balance (MWh) |
| --- | ---: | ---: | ---: |
| Fixed schedule | 3.584 | 1,252 | 0 |
| Up to 6 MW less export | 1.706 | 1,252 | 0 |
| Up to 12 MW less export | 0 | 0 | 0 |

All three runs cover the same 844,224 quarters across 33 modeled areas and use the same demand and generation availability. The audit verified that each variant changed only the reverse fixed export bound on `IT--ME`, in 748,740 quarters. With 12 MW of relief, the average absolute price change across all areas on the 842,972 paired diagnostic-free quarters was 0.0006 EUR/MWh. Over the peak quarter, Montenegro's export was 588.55 MW, which was 11.45 MW less than the reference. Its modeled price moved from the 4,000 EUR/MWh unserved-load penalty to 95 EUR/MWh. Both nodal checks cleared all modeled overloads after redispatch and showed no additional nodal shortfall. The audit and peak outputs are under `outputs/pilot/` with the prefix `europe-montenegro-`.

```powershell
$inputs = 'outputs/pilot/europe-inputs-dated-montenegro-relief.json'
$base = 'outputs/pilot/europe-dated-swiss-and-three-firm-2050'
foreach ($mw in @(6, 12)) {
    $variant = "montenegro_relief_${mw}mw"
    $candidate = "outputs/pilot/europe-montenegro-relief-${mw}mw-2050"
    python -m euroenergy scenario --inputs $inputs --start 2026-12-03T23:00Z --end 2050-12-31T23:00Z --variant $variant --compact --output $candidate
    python -m euroenergy scenario-compare --baseline $base --candidate $candidate --output "outputs/pilot/europe-montenegro-relief-${mw}mw-comparison"
}
```

For historical verification, obtain offered and allocated day-ahead capacity for the Italy Centre-South–Montenegro border from JAO, plus scheduled commercial exchanges and nominations for 23–29 March 2026. Preserve both directions and the native times. Match Italy Centre-South to the model's aggregated Italy area explicitly. The March ENTSO-E implicit-capacity extract had no rows with Montenegro's area map code. Direct requests to the CGES, JAO and ENTSO-E hosts did not resolve from the workspace. The sensitivity uses a hypothetical change to the inherited schedule. [JAO auctions](https://new-prod.jao.eu/auctions) · [CGES daily allocation rules](https://cges.me/wp-content/uploads/2025/12/Rules_for_Daily_Capacity_Allocation_on_IT-ME_Border.pdf)

## Nodal check and metered flows

```powershell
python -m euroenergy scenario-seed --replay-dir outputs/europe-march-2026 --template-date 2026-03-23T00:00Z --start 2035-01-01T00:00Z --output outputs/pilot/europe-inputs.json
python -m euroenergy scenario --inputs outputs/pilot/europe-inputs.json --start 2035-01-01T00:00Z --end 2035-01-02T00:00Z --output outputs/pilot/europe-2035-day
python -m euroenergy scenario-grid-check --scenario-dir outputs/pilot/europe-2035-day --inputs outputs/pilot/europe-inputs.json --grid-dir data/grid --at 2035-01-01T12:00Z --output outputs/pilot/europe-2035-grid
python -m euroenergy scenario-grid-check --scenario-dir outputs/pilot/europe-2035-day --inputs outputs/pilot/europe-inputs.json --grid-dir data/grid --start 2035-01-01T00:00Z --end 2035-01-02T00:00Z --output outputs/pilot/europe-2035-grid-day
python -m euroenergy scenario-grid-check --scenario-dir outputs/pilot/europe-2050-extract --inputs outputs/pilot/europe-inputs-through-2050.json --grid-dir data/grid --start 2050-12-31T12:00Z --end 2050-12-31T12:30Z --output outputs/pilot/europe-2050-grid
python -m euroenergy swiss-grid-replay --schedules data/raw/swissgrid/Grenzfluesse-2026.csv --metered data/raw/swissgrid/EnergieUebersichtCH-2026.xlsx --resolution 60 --network-scope europe --workers 4 --start 2026-03-24T00:00Z --end 2026-03-25T00:00Z --output outputs/pilot/swiss-metered-check
python -m euroenergy swiss-grid-replay --schedules data/raw/swissgrid/Grenzfluesse-2026.csv --metered data/raw/swissgrid/EnergieUebersichtCH-2026.xlsx --resolution 15 --network-scope europe --workers 4 --start 2026-03-24T00:00Z --end 2026-03-25T00:00Z --output outputs/pilot/swiss-metered-15min
```

The 2035 transfer check used one repeated historical market day as an illustrative input. It mapped 33 areas onto 6,737 buses and 9,974 branches in the existing European grid. The selected quarter-hour had 18 overloaded branches before redispatch and zero after, with no modeled nodal unserved load or artificial balance. Use `--start` and `--end` for a continuous physical check. The outputs contain quarter-hour branch loading and redispatch in compressed CSV, a coverage and balance table at each timestamp, and aggregate MWh totals. Two extracted quarter-hours on 31 December 2050 had 31 overloaded branch-intervals before redispatch and zero afterwards. Commercial exchanges and zonal unused renewable availability come from the zonal exports. Metered unit connections and operating limits are required to attribute observed renewable curtailment to the grid by generator.

The full 2035 illustrative day produced 96 intervals of nodal results, with 1,417 branch-interval overloads before redispatch and zero afterward. Upward and downward redispatch each totaled 21.63 GWh. The physical solve introduced zero additional unserved energy and zero artificial balancing. The market scenario supplied 7.41 GWh less than demand under its input assumptions. That zonal shortfall remains in the output as a separate quantity. The maximum absolute nodal balance residual was below 0.00005 MW.

The 2035 day and the matching clock times in the long archive had identical area prices and offered generation costs within numerical tolerance. Their dispatch differed under the same underlying profiles because there are multiple cost-minimizing allocations at the proxy offer prices. The nodal checks therefore use the exact dispatch of each selected scenario window. Plant-level offers and metered dispatch would help identify which allocation matches physical operation.

The Swiss check matched 96 independently metered border-hours. Pooled error was about 731 MW after redispatch, compared with about 953 MW before redispatch and 543 MW for the archived commercial schedules. The physical solve cleared loading violations and improved on its pre-redispatch estimate. The commercial schedules remained a stronger benchmark for this day. The longer comparison and the input preparation are in [Swiss grid validation](swiss-grid-validation.md).

The 15-minute replay of 24 March 2026 solved all 96 UTC intervals and matched all 384 Swissgrid measurements across the Austrian, German, French, and Italian borders. Across the European model, the number of overloaded branch-intervals fell from 1,296 to zero after redispatch. Modeled grid unserved energy and artificial balancing were both zero.

| Mean absolute error against Swissgrid (MW) | Published commercial schedule | Nodal before redispatch | Nodal after redispatch |
| --- | ---: | ---: | ---: |
| Four borders pooled | 550.1 | 967.9 | 741.9 |
| Total Swiss net exchange | 44.2 | 43.4 | 108.8 |

Redispatch improved the pooled error and increased the error on total Swiss net exchange. The change lowered border-flow error for France and Italy and raised it for Austria and Germany. The four-border comparison uses operator-metered flows. The overload and redispatch results are model estimates under the grid snapshot and rating assumptions.

The unconstrained solve for 26 March 2026 at 21:00 UTC initially returned a success status with a 0.000161 MW residual. The solution exceeded the existing 0.0001 MW equation tolerance. The solver now checks residuals before returning a solution and tries the interior-point method when the first solution fails the check. The repeated three-interval run had no post-redispatch overloads and a maximum post-redispatch nodal residual of 0.00000029 MW.

```powershell
python -m euroenergy swiss-grid-replay --schedules data/raw/swissgrid/Grenzfluesse-2026.csv --metered data/raw/swissgrid/EnergieUebersichtCH-2026.xlsx --resolution 15 --network-scope europe --workers 1 --start 2026-03-26T20:45Z --end 2026-03-26T21:30Z --output outputs/pilot/swiss-numerical-fix
python -m euroenergy swiss-grid-replay --schedules data/raw/swissgrid/Grenzfluesse-2026.csv --metered data/raw/swissgrid/EnergieUebersichtCH-2026.xlsx --resolution 15 --network-scope europe --workers 8 --start 2026-03-23T00:00Z --end 2026-03-30T00:00Z --output outputs/pilot/swiss-metered-15min-week
```

The full week then matched 2,688 Swissgrid meter observations across 672 quarter-hours. Redispatch removed all 9,230 modeled branch-interval overloads. There was zero modeled grid unserved energy and zero artificial balancing. Ten intervals carried a market diagnostic, so the clean comparison covers 662 intervals. The maximum absolute nodal balance residual was below 0.00006 MW.

| 23-29 March, flow MAE (MW) | Published commercial schedule | Nodal before redispatch | Nodal after redispatch |
| --- | ---: | ---: | ---: |
| Switzerland-Austria | 482.8 | 523.0 | 539.8 |
| Switzerland-Germany | 725.6 | 753.4 | 1,002.5 |
| Switzerland-France | 886.2 | 1,588.5 | 1,265.2 |
| Switzerland-Italy | 443.1 | 1,268.1 | 631.2 |
| Four borders pooled | 634.4 | 1,033.2 | 859.7 |
| Four borders pooled, without diagnostics | 635.1 | 1,032.8 | 862.7 |
| Total Swiss net exchange | 101.7 | 131.3 | 142.7 |

Redispatch improved pooled border-flow error by 16.8% from the initial nodal estimate. The published commercial schedule had the lowest error at each border. The per-border scores and source hashes are in `outputs/pilot/swiss-metered-15min-week/nodal_scorecard.json`. Pooled scores are in `pooled_validation.json` in the same directory.

In the profiled three-interval reproduction, the HiGHS wrapper used 28.6 of the 29.4 seconds spent in physical dispatch, including one retry. The profile is saved as `outputs/pilot/swiss-nodal-profile.pstats`. The timing covers these three dispatch conditions on the local executor.

On 19 March 2026, the optional schedule-guided solution with a 5% redispatch allowance reduced the pooled quarter-hour border-flow error from 1,032.6 MW to 996.5 MW against 384 observations. The published commercial schedule had a 463.1 MW error. Both physical runs respected modeled branch limits. European absolute redispatch rose from 14.32 GWh to 15.03 GWh, and the same eight intervals had modeled load shortfalls in Ireland. The comparison remains a development result for a single day.

The eight affected quarters were 19:00 through 20:45 UTC. In those quarters the standard case had 80.33 MWh of modeled unserved energy. The supplemental Greenlink topology case served all modeled load with no post-redispatch overloads. The supplemental link dispatched at its assumed 500 MW limit. This test assumes nominal availability and compares modeled headroom under the two topologies. [Greenlink technical details](https://greenlink.ie/greenlink-interconnector/)

```powershell
$grid = @('swiss-grid-replay', '--replay-dir', 'outputs/europe-march-19-22-2026', '--schedules', 'data/raw/swissgrid/Grenzfluesse-2026.csv', '--metered', 'data/raw/swissgrid/EnergieUebersichtCH-2026.xlsx', '--resolution', '15', '--network-scope', 'europe', '--workers', '4')
python -m euroenergy replay --start 2026-03-19T00:00Z --end 2026-03-23T00:00Z --output outputs/europe-march-19-22-2026
python -m euroenergy @grid --start 2026-03-19T00:00Z --end 2026-03-20T00:00Z --output outputs/pilot/swiss-qh-guidance-base
python -m euroenergy @grid --start 2026-03-19T00:00Z --end 2026-03-20T00:00Z --anchor-swiss-schedules --anchor-redispatch-allowance-pct 5 --output outputs/pilot/swiss-qh-guidance
python -m euroenergy swiss-grid-compare --unanchored-europe outputs/pilot/swiss-qh-guidance-base --europe outputs/pilot/swiss-qh-guidance --output outputs/pilot/swiss-qh-guidance-comparison
python -m euroenergy @grid --hvdc-links data/greenlink-hvdc.csv --start 2026-03-19T19:00Z --end 2026-03-19T21:00Z --output outputs/pilot/swiss-qh-greenlink
```

The same schedule guidance and 5% redispatch allowance were tested on 27 March 2026 across 384 Swissgrid observations. Post-redispatch border-flow MAE fell from 942.9 MW to 881.4 MW, an improvement of 6.5%. All four borders improved. Commercial schedules alone averaged 647.1 MW. The error on total Swiss net exchange was 39.9 MW for the standard run, 40.3 MW for the guided run and 41.5 MW for the commercial schedules. European absolute redispatch rose from 33.57 GWh to 35.25 GWh. Both physical runs served all modeled load with zero post-redispatch overloads and maximum nodal imbalance below 0.00004 MW. The paired scorecard reports results by border in `outputs/pilot/swiss-qh-guidance-comparison-march-27/`. Schedule guidance is an optional grid setting.

```powershell
$grid = @('swiss-grid-replay', '--replay-dir', 'outputs/europe-march-2026', '--schedules', 'data/raw/swissgrid/Grenzfluesse-2026.csv', '--metered', 'data/raw/swissgrid/EnergieUebersichtCH-2026.xlsx', '--resolution', '15', '--network-scope', 'europe', '--workers', '8', '--start', '2026-03-27T00:00Z', '--end', '2026-03-28T00:00Z')
python -m euroenergy @grid --output outputs/pilot/swiss-qh-base-march-27
python -m euroenergy @grid --anchor-swiss-schedules --anchor-redispatch-allowance-pct 5 --output outputs/pilot/swiss-qh-guidance-march-27
python -m euroenergy swiss-grid-compare --unanchored-europe outputs/pilot/swiss-qh-base-march-27 --europe outputs/pilot/swiss-qh-guidance-march-27 --output outputs/pilot/swiss-qh-guidance-comparison-march-27
```

Extending the replay to 31 March requires cached market prices, demand, and generation for that day. The wider cache for 16 March to 6 April UTC contains empty source directories. The 27 March comparison used the earlier complete replay.

On 20 March, the same 5% redispatch allowance reduced the pooled border-flow error by 11.1% over 384 Swissgrid observations. The published commercial schedule had the lowest error at each border. Both runs respected modeled line limits after redispatch. Both runs left about 111.22 MWh of modeled demand unserved in Ireland across 14 quarter-hours, leaving 328 border observations for the comparison without grid diagnostics.

| 20 March flow MAE (MW) | Published commercial schedule | Nodal after redispatch | Schedule-guided nodal after redispatch |
| --- | ---: | ---: | ---: |
| Switzerland–Austria | 431.9 | 835.3 | 730.2 |
| Switzerland–Germany | 446.4 | 1,270.9 | 1,149.4 |
| Switzerland–France | 622.6 | 1,269.2 | 1,239.3 |
| Switzerland–Italy | 532.4 | 1,018.9 | 787.8 |
| Four borders pooled | 508.4 | 1,098.6 | 976.7 |
| Four borders pooled, without diagnostics | 482.6 | 1,085.8 | 986.1 |

```powershell
$march_grid = @('swiss-grid-replay', '--replay-dir', 'outputs/europe-march-19-22-2026', '--schedules', 'data/raw/swissgrid/Grenzfluesse-2026.csv', '--metered', 'data/raw/swissgrid/EnergieUebersichtCH-2026.xlsx', '--resolution', '15', '--network-scope', 'europe', '--workers', '6')
python -m euroenergy @march_grid --start 2026-03-20T00:00Z --end 2026-03-21T00:00Z --output outputs/pilot/swiss-qh-base-march-20
python -m euroenergy @march_grid --start 2026-03-20T00:00Z --end 2026-03-21T00:00Z --anchor-swiss-schedules --anchor-redispatch-allowance-pct 5 --output outputs/pilot/swiss-qh-guided-march-20
python -m euroenergy swiss-grid-compare --unanchored-europe outputs/pilot/swiss-qh-base-march-20 --europe outputs/pilot/swiss-qh-guided-march-20 --output outputs/pilot/swiss-qh-guidance-comparison-march-20
```

Replaying the 14 affected quarter-hours with the supplemental Greenlink topology reduced the modeled unserved energy from 111.22 MWh to zero. There were zero post-redispatch line overloads and the maximum nodal residual was 0.0000032 MW. The test assumes the same nominal 500 MW available capacity as the 19 March experiment. Metered link flows and availability are needed to validate the dispatch of the link itself.

```powershell
python -m euroenergy @march_grid --start 2026-03-20T17:30Z --end 2026-03-20T21:00Z --hvdc-links data/greenlink-hvdc.csv --output outputs/pilot/swiss-qh-greenlink-march-20-scarcity
```

On 21–22 March, the base topology and the nominal Greenlink case each matched 768 Swiss border measurements. The published commercial schedule had a pooled error of 708.0 MW. The modeled error after redispatch was 969.7 MW for the base and 970.7 MW with Greenlink. The nominal link brought modeled Irish unserved demand from 61.08 MWh to zero, with identical zero post-redispatch line overloads in both cases. Maximum nodal balance residual was below 0.00008 MW for both. The result isolates a topology assumption and leaves Swiss border-flow calibration open.

EirGrid subsequently supplied all 384 Greenlink quarters from 19 to 22 March 2026 UTC. The dashboard identifies Pembroke as the measurement point and assigns positive values to transfers into Ireland. The 214 quarters covered by the three existing nodal runs all matched. The modeled direction agreed with the meter in every quarter, and post-redispatch flow had 115.48 MW MAE. In the 22 scarcity quarters on 19–20 March, the model imported 500 MW throughout and the meter averaged 518.77 MW. The two full days on 21–22 March accounted for 192 matched quarters and 126.56 MW MAE. See `greenlink-metered/greenlink-metered-comparison.json` and the source receipt under `data/raw/eirgrid/greenlink/`. [EirGrid interconnection dashboard](https://www.smartgriddashboard.com/kWh/interconnection/?datefrom=19-Mar-2026&dateto=22-Mar-2026&duration=custom)

The SEMOpx `EA-010`, `EA-011` and `EA-012` reports cover the same intervals with both Greenlink directions. These reports give 513 MW of published NTC from Great Britain to Ireland and 504 MW in reverse throughout the replayed intervals. On the 107 common native half-hours, the modeled flow had 114.69 MW MAE against Pembroke, the IDA1 commercial schedule had 7.25 MW MAE, and the latest reported cumulative schedule had 6.98 MW MAE. The latter uses IDA2 when that auction covers the interval. It exceeds the model's nominal 500 MW import rating for 101 matched half-hours. The published scheduling basis and the nominal lossless model rating differ. The exact metered power at the Irish receiving end is still required for a measured loss comparison. See `greenlink-metered/greenlink-commercial-comparison.json` and the SEMOpx reports and acquisition receipts under `data/raw/eirgrid/greenlink/`. [SEMOpx Greenlink report specification](https://www.semopx.com/node/1789) · [Greenlink nominal capacity](https://greenlink.ie/greenlink-interconnector/)

A lossless nodal replay applied those independently published setpoints to the 214 quarters under the observed directional NTC. The solve met every setpoint with zero modeled overloads, unserved energy or artificial balancing. Pembroke error was 7.91 MW at the quarter-hour resolution. The setpoints were inputs to this physical replay. Raising the free case's envelope from 500 to 513 MW left the eight largest original errors unchanged. European absolute redispatch stayed at 37.28 GWh and Swiss border-flow MAE moved from 976.74 to 979.80 MW across 856 measurements. See `greenlink-metered/greenlink-schedule-conditioned-nodal.json`.

For the Irish side, the SEMO `BM-086` Daily Meter Data index and dynamic query for unit `I_ROIGRLK` returned HTTP 200 with zero records for 19–22 March 2026. A 2 December 2026 control query returned 96 records, and the earliest BM-086 date listed by the static archive was 5 October 2026. The March Irish-side power series remains unavailable through these endpoints. See `data/raw/eirgrid/greenlink/semo-bm086-meter-access-receipt.json` and `semo-bm086-dynamic-receipt.json`. [SEMO report API](https://www.sem-o.com/sites/semo/files/documents/general-publications/SEMO-Website-Report-API.pdf#page=4) · [Daily Meter Data publication](https://www.sem-o.com/market-messages/daily-meter-data-average-outturn-availability-publications)

```powershell
python -m euroenergy @march_grid --start 2026-03-21T00:00Z --end 2026-03-23T00:00Z --output outputs/pilot/swiss-qh-base-march-21-22
python -m euroenergy @march_grid --start 2026-03-21T00:00Z --end 2026-03-23T00:00Z --hvdc-links data/greenlink-hvdc.csv --output outputs/pilot/swiss-qh-greenlink-march-21-22
```

### NordLink metered flow check

For 23–24 March 2026 UTC, SMARD published 192 native quarter-hours in each Germany–Norway physical flow direction. ENTSO-E `A11/A66` for DE-LU–NO2 covered the same quarters. Net export from Germany is positive. The series agreed within 0.02 MW after converting the SMARD quarter-hour energy to MW. The ENTSO-E `A09/A01` day-ahead schedule had 81.60 MW MAE against the physical meter, and the archived commercial exchange had 10.18 MW MAE. These schedules represent different stages of market operation. The original source receipts are in `data/raw/smard/nordlink-march-2026/` and `data/raw/entsoe/nordlink-march-2026/`. [SMARD measured flow definitions](https://www.smard.de/en/update-more-exact-data-on-the-cross-border-physical-flow-for-electricity-205572) · [ENTSO-E zone identifiers](https://transparencyplatform.zendesk.com/hc/en-us/articles/15885757676308-Area-List-with-Energy-Identification-Code-EIC)

The archived nodal snapshot at 12:00 UTC on 23 March gave 1,400 MW toward Norway with and without thermal enforcement. The same quarter showed 324.53 MW at the ENTSO-E meter and a 320 MW day-ahead schedule. Statnett specifies 1,400 MW for the cable between Wilster and Tonstad. This snapshot records a model discrepancy on an existing border. See `nordlink-march/archived-nodal-snapshot-audit.json` and `nordlink-march/meter-and-schedule-benchmarks.json`. [Statnett NordLink specifications](https://www.statnett.no/en/The-power-system/interconnectors/)

## Example application

For 1–7 July 2035 in the illustration, solar delivered 1,428 MWh. The baseline market value was 78,540 EUR at a capture price of 55.00 EUR/MWh. With the lower-wind, lower-inflow variant, simulated merchant value rose to 81,725 EUR and the capture price to 57.23 EUR/MWh. At a hypothetical fixed strike of 60 EUR/MWh, the same generation would settle for 85,680 EUR in each case for a simple pay-as-produced financial contract. Fees, imbalance, curtailment allocation and contract exceptions are outside this calculation.

Run the same seven-day interval with `--variant low_wind_dry`, `--variant more_solar`, `--variant more_storage`, or both of the latter two. Match the solar offer in `generation.csv.gz` to the INLAND price in `prices.csv.gz` by `utc_start`. Sum solar generation multiplied by the zonal price and 0.25 hours to get merchant value. Divide by the dispatched solar MWh for capture price. The local calculation is exported in `outputs/pilot/illustrative-ppa.csv`. More storage doubled battery discharge in the combined solar and storage run. The offer setting the solar capture price stayed the same in that particular simulated week.

A full 2050 local delivery year repeats the controlled comparison over 35,040 quarter-hours. Each case starts with the same empty battery and reservoir. The solar case raises available solar output by 60%. The storage case doubles the battery's power and energy limits.

| 2050 case | Solar output (MWh) | Battery discharge (MWh) | Solar capture price (EUR/MWh) | Solar merchant value (EUR) | 60 EUR/MWh fixed value (EUR) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Baseline | 68,598.0 | 11,880.75 | 55.00 | 3,772,890 | 4,115,880 |
| More solar | 109,756.8 | 11,880.75 | 55.00 | 6,036,624 | 6,585,408 |
| More storage | 68,598.0 | 23,761.50 | 55.00 | 3,772,890 | 4,115,880 |
| More solar and storage | 109,756.8 | 23,761.50 | 55.00 | 6,036,624 | 6,585,408 |

These runs used all available solar generation. Additional storage doubled discharge and left the modeled solar capture price unchanged. The added solar and storage cases show zero price interaction at every tested quarter-hour. The values describe zonal solar and battery output under the illustrative assumptions. The fixed strike applies only to dispatched solar energy.

```powershell
$ppa = @('scenario', '--inputs', 'data/illustrative-scenario.json', '--start', '2049-12-31T23:00Z', '--end', '2050-12-31T23:00Z', '--compact')
python -m euroenergy @ppa --output outputs/pilot/illustrative-ppa-2050/base
python -m euroenergy @ppa --variant more_solar --output outputs/pilot/illustrative-ppa-2050/solar
python -m euroenergy @ppa --variant more_storage --output outputs/pilot/illustrative-ppa-2050/storage
python -m euroenergy @ppa --variant more_solar --variant more_storage --output outputs/pilot/illustrative-ppa-2050/solar-storage
```

The paired calculation is in `outputs/pilot/illustrative-ppa-2050/ppa_comparison.csv` and `price_interaction.csv`. To reproduce the calculation with CSV, extract each scenario for the same delivery window with `scenario-export`. Battery discharge is the sum of the battery discharge MW times 0.25 hours. For each quarter-hour, subtract the price differences of the two single changes from the price difference of the combined case.

### Italy–Montenegro historical schedule check

The 600 MW export used at the future scenario's peak shortfall comes from the commercial exchange observed at 20:00 UTC on 25 March 2026. The Italy and Montenegro Energy-Charts reports agree across all 1,344 quarter-hours from 16 to 30 March UTC, after converting GW to MW, aligning signs, and holding the hourly Montenegro values within their delivery hour. Both extracts come from the same provider. In the 23 to 30 March replay, all 672 fixed schedules match those observations exactly. [Energy-Charts API](https://www.energy-charts.info/api.html?c=DE&l=en)

| Delivery window in UTC, end exclusive | Quarters with Montenegro exports | Quarters at 600 MW | Energy scheduled from Montenegro to Italy |
| --- | ---: | ---: | ---: |
| 16 to 23 March 2026 | 584 of 672 | 172 | 63.065 GWh |
| 23 to 30 March 2026 | 596 of 672 | 260 | 83.430 GWh |

The replay's 600 MW capacity proxy is the maximum absolute exchange observed during the first week. Terna's prospectus also lists 600 MW nominal net transmission capacity. Certification for individual delivery intervals still requires the dated auction and operator records. The official auction border uses Italy Centre-South and Montenegro. For 23 March 00:00 UTC through 30 March 00:00 UTC, the missing files are ENTSO-E day-ahead scheduled commercial exchanges (A09, contract A01) and JAO explicit daily offered and allocated capacity, both directions. ENTSO-E and JAO hosts failed name resolution from the workspace. The audit records missing directional responses and computes net day-ahead exchange only when both published directions are present. [Terna prospectus](https://download.terna.it/terna/Terna_EMTN_2024_Update_Base_Prospectus_%28FINAL%29_8dc8a0b1d1c9e0f.pdf#page=167) · [ENTSO-E schedules](https://transparencyplatform.zendesk.com/hc/en-us/articles/16583853635092-Scheduled-Commercial-Exchanges-12-1-F) · [JAO daily allocation rules](https://www.jao.eu/sites/default/files/2025-11/1763033693650me-it-rules-for-explicit-daily-capacity-allocation-serviced-by-jao_final_2026_with-disclaimer_public.pdf) · [JAO auction exports](https://new-prod.jao.eu/auctions/export)

```powershell
python -m euroenergy montenegro-schedule-audit --replay-dir outputs/europe-march-2026 --market-data data/market/2026-03-16T0000Z_2026-03-30T0000Z --official-cache data/raw/entsoe/montenegro-schedules --output outputs/pilot/italy-montenegro-schedules
```

The command writes `summary.json` with source hashes, coverage and paired errors, and `schedule_quarters.csv` with the interval values. Add `--fetch-official` to attempt the ENTSO-E requests with `ENTSOE_API_KEY` from the environment, or supply the two original XML files under `data/raw/entsoe/montenegro-schedules/20260323T0000Z_20260330T0000Z/` as `IT-CSUD-to-ME.xml` and `ME-to-IT-CSUD.xml`.

A metered-flow comparison for the same dates can use Terna's Physical Foreign Flow API, whose documented response includes Montenegro. The March metered series is still needed to check the modeled physical dispatch on this link. [Terna Physical Foreign Flow API](https://developer.terna.it/docs/read/apis_catalog/transmission/Physical_Foreign_Flow)

### Dated Italy-Montenegro physical ratings

The source topology has 1,200 MW on the MON.ITA cable and on both terminal converters. Montenegro's National Energy and Climate Plan identifies 600 MW in operation and 1,200 MW after the second pole. Terna's March 2025 report provides a conditional earliest completion estimate of 2030 to 2032 for the second pole. The March 2026 replay uses 600 MW as a nominal operating rating for all three components, with a validity window from 16 to 30 March UTC. Quarter-hour operational availability still needs the operator records. [Montenegro energy plan](https://www.energy-community.org/dam/jcr%3Ad02417a9-03e2-4764-ab58-38763ca800d0/NECP%20Montenegro%20FINAL%20ENG.2025-12-18-11-03-04.pdf#page=100) · [Terna second-pole study](https://www.arera.it/fileadmin/allegati/operatori/pds/25/Report_sui_progetti__Nuovo_HVDC_Italia-Grecia__e__Secondo_Polo_dell_Interconnessione_Italia-Montenegro.pdf#page=20)

| Delivery quarter (UTC) | Commercial schedule (MW) | Nodal flow with source ratings (MW) | Nodal flow with 600 MW ratings (MW) | Absolute difference from schedule after rating adjustment (MW) |
| --- | ---: | ---: | ---: | ---: |
| 23 March 12:00 | −579 | −1,200 | −600 | 21 |
| 23 March 18:00 | +276 | +1,200 | +600 | 324 |
| 25 March 20:00 | −600 | −1,200 | −600 | 0 |

Positive flow is from Italy to Montenegro. The nodal flows shown are after redispatch. All six solutions had zero remaining modeled overloads, zero additional nodal shortfall and a maximum nodal imbalance below 0.000001 MW. The paired market exports are byte-for-byte identical for prices, generation, and schedules across all 672 replay quarters. The 324 MW difference in the second row measures the gap to the commercial schedule. The solver can vary the cable's setpoint to minimize system redispatch. Metered flows are needed to determine physical accuracy.

```powershell
$windows = @{
    '23mar' = '2026-03-23T12:00Z'
    '23mar-reverse' = '2026-03-23T18:00Z'
    '25mar' = '2026-03-25T20:00Z'
}
foreach ($tag in $windows.Keys) {
    python -m euroenergy replay --grid-interval $windows[$tag] --output "outputs/pilot/monita-$tag-source-ratings"
    python -m euroenergy replay --grid-interval $windows[$tag] --hvdc-ratings data/monita-hvdc-ratings-march-2026.csv --output "outputs/pilot/monita-$tag-600mw"
}
```

The six `grid_borders.csv` exports contain the `IT--ME` rows and `outputs/pilot/monita-hvdc-rating-comparison.csv` contains the paired results. The `replay`, `forecast-grid-check` and `scenario-grid-check` commands accept `--hvdc-ratings`. Each CSV row specifies the branch ID, MW rating, UTC validity dates, and source. The complete checked window must fit the supplied validity records. The physical report retains the original ratings and the rating file hash. A two-quarter chronological scenario replay on 25 March also applied the same ratings and cleared all modeled overloads with zero additional nodal shortfall. Its inputs and results are under `outputs/pilot/` with the prefix `monita-march-scenario`.

### Italy-Montenegro schedule feasibility

`hvdc-grid-replay` uses one archived market dispatch per quarter. The two physical solves use the same injections, available redispatch, grid and ratings. The first minimizes redispatch and can choose the cable flow. The second fixes the cable flow to the market schedule and minimizes redispatch under that constraint. The command maps the market's directional convention to the physical link terminals and requires a single HVDC branch crossing the border. A target above the selected rating is reported as `above_rating` and the fixed-flow case is skipped. `additional_shortfall` flags increased nodal load shedding or artificial power balance relative to the free case. The results describe feasibility for the modeled grid and dispatch. Physical dispatch accuracy still requires metered flows.

| Delivery window in UTC | Quarters | Mean absolute gap to schedule with free flow (MW) | Mean absolute gap with fixed flow (MW) | Additional upward redispatch (MWh) |
| --- | ---: | ---: | ---: | ---: |
| 23 March, full UTC day | 96 | 157.48 | 0 | 181.42 |
| 25 March, 20:00-21:00, 600 MW export | 4 | 0 | 0 | 0 |
| 29 March, 07:00-08:00, zero schedule | 4 | 600 | 0 | 28.85 |

All 104 quarter-hours matched the archived commercial schedule at the 600 MW rating, with zero nodal load shedding, artificial balance or modeled overloads. The grid balance residual stayed below 0.0001 MW. For 23 March, upward redispatch rose from 21,390.30 to 21,571.72 MWh across the European grid, an increase of 0.85%. Downward redispatch rose by the same amount within the solver tolerance.

```powershell
$env:OMP_NUM_THREADS = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$monita = @('hvdc-grid-replay', '--replay-dir', 'outputs/europe-march-2026', '--grid-dir', 'data/grid', '--branch', 'relation/8185767-500-DC', '--hvdc-ratings', 'data/monita-hvdc-ratings-march-2026.csv')
python -m euroenergy @monita --start 2026-03-23T00:00Z --end 2026-03-24T00:00Z --workers 8 --output outputs/pilot/monita-setpoint-23mar
python -m euroenergy @monita --start 2026-03-25T20:00Z --end 2026-03-25T21:00Z --workers 2 --output outputs/pilot/monita-setpoint-25mar-peak
python -m euroenergy @monita --start 2026-03-29T07:00Z --end 2026-03-29T08:00Z --workers 2 --output outputs/pilot/monita-setpoint-29mar-zero
```

Each output folder includes `hvdc_grid_quarters.csv` and `summary.json`. The exports use positive MW for flows from Italy to Montenegro and include the archive's schedule provenance, diagnostics, nodal balance and thermal checks. Compare up and down redispatch as two sides of the same exchange of generation. An increase of 10 MWh upward and 10 MWh downward means 10 MWh of generation was moved.

### Italy-Montenegro full-week headroom sensitivity

The paired run fixes the scheduled cable flow in both cases. In the stress case, `--headroom-area ME --headroom-fraction 0` prevents Montenegro's generation from increasing above the dispatch already scheduled in the market replay. The other market areas retain their modeled upward redispatch limits. A baseline optimum is reused when its generator increases already meet the stress limits. The cases use a 600 MW cable and converter rating and the same archived market dispatch. The test measures dependence on spare generation in Montenegro under this particular dispatch and grid.

Both cases matched the archived exchange in all **672 quarter-hours** from 23 to 30 March UTC. They required **133.12 GWh** of upward redispatch each across the modeled European grid. The nominal optimum used zero upward redispatch in Montenegro throughout the week, so removing its spare generation added zero redispatch. Both runs showed zero additional nodal load shedding, zero artificial power and zero thermal violations. The largest nodal balance residual was 0.000057 MW. The archive flags 10 market diagnostic quarters. The nodal results in those quarters apply to the load already served in the archived market solution.

```powershell
$env:OMP_NUM_THREADS = '1'
$env:OPENBLAS_NUM_THREADS = '1'
python -m euroenergy hvdc-grid-replay --replay-dir outputs/europe-march-2026 --grid-dir data/grid --branch relation/8185767-500-DC --start 2026-03-23T00:00Z --end 2026-03-30T00:00Z --hvdc-ratings data/monita-hvdc-ratings-march-2026.csv --headroom-area ME --headroom-fraction 0 --workers 12 --output outputs/pilot/monita-headroom-week
```

The quarter-hour output records the modeled headroom, how much upward redispatch was used in Montenegro, system redispatch, artificial power, load shedding and thermal violations. In this run `fixed` refers to the nominal case with the schedule imposed and `stress` refers to the case with reduced headroom.

## Release status

All 83 tests passed after adding the DE-LU clearing-proxy comparison. The real-data price-driver replay, metered Swiss grid checks, continuous illustrative chronology, forecasting cutoff checks, forecast-to-grid integration, and Italy-Montenegro historical schedule audit are reproducible locally. The latest DE-LU preflight still found the auction calendar and verified observed price revisions missing from the workspace. The April-May holdout remains unscored and the 25 EUR/MWh target remains open. A calibrated European scenario requires dated capacity, demand, grid, commodity, weather, and hydro inputs.

### 4 December 2026 verification

New evidence is under `outputs/pilot/verification-2026-12-04/`. The preflight confirmed 12,476 evaluation intervals and stopped at the missing verified auction calendar and observed price revisions. The 13 April–10 May holdout remains sealed. A repeat of the price-driver study matched the previous summary and all five CSV exports byte for byte. The dated illustrative European run likewise reproduced its compact archive and index byte for byte across 844,224 quarters.

#### DE-LU source access

- **Day-ahead price revisions, 25 December 2025–10 May 2026.** The ENTSO-E `EnergyPrices_12.1.D_r3.1` extracts are available locally. Their recorded update times leave gaps in both benchmarks at the forecast cutoffs. A REST A44 sample for 18 March 2026 returned HTTP 200 with a December response creation time and no original publication history. The provider documents the REST update-window parameters for outage products and places original value histories behind registered-user access. Original release copies or authenticated price value histories that cover the missing quarters still need to be acquired. [Price extract schema](https://transparencyplatform.zendesk.com/hc/en-us/articles/47308268140689-EnergyPrices-12-1-D-r3-1) · [REST query windows](https://transparencyplatform.zendesk.com/hc/en-us/articles/12783280128404-Request-Parameters-Time-Interval) · [Value history](https://transparencyplatform.zendesk.com/hc/en-us/articles/33729752039441-Value-details-and-value-history)
- **SDAC gate, demand and renewable inputs, 1 January–10 May 2026.** The daily gate calendar with exception evidence is still missing. The local ENTSO-E load history lacked 1,148 intervals with an evolution strictly before the standard pilot cutoff. The renewable CSV shares the update time for three products, so it leaves the original day-ahead forecast timestamps unresolved. The NOAA 00 UTC GFS archive responded for the 24-hour forecast index from the 16 March initialization and reported an object modification time of 03:40 UTC. Forecast field availability and coverage for the full date range still require verification. [Renewable extract schema](https://transparencyplatform.zendesk.com/hc/en-us/articles/36495298181649-GenerationForecastsForWindAndSolar-14-1-D-r3) · [NOAA GFS archive](https://registry.opendata.aws/noaa-gfs-bdp-pds/)
- **SDAC operational reports, auctions for 1 January–10 May 2026 delivery.** The NEMO Committee publishes a redacted `ANDOA_NOR_08` procedure that describes how coupling operators share each auction's process timings. The dated Daily Operational Reports were unavailable from the public SDAC index. ACER identifies the timestamp of the NEMO's Global Preliminary Solution publication as the initial result time for transaction reporting. The public procedure offers a way to identify the relevant records, and the original DE-LU result files and dated publication evidence for 25 December 2025–10 May 2026 delivery still require operator access. [NEMO daily report procedure](https://www.nemo-committee.eu/assets/files/sidc/ANDOA_NOR_08-Daily%20Report%20and%20Euphemia%20Session%20Dump_redacted.pdf#page=3) · [ACER result timestamp guidance](https://acer.europa.eu/question-2129-data-field-30)
- **DE-LU unit availability and costs, 1 January–10 May 2026.** ENTSO-E REST A95/B11 responded for the requested 1 January, 16 March and 10 May implementation dates. The 16 March response contains 160 generation-unit identifiers, of which 111 match the 114 distinct outage asset identifiers selected on development dates. The XML was generated in December and specifies effective dates without original row publication or revision timestamps. A historical snapshot of `ProductionAndGenerationUnits_r3.1` or equivalent original revision evidence remains necessary. The File Library guide requires an account bearer token distinct from the REST token used for A95. The dated pre-auction gas, coal, and carbon inputs also remain missing. [ENTSO-E generation master data](https://transparencyplatform.zendesk.com/hc/en-us/articles/16967421232020-Production-and-Generation-Units) · [File Library guide](https://transparencyplatform.zendesk.com/hc/en-us/articles/35960137882129-File-Library-Guide)
- **Core day-ahead coupling, 1 January–10 May 2026.** JAO Core monitoring returned 130 delivery days with `Received` status for Final Computation, Final Bilateral Exchange Restrictions and Reference Net Position. For 11 March delivery the Final Computation monitoring record was last modified on 11 March at 09:09 Berlin time, after the forecast cutoff on 10 March. A point query returned the domain for the existing 19 March sample quarter. The daily monitor establishes receipt status. Preflight still needs full row-level domains, matched net positions and vintage evidence linking their contents to the cutoff. The raw monitoring response is in `data/raw/jao/core-metadata/`. [JAO monitoring handbook](https://www.jao.eu/sites/default/files/2022-06/CORE%20-%20Publication%20Tool%20for%20DA%20CCM%20Publication%20Handbook%201.7.pdf#page=25)

JAO identifies 11 March 2026 as the first delivery day with Swissgrid included in the Core day-ahead capacity calculation. The Core long-term allocation inclusion rules applied during the pilot window. JAO scheduled their removal for 10 December 2026 delivery. These dates govern the historical domain comparison. [Swissgrid consideration](https://www.jao.eu/news/confirmation-core-ch-consideration-go-live) · [LTA inclusion removal](https://www.jao.eu/news/go-live-date-removal-lta-inclusion-core-day-ahead)

The 17 March 2026 Core Consultative Group minutes identify the Swiss PTDF column as a transparency publication. The importer records CH in the source coverage and omits it from the exported clearing coordinates. The 19 March delivery sample at 00:00 local contains 104 active constraints and 14 clearing hubs. The matching JAO post-coupling positions cover those 14 hubs and sum to zero within rounding, with an alpha factor of one for that quarter. The largest calculated RAM excess was 0.0081 MW, within the 1 MW audit tolerance. The post-coupling records were used to validate the March development domain. See `jao-clearing-hubs-development-quarter/`. [Core consultation minutes](https://eepublicdownloads.blob.core.windows.net/public-cdn-container/clean-documents/Network%20codes%20documents/Implementation/ccr/2026/20260317_Core_CE_CG_IN_STK_Forum_Final_Minutes_of_Meeting.pdf#page=5)

JAO `lta` returned all 3,119 hourly records from `2025-12-31T23:00Z` through `2026-05-10T22:00Z` exclusive. For the same range, `referenceNetPosition` returned 1,536 hourly records, then HTTP 429 stopped coverage from `2026-03-01T23:00Z`. `allocationConstraint` returned 8,064 quarter-hours, with 23 two-day batches missing after HTTP 429 or read timeouts. The exact missing intervals and successful payload hashes are in `data/raw/jao/core-metadata/by-delivery-window/archive-audit.json`. March development-only `netPos` and `alphaFactor` bulk queries for 23–30 March UTC timed out. A 19 March delivery sample returned 2,589 presolved Final Computation rows for all 24 native hours. The full-domain bulk requests timed out, including the 23 March day and the first two delivery days of January. JAO's rows omit a release or revision timestamp, so a present-day API copy still requires dated provenance before use in a forecast cutoff. The Core Consultative Group documented that day-ahead capacity calculation remained hourly when trading moved to 15-minute intervals. [JAO Core publication handbook](https://publicationtool.jao.eu/PublicationHandbook/Core_PublicationTool_Handbook_v2.2.pdf) · [Core consultation minutes on resolution](https://www.entsoe.eu/documents/nc/Implementation/ccr/2025/20250311_Core_and_CE_CG_Minutes_of_Meeting_Fv.pdf#page=4)

#### DE-LU weather and price-sequence experiments

The original NOAA GFS `00Z` run provides three coarse weather features from archived GRIB fields: mean temperature, mean capped cubed wind speed at 100 m, and mean downward shortwave radiation at nine grid points. The export validates the GRIB reference and valid times, verifies the content hash of each byte range, and conservatively uses the latest S3 object modification timestamp among the fields required for each delivery day. All 9,788 feature quarters in training and development and all 2,688 feature quarters in the acceptance window had eligible fields by the standard 11:00 Berlin cutoff. April–May work in this step covered predictors only. [NOAA GFS archive](https://registry.opendata.aws/noaa-gfs-bdp-pds/)

On 25 December–12 April prices, native day-ahead sequence 1 matched all 10,556 records paired with SMARD, including duplicate revisions. Sequence 2 matched seven records. Neither January nor February had sequence-1 values with update timestamps eligible for the previous-day benchmark. The sequence check identifies the auction carried in this archive and leaves publication time and revision coverage unresolved. SMARD also documented a temporary interruption of its ENTSO-E wholesale price feed in early March. [ENTSO-E price extract schema](https://transparencyplatform.zendesk.com/hc/en-us/articles/47308268140689-EnergyPrices-12-1-D-r3-1) · [SMARD reporting interruption](https://www.smard.de/en/update-smard-data-gaps-219614)

For the 1 January–10 May 2026 DE-LU gate calendar, the NEMO Committee's public Market Coupling Steering Committee minutes from January through June and the SDAC fallback manual provide procedural context. The published minutes redact operational sections and lack a daily DE-LU record of actual gate closures and exceptions. The pilot still needs a dated operations archive for the auction calendar. [Steering committee minutes](https://www.nemo-committee.eu/mcsc) · [SDAC fallback manual](https://www.nemo-committee.eu/assets/files/sdac-fallback-manual-v12-and-v13.pdf)

The public Nord Pool operational-message archive provides a dated exception. Six monthly responses from December 2025 through May 2026 matched the exchange's published counts for all 130 notices. The audit retained 61 related headers from 24 December 2025 to 9 May 2026. Nord Pool and CROPEX announced a gate postponement to 12:20 Central European local time on 27 April for 28 April delivery. The Nord Pool notice was posted at 09:45 UTC, and its later notice identifies the delivery date. The SDAC fallback manual specifies local CET/CEST. These records establish the announced exception and some publication delays, while regular sessions and the exact auction-price revisions still require dated records. The response and notice receipts are in `data/raw/nordpool/operational-messages/publication-timeline-audit.json`. [Nord Pool archive](https://www.nordpoolgroup.com/en/trading/Operational-Message-List/) · [Nord Pool gate notice](https://www.nordpoolgroup.com/en/trading/Operational-Message-List/2026/04/day-ahead-postponement-of-orderbook-gct-20260427094500/) · [CROPEX gate notice](https://www.cropex.hr/en/market-updates/day-ahead-postponement-of-orderbook-gct-5.html)

HUPX corroborates the 27 April gate exception and identifies Nord Pool as the affected NEMO. The HUPX Operational Market Messages archive returned 32 day-ahead XML notices for trading dates from 31 December 2025 through 9 May 2026, including the gate extension, 18 publication delays and 11 final-results announcements. The messages document incident timing and state whether results were published. The complete DE-LU gate log and original 15-minute price releases for the corresponding delivery dates remain unavailable. The XML checksums and publisher clock fields are in `data/raw/hupx/omm-gate-audit/dam-metadata-receipt.json`. [HUPX archived gate notice](https://hupx.hu/sites/default/files/omm_data/OMMessage_HU_20260427115728.xml)

For the 16 March–12 April 2026 DE-LU development outage joins, the 4 December ENTSO-E international EIC list contains all three identifiers omitted by the A95 snapshot. The BDEW single-code endpoint returned HTTP 401 for all three and requires an OAuth account. The public EIC list confirms the identifiers as of December. It supplies neither historical capacity nor the release times of register revisions. See `de-lu-registry-missing-id-cross-check.json`. [ENTSO-E EIC registry](https://www.entsoe.eu/data/energy-identification-codes-eic/) · [BDEW service specification](https://bdew-codes.de/Content/Files/Webservice/2025-11-18_Schnittstellenbeschreibung_v1.3.pdf#page=5)

On the common 1,824 development quarters, the sequence-1 fixed-fit ridge fell from 40.10 to 29.62 EUR/MWh MAE with GFS features. Daily refits using only labels available at each modeled cutoff scored 25.79 EUR/MWh with weather-enhanced ridge and 23.95 EUR/MWh with weather-enhanced histogram gradient boosting. Previous-day and previous-week persistence scored 47.55 and 58.45 EUR/MWh. The daily refit experiment adds observations inside development and the acceptance protocol prescribes a pre-holdout refit. The data preflight still fails and there is no acceptance MAE.

An unauthenticated 19 March DE/LU sample request to the Nord Pool day-ahead `Prices/ByAreas` API, the Nord Pool data portal and the Electricity Maps price history API all returned HTTP 401. These products are candidates for the missing 25 December 2025–10 May 2026 series. A successful response must still demonstrate that the exact original price and revision was available at the cutoff. [Nord Pool data products](https://www.nordpoolgroup.com/en/services/power-market-data-services/) · [Electricity Maps API](https://app.electricitymaps.com/docs)

The public EPEX DE-LU SDAC 15-minute results page returned HTTP 403 for the 1 February and 19 March development samples, and for a 3 December control request. The web fetch also could not open either development URL. The EPEX SFTP product describes the auction result files, and access requires credentials unavailable in this workspace. The needed original daily EPEX releases cover 25 December 2025–10 May 2026. [EPEX results query](https://www.epexspot.com/en/market-results?auction=MRC&data_mode=table&delivery_date=2026-03-19&market_area=DE-LU&modality=Auction&product=15&sub_modality=DayAhead) · [EPEX SFTP file specification](https://www.epexspot.com/sites/default/files/download_center_files/EPEXSPOT_SFTP_file_specifications_2025-10a.pdf)

Energinet's `DayAheadPrices` API returned all 96 native German quarters for 19 March 2026. Every quarter matched SMARD DE-LU prices to the cent, with a maximum numeric difference of 0.000007 EUR/MWh. Each record provides delivery time. The metadata's `lastDataUpdate` applies to the dataset as a whole, leaving the publication and revision times of the exact 25 December 2025–10 May 2026 price vintages unresolved. The development sample and receipt are in `data/raw/energinet/de-lu-prices/`. [Energinet DayAheadPrices](https://energidataservice.dk/tso-electricity/DayAheadPrices)

Rebase Grid API supplies `knowledge_time` and a point-in-time query. For DE-LU day-ahead prices from ENTSO-E, the 1 February and 19 March development samples returned zero records as of 10:00 UTC on their delivery days. In the latest available versions, both samples were recorded in November 2026. Rebase documents that its revision history begins on 3 September 2026, after the 25 December 2025–10 May 2026 period needed by the pilot. The receipt and development-only responses are in `data/raw/rebase/vintage-probes/`. [Rebase Grid API revision coverage](https://github.com/rebase-energy/rebase-grid-api#in-numbers)

Voltcast documents DE-LU day-ahead price vintages through `/v1/vintages/DE-LU?series=price`. The API requires a Scale key, and the provider dates the start of revision recording to 17 July 2026. Its historical export gives delivery times, values and sources. That schema provides no original publication or revision times for the required DE-LU deliveries from 25 December 2025 to 10 May 2026. [Voltcast API documentation](https://voltcast.com/docs)

A check of public GitHub commit and tree metadata for the same delivery dates found only partial archival leads. The `german-day-ahead-forecast` project added its merged SMARD Parquet on 5 May 2026 and had nine versions through 9 May. Those commits do not establish original revision coverage for the preceding months. `Epex_scraper`, `germany-energy-data-pipeline`, and `Prognosebuch` were created after the period. The GitHub API returned HTTP 404 for `whipeeer-creator/european-power-prices`. The audit inspected metadata and left the price payloads unopened. See `de-lu-public-snapshot-metadata/` for the commit times and tree results. [Merged SMARD file history](https://github.com/connectashish028/german-day-ahead-forecast/commits/main/smard_merged_15min.parquet)

Voltstack dates its first-read ENTSO-E day-ahead history to 23 September 2026. Montel EQ returned HTTP 401 for a German spot price metadata request. Its documentation distinguishes issued forecasts from ordinary time series and requires an API key. Profiteia lists quarter-hour EPEX market prices and limits standard downloads to up to three months, with no published history start date or revision coverage for the required 25 December 2025–10 May 2026 deliveries. See `de-lu-public-snapshot-metadata/provider-access-audit.json`. [Voltstack history](https://voltstack.energy/insights/point-in-time-history-european-power-gas) · [Montel EQ API](https://app.energyquantified.com/api/docs/) · [Profiteia EPEX prices](https://profiteia.io/en/api/datasets/epex-day-ahead-prices/)

The Internet Archive returned no capture of the exact 19 March SMARD quarter-hour weekly series and no indexed capture of the German day-ahead quarter-hour index from 24 December 2025 to 10 May 2026. The SMARD index still lists the weekly file timestamp. The Wayback prefix request timed out, and the March Common Crawl index returned HTTP 504. The probes only inspected capture metadata and are recorded in `data/raw/smard/vintage-capture-audit/`. [Internet Archive capture index](https://github.com/internetarchive/wayback/blob/master/wayback-cdx-server/README.md)

The EXAA 10:15 auction can deliver a German price signal before the pilot cutoff. The Vienna Stock Exchange documents separate morning and noon SDAC products through its subscription SFTP, with the morning quarter-hour files typically published around 10:35 and around 10:55 on Fridays and before holidays. The ENTSO-E sequence-2 extract contains 9,788 delivery quarters from 1 January through 12 April but supplies no publisher identity for that sequence. After allowing for non-trading days, 1,436 quarters had recorded update times after the preceding open session began and by the pilot cutoff. None were recorded between 10:00 and 11:00 on the preceding open trading day. EXAA's original 2026 delivery files remain outstanding for the historical operating period. [Vienna Stock Exchange file description](https://www.wienerborse.at/uploads/u/cms/files/market-data/file-descriptions/exaa-file-description.pdf) · [EXAA historical market data](https://www.exaa.at/en/marketdata/historical-marketdata/) · [EXAA 2026 calendar](https://www.exaa.at/site/assets/files/1/exaa_handelskalender_2026_en.pdf)

On the 864 development quarters shared by sequence 2, the weather model and both persistence series, sequence 2 scored 22.61 EUR/MWh MAE and the daily-refit weather model scored 21.70 EUR/MWh. An equal-weight average scored 18.76 EUR/MWh on that subset. Using the average when available and the weather prediction elsewhere gave 22.56 EUR/MWh over the original 1,824-quarter comparison, versus 23.95 EUR/MWh for the weather forecast and 47.55 and 58.45 EUR/MWh for persistence. The comparison uses recorded update times and the unverified sequence identity. The holdout remains sealed. See `de-lu-morning-auction-vintage-audit.json` and `de-lu-morning-auction-development-comparison.json`.

ENTSO-E's 2025 market report dates the retirement of the formal second SDAC auction outside the Baltic states to 29 January 2025. The 2026 sequence-2 development signal therefore still requires direct publisher identification and publication-time evidence before it can enter the acceptance forecast. GET AG documents a DE-LU EPEX SPOT SDAC 15-minute end-of-day product. Obtaining the real records for 25 December 2025–10 May 2026 requires an EPEX Spot Dynamic Pricing license and a GET AG contract. The public specification describes routine next-day delivery and does not establish access to original historical releases and revisions for those dates. [ENTSO-E Market Report 2025](https://eepublicdownloads.entsoe.eu/clean-documents/nc-tasks/entso-e_Market_report_2025_250709%201%20%281%29.pdf#page=61) · [GET AG quarter-hour EPEX product](https://service.get-ag.com/knowledge/epex-spot-day-ahead-auction-prices-germany_luxembourg)

ENTSO-E's 30 November issue list records duplicate `12.1.D` publications in both REST and the File Library under issue 9472498. It also documents that the website's Value Details can display a different revision's update time under issue 9472581. A future acquisition should capture matching historical submissions with their revision identifiers, exact values and version-specific publication times. [ENTSO-E known data issues](https://transparencyplatform.zendesk.com/hc/en-us/articles/51106751516945-List-of-known-Transparency-Platform-IT-issues)

For fuel and carbon coverage, the EEX public TTF Neutral Gas Price history returned only 4 October–2 December 2026. The needed daily TTF/THE fuel vintages cover 25 December 2025–10 May 2026, and the longer EGSI archive requires EEX Group DataSource access. The public EUA primary auction reports yielded 86 successful auction records from 1 December 2025 through 8 May 2026, including a reported auction time for each record. Article 52 gives a five-minute announcement deadline for the clearing price. The local development experiment conservatively makes auction prices available on the following local day. That assumption leaves the original publication history and exact fuel and plant cost vintages outstanding. Raw receipt hashes are in `data/raw/eex/commodity-audit.json`. [EEX TTF history](https://www.eex.com/en/markets/natural-gas/gas-market-transparency) · [EEX EUA reports](https://www.eex.com/en/market-data/market-data-hub/environmentals/eex-eua-primary-auction-spot-download) · [Auction rules, Article 52](https://eur-lex.europa.eu/legal-content/EN/TXT/PDF/?uri=CELEX%3A32023R2830#page=43)

For the same 25 December 2025–10 May 2026 dates, Bundesnetzagentur provides a chart of daily THE day-ahead and month-ahead prices and says the data are unavailable in machine-readable form. ICE lists Dutch TTF Daily Futures and publishes settlements in its business-day end-of-day report. ICE offers the historical CSV report packages by subscription. The public material establishes the products and schedule without supplying a complete dated fuel archive for the preflight. [Bundesnetzagentur THE chart](https://www.bundesnetzagentur.de/DE/Gasversorgung/aktuelle_gasversorgung/_svg/Gaspreise/Gaspreise.html) · [ICE Endex futures reports](https://www.ice.com/report/159)

Adding the lagged EUA auction price raised the daily-refit gradient boosting MAE from 23.95 to 24.74 EUR/MWh and the daily-refit ridge MAE from 25.79 to 31.43 EUR/MWh on the same 1,824 development quarters. The weather-only daily refit retained the lowest error in this experiment.

The fixed-fit development experiment increased the earlier training sample to 1,344 quarters by fitting a ridge on weather and calendar fields without requiring a previous price in every training row. That ridge scored 27.85 EUR/MWh on the common 1,824 development quarters. A second ridge fitted to the residuals on the 480 earlier quarters with both price lags reduced the error to 25.72 EUR/MWh. Both stages were fitted using labels recorded by 15 March 10:00 UTC. These scores leave the acceptance test and its candidate selection protocol unchanged.

```powershell
python -m pip install -e '.[test,benchmark,metered,weather]'
$root = 'outputs/pilot/verification-2026-12-04'
python -m euroenergy forecast-weather-gfs --archive-root data/raw/gfs/noaa-1p00 --start 2025-12-31T23:00Z --end 2026-04-12T22:00Z --output "$root/de-lu-gfs-development"
python -m euroenergy forecast-development --archive-root data/raw/entsoe --evaluation-prices data/local/de-lu-smard-evaluation-prices.csv --price-sequence 1 --feature-archive "$root/de-lu-gfs-development/features.csv" --include-merit-order --walk-forward --output "$root/de-lu-weather-sequence-1"
```

#### TYNDP scenario inputs

The official TYNDP 2026 host supplied the NT+ Demand, Line Data, Nodes, Hydro Inflow, PECD, PEMMDB 2.X, PEMMDB Common Data, fuel and CO₂ prices, emission factors and the three Supply Tool workbooks. The originals are in `data/raw/tyndp-2026/`. The reference importer extracts hourly electricity market demand for one published weather scenario and the dated directional transfer limits. It retains transfer endpoints absent from the node register and lists them in its coverage report. Storage and hydro trajectories, generation offers, the model's area mapping, and the 2026–2029 bridge still need to be integrated into a continuous scenario and checked. [Official TYNDP 2026 downloads](https://2026.entsos-tyndp-scenarios.eu/download/)

```powershell
$root = 'outputs/pilot/verification-2026-12-04'
$weatherByYear = @{2030 = 'WS003'; 2035 = 'WS032'; 2040 = 'WS065'; 2050 = 'WS091'}
foreach ($planningYear in @(2030, 2035, 2040, 2050)) {
    $weather = $weatherByYear[$planningYear]
    python -m euroenergy tyndp-reference --archive-root data/raw/tyndp-2026 --year $planningYear --weather $weather --output "$root/tyndp-$planningYear-$($weather.ToLower())"
    python -m euroenergy tyndp-weather --archive-root data/raw/tyndp-2026 --year $planningYear --weather $weather --output "$root/tyndp-weather-$planningYear-$($weather.ToLower())"
    python -m euroenergy tyndp-supply --archive-root data/raw/tyndp-2026 --year $planningYear --output "$root/tyndp-supply-$planningYear"
}
python -m euroenergy tyndp-scenario --reference-root $root --output "$root/tyndp-nt-plus-case-with-rooftop"
python -m euroenergy scenario --inputs "$root/tyndp-nt-plus-case-with-rooftop/scenario.json" --start 2030-01-01T00:00Z --end 2030-01-03T00:00Z --compact --output "$root/tyndp-nt-plus-2030-rooftop-check"
```

All four demand imports verified 8,760 hourly records for each of 54 demand nodes and read 193 corridor records. The planning-year dispatch case has 116 market and transit nodes, 529 offers, 179 corridors and 137 stores. Its two-day 2030 smoke run served all modeled load in all 192 quarters, with zero artificial energy and a maximum balance residual below 0.000001 MW. Its coverage file lists the unmatched renewable and reservoir records, 14 transfers beyond the modeled nodes, and outstanding thermal and hydro constraints. The official NT+ KPI dashboard is available locally for aggregate checks. The ERAA 2024 and 2025 demand, capacity and NTC archives for the 2026 and 2028 anchors are in `data/raw/eraa-bridge/`. The calibrated continuous run is still open. [ERAA 2024 inputs](https://www.entsoe.eu/eraa/2024/modelling-data/) · [ERAA 2025 inputs](https://www.entsoe.eu/eraa/2025/modelling-data/) · [TYNDP 2026 inputs and outputs](https://2026.entsos-tyndp-scenarios.eu/download/)

#### Italy–Montenegro physical flow

The same March dates are now available from ENTSO-E. The official Italy Centre-South–Montenegro A09/A01 day-ahead schedules match the archived replay in all 672 quarters from 23 March 00:00 UTC to 30 March 00:00 UTC. The separate A11/A66 metered flow product provides hourly MW in both directions. The comparison subtracts the reverse measurement from the forward measurement, then compares it to four-quarter averages of modeled flow. Both meter directions and the modeled exports have SHA-256 receipts in the comparison summary. The 23 March check matched 24 of 24 measured hours, with 122.58 MW MAE for free flow and 6.58 MW MAE for the schedule-fixed case. The latter uses the known commercial schedule as its setpoint. [ENTSO-E physical flow definition](https://transparencyplatform.zendesk.com/hc/en-us/articles/16583889683476-Physical-Flows-12-1-G)

```powershell
$root = 'outputs/pilot/verification-2026-12-04'
$metered = 'data/raw/entsoe/monita-metered/20260323T0000Z_20260330T0000Z'
python -m euroenergy hvdc-grid-replay --replay-dir outputs/europe-march-2026 --grid-dir data/grid --branch relation/8185767-500-DC --start 2026-03-23T00:00Z --end 2026-03-30T00:00Z --hvdc-ratings data/monita-hvdc-ratings-march-2026.csv --workers 8 --output "$root/monita-grid-week"
python -m euroenergy hvdc-metered-compare --grid-replay "$root/monita-grid-week" --forward-xml "$metered/IT-to-ME.xml" --reverse-xml "$metered/ME-to-IT.xml" --output "$root/monita-metered-week"
```

For the full week, both dispatches matched 168 of 168 metered hours. MAE was 135.64 MW for free flow and 51.71 MW for the schedule-fixed case. Both runs cleared all modeled overloads without additional nodal shortfall. On 29 March 02:00–06:00 UTC, the physical series recorded zero while the market scheduled 590–600 MW of exports toward Italy. Directional and control-area ENTSO-E A78 queries for Italy, Italy Centre-South and Montenegro returned HTTP 200 acknowledgements with no matching outage data for 23–30 March UTC. The schedule and meter gap cannot establish which operating restriction applied. [ENTSO-E transmission outage product](https://transparencyplatform.zendesk.com/hc/en-us/articles/16652181454484-Planned-Unavailability-Changes-in-Actual-Availability-in-the-Transmission-Grid-10-1-A-10-1-B)

The Swissgrid replay independently reproduced all 768 metered pairings for 21–22 March and its previous scorecard. The pooled MAE was 708.04 MW for commercial schedules and 969.70 MW for post-redispatch modeled flows. The test suite passed 87 tests with the meter comparison, annual weather profile, dated storage and price-sequence regressions included.

The 15-minute schedule-guided rerun used the existing 5% redispatch allowance and the same 768 metered pairings. It lowered the modeled MAE to 923.03 MW. On the 704 pairings free of diagnostics in both runs, the modeled MAE moved from 945.44 to 900.04 MW. The commercial schedule MAE was 708.34 MW on that common subset. See `outputs/pilot/verification-2026-12-04/swiss-qh-anchor-5-comparison/`.

#### Dated scenario bridge and annual calibration checks

The near-term bridge now uses the published ERAA 2024 target-year 2026 and ERAA 2025 target-year 2028 demand, market capacities, commodity costs, directional NTCs, PECD profiles, hydro and demand response. Each anchor has 52 source demand profiles. The 2028 transfer series retain all 8,784 hours of the leap year. Ukraine is outside the modeling scope of both ERAA studies, although their demand archives contain a Ukraine series. The first run exposed this mismatch as a 3.076 TWh apparent shortfall in Ukraine over eight days, with zero supply or connections in the ERAA files. The scoped bridge follows the ERAA regional coverage and activates Ukraine when TYNDP inputs supply a modeled case. The 2028 source gives a maximum below the minimum for CH00 closed-loop and open-loop pumped storage in all 8,760 source hours. The bridge records both series and uses the installed energy range for those inconsistent bounds. Signed 2026 pumping consumption is converted to positive power limits. [ERAA 2024 modeling scope](https://eepublicdownloads.blob.core.windows.net/public-cdn-container/clean-documents/sdc-documents/ERAA/ERAA_2024_Annex_2_Methodology_v2.pdf#page=7) · [ERAA 2025 modeling scope](https://eepublicdownloads.blob.core.windows.net/public-cdn-container/clean-documents/sdc-documents/ERAA/ERAA_2025_Annex2_Methodology_ENTSOEProposal_Dec2025.pdf#page=7)

The scoped December 2026 run served all modeled load across 768 quarters. A separate six-day run crossing 1 January 2028 served all modeled load across 576 quarters. Both had zero artificial balancing and maximum balance residuals below 0.000001 MW. The optimizer carries reservoir state across windows and blends source storage limits between planning anchors. It uses an hourly solve for identical quarter-hour inputs only when the expanded solution satisfies the quarter-hour storage constraints.

The imported EU27 native demand agrees with the official NT+ KPI workbook within 5 MWh for each of the 2030, 2035, 2040 and 2050 selected weather years. The prior 2030 prototype completed all 35,040 quarters with zero modeled unserved energy. Its EU27 load-weighted price was 31.36 EUR/MWh, versus 64.52 EUR/MWh in the published NT+ case. The earlier prototype lacked the published EV charging profile and response bands. This price difference leaves dispatch calibration open even though the demand import agrees. The updated case adds hourly EV charging, other supply and published response bands with a 24-hour limit. Future calibration must address the remaining sector demand, thermal availability, hydro operating limits and response bands with shorter daily limits. [TYNDP 2026 model inputs and outputs](https://2026.entsos-tyndp-scenarios.eu/download/) · [ENTSO-E demand-response guidelines](https://eepublicdownloads.blob.core.windows.net/public-cdn-container/clean-documents/sdc-documents/ERAA/ERAA_2025/ERAA2025%20_%20TYNDP2026%20Data%20Collection%20Guidelines.pdf#page=45)

In the first 192 winter quarters of 2050, the revised case activated 770,557 MWh of the published Turkish administrative response band at 768.37 EUR/MWh. This exactly accounts for the unserved load in the earlier two-day case. The revised case reports this response separately from regular demand response, unserved load and artificial balance. The published annual WS091 dashboard also attributes a large reduction to Turkish demand response. These modeled administrative reductions do not represent physical generation or evidence of actual demand flexibility.

```powershell
$root = 'outputs/pilot/verification-2026-12-04'
foreach ($anchor in 2026, 2028) {
    python -m euroenergy eraa-anchor --archive-root data/raw/eraa-bridge --year $anchor --output "$root/eraa-$anchor"
}
python -m euroenergy tyndp-scenario --reference-root $root --eraa-bridge --output "$root/eraa-tyndp-2050-dated-case"
python -m euroenergy scenario --inputs "$root/eraa-tyndp-2050-dated-case/scenario.json" --start 2026-12-03T23:00Z --end 2050-12-31T23:00Z --compact --no-cache --output "$root/eraa-tyndp-2050-dated"
python -m euroenergy tyndp-kpi --scenario-dir "$root/tyndp-2030-with-other-year" --inputs "$root/tyndp-2030-with-other-case/scenario.json" --workbook 'data/raw/tyndp-2026/NT+_KPI_Dashboard.xlsx' --year 2030 --output "$root/tyndp-2030-with-other-kpi"
```

Standalone annual reruns with fixed EV charging and demand response served all modeled load in all 35,040 quarters of 2030 and 2050. The EU27 load-weighted prices were 32.24 and 6.48 EUR/MWh, versus the official 64.52 and 82.11 EUR/MWh. The 2050 run activated 192.22 TWh of Turkish demand response versus the official 250.64 TWh. Separate 384-quarter windows spanning the 2030, 2035, 2040 and 2050 anchor changes all served modeled demand, with balance residuals below 0.000001 MW. The revised 2026–2050 dated run is in progress. The modeled dispatch remains uncalibrated against the published annual prices.

The official NT+ hourly dashboard and output guide now pass ZIP CRC and have recorded SHA-256 hashes in `data/raw/tyndp-2026/hourly-dashboard-audit.json`. The conditioning case uses the corresponding modeled electrolysis, fixed-load and EV schedules plus the modeled exchange between the E-market and prosumer nodes. This prosumer exchange accounts for residential PV and local consumption jointly. Its matched rooftop offers are removed from direct E-market supply. The conditional case also infers a weekly nuclear limit from the week's maximum published output, capped by installed capacity. The assessment uses the dashboard to reconstruct those inputs and compare downstream results. [Official hourly dashboards](https://2026.entsos-tyndp-scenarios.eu/download/) · [Market and prosumer modeling](https://2026.entsos-tyndp-scenarios.eu/scenarios-methodology-report/modelling-methodologies/)

With modeled hydrogen and fixed loads plus prosumer exchanges and EV schedules, the 2030 EU27 load-weighted price was 57.05 EUR/MWh. The official WS003 price was 64.52 EUR/MWh. The 2030 reconstruction still had 98.29 GWh of EU27 unserved load, compared with 0.18 GWh in the official case. SE01 accounted for 98.28 GWh. At its worst interval on 23 December at 13:00 UTC, the modeled northern Swedish zone had 3.78 GW of unserved load with its three import corridors at their bounds. The state was close to the seasonal hydro minimum. The next check applies weekly reservoir levels at the opening of each source week, while enforcing installed energy limits throughout the week. In the 2050 reconstruction with fixed loads and electrolysis only, the EU27 price was 17.84 EUR/MWh and unserved load was 44.02 GWh, versus 82.11 EUR/MWh and zero in WS091. [TYNDP system needs modeling](https://eepublicdownloads.blob.core.windows.net/public-cdn-container/clean-documents/tyndp-documents/TYNDP2026/TYNDP_2026_identification_of_system_needs_methodology_for_consultation.pdf#page=35) · [ENTSO-E 2025 reservoir methodology](https://eepublicdownloads.blob.core.windows.net/public-cdn-container/clean-documents/sdc-documents/ERAA/ERAA_2025_Annex2_Methodology_ENTSOEProposal_Dec2025.pdf#page=17)

```powershell
foreach ($anchor in 2030, 2035, 2040, 2050) {
    python -m euroenergy tyndp-hourly --archive 'data/raw/tyndp-2026/NT+_TimeSeriesDashboard.zip' --year $anchor --output "$root/nt-plus-hourly/tyndp-hourly-$anchor"
}
python -m euroenergy tyndp-scenario --reference-root $root --hourly-root "$root/nt-plus-hourly" --condition-on-nt-plus --years 2050 --output "$root/tyndp-2050-prosumer-case"
```

The source's `SRES.zip` provides hourly renewable electricity remaining after contractual hydrogen allocation. The four selected weather cases now import those residual electricity profiles and keep hydrogen output outside the power balance. The revised 2050 case also retains the source's offshore electrolyzer demand at its designated market nodes. [Shared renewable modeling method](https://2026.entsos-tyndp-scenarios.eu/scenarios-methodology-report/modelling-methodologies/#8-6-dedicated-res-and-shared-res-modelling)

The captured 15 April 2030 and 9 May 2050 failed windows showed roundoff in multi-million-MWh reservoir states. The French reservoir missed its computed reachable bound by at most 0.00000014 MWh in the 2050 snapshot. Retrying the exact inputs preserved the incoming storage states and reconciled the lower bounds by at most 0.00000513 MWh. Both windows solved with balance residuals below 0.000001 MW and zero artificial balancing. The 2050 window still reported 14.33 MWh of modeled unserved energy. The annual and continuous runs have been restarted with this correction.

A subsequent chronological check found roundoff accumulating when a reservoir repeatedly reached the computed minimum. The revised solve expresses storage energy relative to the carried state and cumulative natural inflows and uses a small floating-point margin at numerical boundaries. Four recorded failing windows across the planning years then solved with balance residuals below 0.000000001 MW and zero artificial balancing. The new annual checks and continuous run use this formulation. Local evidence is in `outputs/pilot/verification-2026-12-04/tyndp-relative-storage-window-recovery.json`.

The study now evaluates interpolated energy limits at each quarter end. This removes hourly jumps in slowly changing reservoir and battery energy capacity between planning dates. Power and inflow profiles retain the published hourly values. All eight December 2026 windows in the bridge check could use the hourly optimization and be expanded to feasible quarter-hour states. The run covered 768 quarters, served all modeled load, and took 9.43 seconds. The earlier staircase interpolation took 29.62 seconds for the same delivery dates. The continuous check now uses the quarter-end limits.

On 21 April 2029 at 23:00 UTC, HiGHS rejected a continuous-run window during presolve. The preserved two-day inputs solved with presolve disabled, using the same bounds and incoming energy. The retry served all modeled load and added zero artificial balancing, with a balance residual below 0.000000004 MW and a maximum lower-bound difference below 0.00000005 MWh. The dispatch now retries the physical problem without presolve before adding balance repair. A failed compact dispatch preserves the completed windows, incoming storage state and accumulated metrics with SHA-256 receipts. To resume, rerun the original command with `--resume-from` pointing to the checkpoint directory it reports. An interrupted-run regression verified that resumption reproduces the uninterrupted quarter-hour records. The April replay evidence is in `outputs/pilot/verification-2026-12-04/eraa-tyndp-2029-presolve-recovery.json`.

The retained-water run stopped on 4 May 2050 at 23:00 UTC with a French reservoir minimum about 0.0000102 MWh above its physically reachable state. The saved inputs solved after reconciling that small difference while preserving the incoming state, water balance, installed power and maximum levels. The recovered 192-quarter window reported 7.65 MWh of modeled unserved energy and zero artificial balancing. The dispatch checks reachable minimum levels before each solve, allows up to 0.0001 MWh of carryover reconciliation and records the largest correction. The run resumed from its preserved 8,553-window checkpoint. See `eraa-tyndp-2050-may-retained-water-recovery.json`.

The hourly price check repeats each published hourly marginal price over the four model quarters and matches named zones. Where the source publishes a country total, the comparison first weights the model's zonal prices by positive market demand. The 2030 prosumer reconstruction had a pooled MAE of 16.71 EUR/MWh across 55 published zone series. The earlier 2050 fixed-load and electrolysis reconstruction had a pooled MAE of 56.04 EUR/MWh across 49 series. The calendar-year simulation retains all 2040 leap-day quarters, and the annual KPI check excludes the 96 quarters absent from the source's standard weather year.

The published KPI dashboard's Info sheet states that the headline price combines e-market and prosumer node prices by their respective loads. The pilot's dispatch uses e-market nodes and net prosumer exchange, so its annual price and the published headline describe different loads. The hourly comparison also reports modeled and published e-market prices with the same official EU27 native-demand weights in every matched interval. These weights cover the entire reported EU27 native load in all four cases. For the weekly hard-bound case, the modeled and published e-market means were 58.53 and 60.13 EUR/MWh in 2030, 56.90 and 62.29 in 2035, 47.00 and 69.80 in 2040, and 56.81 and 70.58 in 2050. The respective native-load-weighted MAEs were 19.03, 27.98, 40.38 and 41.01 EUR/MWh. Each comparison is in the corresponding `tyndp-<year>-common-price-weights/` directory.

The standalone annual runs with weekly reservoir checkpoints completed 35,040 quarters each for 2030, 2035 and 2050, and 35,136 for 2040. All four recorded zero artificial balancing. The EU27 load-weighted prices in model and published results were 61.75 and 64.52 EUR/MWh in 2030, 65.83 and 68.84 in 2035, 49.88 and 80.02 in 2040, and 65.49 and 82.11 in 2050. Over comparable quarters, the modeled and published EU27 unserved load was 274.83 and 0.18 GWh in 2030, 1,533.05 and 0 GWh in 2035, 1,165.72 and 5.85 GWh in 2040, and 1,714.57 and 0 GWh in 2050. The respective pooled hourly price MAEs were 20.00, 31.10, 43.35 and 47.14 EUR/MWh across 55, 55, 55 and 49 published zone series. These conditional reconstructions leave price and adequacy calibration open.

The archive audit independently rebuilt storage energy balances from committed quarter-hour charge, discharge, inflows and spill. The four years had a maximum storage balance residual below 0.000000012 MWh, a maximum difference in the storage state passed between windows below 0.000000001 MWh and a maximum energy-bound difference below 0.0000001 MWh. See the `tyndp-<year>-storage-continuity-audit.json` reports.

The local adequacy screen places most modeled unserved energy in SE01 in all four cases. PT00 is the next largest contributor in 2035, 2040 and 2050. The screen grants each area all incoming corridor capacity, all local available generation and all local storage discharge power at once. Across the four annual cases, 1.98 GWh of modeled shortfall remains under that optimistic assumption. The other shortfalls require examining the chronology, storage energy, simultaneous imports and flexibility because the screen does not enforce those constraints. The annual KPI comparisons, hourly price scores and adequacy files are in the `tyndp-<year>-weekly-kpi`, `tyndp-<year>-weekly-hourly-kpi` and `tyndp-<year>-weekly-adequacy` directories under `outputs/pilot/verification-2026-12-04/`.

The 2050 reservoir test used 4,512 delivery quarters from 7 November 00:00 UTC through 24 December 00:00 UTC exclusive, with all opening states carried forward from the annual run. Hard weekly minimum levels gave 585.43 GWh of modeled unserved energy. Relaxing the minimum for the four SE01 and PT00 reservoirs reduced it to 2.07 GWh. A third case assessed the original minimum at the end of the first source-model hour each week and priced any deficit at 3,600 EUR/MWh, or 90% of the modeled value of lost load. It had 0.235 GWh of unserved energy and no artificial balancing. The SE01 reservoir missed its target by as much as 905.73 GWh at one check and the largest Portuguese reservoir deficit was 626.66 GWh. These are deficits in stored energy at a checkpoint. The experiment retains all maximum energy, power, inflow and conservation constraints. The published methodology allows penalties for historical targets and requires technical water limits to remain hard. The experiment lacks separate evidence that the waived portion of every source minimum is historical, so it remains a sensitivity. [ENTSO-E 2025 reservoir methodology](https://eepublicdownloads.blob.core.windows.net/public-cdn-container/clean-documents/sdc-documents/ERAA/ERAA_2025_Annex2_Methodology_ENTSOEProposal_Dec2025.pdf#page=17)

The official Hydrogen, P2G, Electric Vehicle and Heat model input archives pass ZIP CRC and have recorded SHA-256 hashes in `data/raw/tyndp-2026/sector-coupling-inputs-audit.json`. The P2G workbook gives the 2050 SE01 grid-connected line a 15,502.5 MW rating. The hourly WS091 dashboard reports 107.76 TWh of annual electricity for that line and 11.06 GW during the hour containing the worst modeled unserved interval on 9 December at 15:30 UTC. This is a material fixed demand in the conditional reconstruction. The source models hydrogen imports, production and storage jointly with electricity. [Official TYNDP scenario inputs](https://2026.entsos-tyndp-scenarios.eu/download/) · [Hydrogen modeling method](https://2026.entsos-tyndp-scenarios.eu/scenarios-methodology-report/modelling-methodologies/#8-4-hydrogen-and-synthetic-fuel-modelling)

A same-day electrolysis sensitivity kept the 15,502.5 MW limit and each source day's electricity target while allowing the hours of use to change. Its aggregate unserved energy was 577.72 GWh on the same 4,512 quarters, compared with 585.43 GWh with fixed electrolysis timing. It served 13.981 TWh of the 14.254 TWh electricity target, and that deficit is included in aggregate unserved energy. The maximum within-day balance residual was below 0.000001 MWh. The case uses a virtual accounting buffer to enforce daily electricity balance and has no independent hydrogen-network dispatch. Source receipts and all four comparisons are in `outputs/pilot/verification-2026-12-04/tyndp-2050-peak-reservoir-sensitivity-inputs/`.

The official SE01 reservoir generated 21.94 TWh in WS091. The hard-checkpoint pilot used 24.46 TWh with 22.04 TWh of natural inflow. Starting from the pilot opening level, the official discharge and the same inflow produce a no-spill level trace inside the published weekly limits. That trace is an inferred state, and the dashboard supplies generation only. The four published Swedish and Portuguese exchange series also stay within the modeled directional transfer limits over all 8,760 matched hours. At the worst Swedish hour, the official Finland-to-SE01 transfer was 2,701 MW and the model averaged 1,746 MW against the same 2,701 MW limit. Spain-to-Portugal reached the 6,200 MW limit in both cases at the worst Portuguese hour. This leaves water allocation across the year and simultaneous dispatch as candidate causes of the remaining shortfalls. See `tyndp-2050-hydro-dispatch-diagnostics.json` and `tyndp-2050-se-pt-reference-flows.json`.

The published 2050 hourly SE01 turbine dispatch respects the source maximum power through all 8,760 hours. Interpreting the source's `MAX_TURB_EN` column as GWh per source week, the same dispatch exceeds the published weekly values in 10 of 53 weeks, by up to 209.98 GWh. Alternative week-start offsets still produce exceedances. The 2050 Portugal workbook also reports a maximum 4,743 MW of open-loop generation while its Installed Capacity sheet and the input workbook both give 4,469.4 MW. The pilot continues to use the published installed power. Reproducing the reference dispatch requires the effective weekly energy limits and the capacity basis of the Portuguese reported output. The checks are in `tyndp-2050-swedish-turbine-budget-audit.json` and `tyndp-2050-hydro-hourly-power-audit.json`. [ENTSO-E hydro constraints](https://eepublicdownloads.blob.core.windows.net/public-cdn-container/clean-documents/sdc-documents/ERAA/ERAA_2025_Annex2_Methodology_ENTSOEProposal_Dec2025.pdf#page=17) · [TYNDP input and output packages](https://2026.entsos-tyndp-scenarios.eu/download/)

The full-year 2050 case with penalized minima reduced EU27 unserved load to 146.51 GWh. It gave an EU27 weighted price of 66.89 EUR/MWh and 50.23 EUR/MWh pooled hourly MAE. SE01 missed an individual target by as much as 6.51 TWh. A separate case added 11 monthly SE01 water floors from the inferred no-spill trace while keeping the published weekly limits. That case gave 74.62 EUR/MWh in the EU27, 55.66 EUR/MWh pooled hourly MAE, and 3.06 TWh of unserved load. These experiments show that improving the annual mean or lowering unserved energy can come with materially worse hourly or reservoir agreement. See `tyndp-2050-annual-penalized-local-minima-kpi/` and `tyndp-2050-annual-se01-monthly-hydro-kpi/`.

A further annual case kept the hard reservoir bounds and changed only the value of water carried past the optimization horizon. It used the median published zonal price during hours with more than 1 MW of dispatch and 1 MW of turbine headroom, excluding negative prices and prices at or above 1,000 EUR/MWh. The values were 66.23 EUR/MWh for SE01 and 87.60–96.41 EUR/MWh for the three PT00 reservoirs. EU27 unserved energy fell from 1,714.57 to 51.15 GWh. The SE01 share fell from 1,269.05 GWh to 62.43 MWh and Portugal accounted for 43.11 GWh of the remaining shortfall. Hourly pooled MAE fell from 47.14 to 37.31 EUR/MWh over the same 49 published zones. On the common EU27 native-demand weights, the modeled mean moved from 56.81 to 54.36 EUR/MWh versus 70.58 EUR/MWh in the published e-market. The weighted hourly MAE improved from 41.01 to 35.61 EUR/MWh. The water values were estimated from the same reference model used for comparison, so the results measure a conditional fit. See `tyndp-2050-hydro-water-value-audit.json`, `tyndp-2050-annual-retained-water-common-price/` and `tyndp-2050-annual-retained-water-adequacy/`.

The same retained-water method cut modeled EU27 unserved energy to 30.51 GWh in 2030, 40.12 GWh in 2035 and 145.37 GWh in 2040. The respective EU27 native-load-weighted price MAEs fell to 14.58, 19.74 and 36.56 EUR/MWh. The modeled common-weight annual price means were 57.98, 52.29 and 45.07 EUR/MWh, versus 60.13, 62.29 and 69.80 EUR/MWh in the comparison. The year-specific water values improve hourly fit and adequacy while a material annual price bias remains. Inputs and matched scores are in `tyndp-<year>-retained-water-values-case/` and `tyndp-<year>-retained-water-common-price/`.

The 2050 hydrogen price sensitivity retained the tested water values and used the official hourly hydrogen-node price to cost fuel at 104.07 GW of uniquely mapped power plants. The offer converts the hydrogen price using the published generating efficiency and adds the source variable operating and carbon costs. On common native-demand weights, the modeled EU27 mean increased from 54.36 to 62.93 EUR/MWh against 70.58 EUR/MWh in the reference. Weighted hourly MAE increased from 35.61 to 36.77 EUR/MWh and EU27 unserved energy rose from 51.15 to 138.73 GWh. This conditions the electricity model on published hydrogen prices and omits joint hydrogen dispatch. See `tyndp-2050-hydrogen-and-water-kpi/` and the matching source receipt in `tyndp-2050-peak-reservoir-sensitivity-inputs/`.

The standalone 2050 hard-bound case also ran with a 168-hour lookahead and the same 24-hour commit. It completed all 35,040 quarters with zero artificial balancing and 672.50 GWh of EU27 unserved energy, compared with 1,714.57 GWh at 48 hours. The longer lookahead gave a common-weight price of 47.40 EUR/MWh and weighted hourly MAE of 41.75 EUR/MWh, versus 56.81 and 41.01 EUR/MWh at 48 hours. The longer case took four hours on this host and used the equivalent hourly solve in one of 365 windows. The continuous cases use the 48-hour lookahead. See `tyndp-2050-weekly-lookahead-168-kpi/`.

The same conditioned inputs and weekly checkpoint convention can be assembled with ERAA anchors in a single configuration for the full horizon. This uses the scenario's own chronological dispatch with published demand and other conditional inputs. Each committed window passes its final reservoir state into the next window.

```powershell
python -m euroenergy tyndp-scenario --reference-root $root --hourly-root "$root/nt-plus-hourly" --eraa-bridge --condition-on-nt-plus --weekly-reservoir-checkpoints --output "$root/eraa-tyndp-2050-weekly-checkpoint-case"
python -m euroenergy scenario --inputs "$root/eraa-tyndp-2050-weekly-checkpoint-case/scenario.json" --start 2026-12-03T23:00Z --end 2050-12-31T23:00Z --compact --no-cache --output "$root/eraa-tyndp-2050-continuous-resumable"
```

The continuous baseline completed all 844,224 quarters in 8,794 consecutive daily windows across 120 zones and 141 storage assets. An independent archive check found zero artificial balancing, a maximum market-balance residual of 0.0000000012 MW, a maximum storage-balance residual of 0.0000000131 MWh, and a maximum inter-window state difference of 0.0000000033 MWh. The baseline recorded 54.14 TWh of unserved energy across the full modeled market and horizon. Its 2030, 2035, 2040 and 2050 EU27 common-weight e-market means were 60.08, 60.22, 53.70 and 59.84 EUR/MWh. The corresponding hourly benchmark means were 60.13, 62.29, 69.80 and 70.58 EUR/MWh. Modeled EU27 unserved load in those four comparisons was 404.62, 2,076.43, 2,412.57 and 3,064.92 GWh. The 2050 comparison matched 35,036 quarters through the Berlin year end. This verifies the continuous chronology and quantifies the remaining price and adequacy gaps. See `eraa-tyndp-2050-continuous-market-and-storage-audit.json` and `eraa-tyndp-2050-continuous-kpi-<year>/`.

The continuous retained-water case adds the values from the four annual tests to the baseline input's `reservoir_terminal_value_eur_per_mwh_by_profile` field. The model uses the profile of the last interval in each lookahead to value the reservoir's closing energy. The ERAA phases use the original values and the TYNDP phases use the values estimated from the corresponding official cases. The case retains the hard physical bounds and records all input hashes in `eraa-tyndp-2050-retained-water-case/terminal_value_receipt.json`.

```powershell
python -m euroenergy scenario --inputs "$root/eraa-tyndp-2050-retained-water-case/scenario.json" --start 2026-12-03T23:00Z --end 2050-12-31T23:00Z --compact --no-cache --output "$root/eraa-tyndp-2050-retained-water-continuous"
```

The May 2050 recovery used the preserved checkpoint to continue the same inputs into a separate output directory.

```powershell
python -m euroenergy scenario --inputs "$root/eraa-tyndp-2050-retained-water-case/scenario.json" --start 2026-12-03T23:00Z --end 2050-12-31T23:00Z --compact --no-cache --resume-from "$root/eraa-tyndp-2050-retained-water-continuous/scenario-checkpoint-eb2sirot" --output "$root/eraa-tyndp-2050-retained-water-recovered"
```

The resumed retained-water run completed the same 844,224 quarters, 8,794 windows, 120 zones and 141 storage assets as the continuous baseline. The checkpoint's 8,553 completed windows and index rows are byte-identical in the resumed archive. The largest numerical adjustment to a reachable reservoir minimum was 0.0000294 MWh. An independent scan found zero artificial balancing, a maximum market-balance residual of 0.0000000012 MW, a maximum storage-balance residual of 0.0000000131 MWh, and a maximum inter-window state difference of 0.0000000095 MWh. Horizon-wide unserved energy across all modeled zones fell from 54.14 to 21.57 TWh. See `eraa-tyndp-2050-retained-water-resume-prefix-audit.json` and `eraa-tyndp-2050-retained-water-market-and-storage-audit.json`.

In the 2030, 2035, 2040 and 2050 comparisons, the retained-water case recorded 30.00, 109.74, 363.27 and 200.04 GWh of EU27 unserved load. Its common-weight EU27 e-market prices were 59.15, 55.10, 50.60 and 56.46 EUR/MWh, versus 60.13, 62.29, 69.80 and 70.58 EUR/MWh in the hourly reference. Native-demand-weighted MAE improved from the baseline in all four comparisons to 15.29, 21.57, 38.84 and 36.61 EUR/MWh. The 2030 unweighted pooled hourly MAE increased from 32.53 to 37.40 EUR/MWh. In 2050, SE01 and PT00 accounted for 120.96 and 71.00 GWh of the EU27 residual. NON1, outside the EU27 comparison, went from zero to 344.65 GWh of unserved energy over the 2050 comparison. The published WS091 calendar-year case has zero EU27 unserved energy. The retained-water values improved several measures, and the remaining price and adequacy errors leave calibration open. See `eraa-tyndp-2050-retained-water-continuous-kpi-<year>/` and `eraa-tyndp-2050-continuous-2050-zonal-adequacy-audit.json`.

At the NON1 peak on 9 November 2050 at 16:00 UTC, the retained-water case had 3.43 GW of unserved load and no reservoir discharge. The baseline discharged 4.81 GW at the same time and served the load. The retained-water reservoir was 69.58 GWh above its lower limit at the peak and reached the 13.65 TWh lower limit at 22:45 UTC the following day within the same lookahead. At the PT00 peak on 16 November at 23:00 UTC, the retained-water case had 4.72 GW unserved while its open-loop store charged at 3.84 GW, then reached its 602.32 GWh minimum at 22:45 UTC on 18 November within that solve. At the SE01 peak on 21 October at 19:15 UTC, reservoir discharge reached its installed limit. This comparison identifies where dated reservoir constraints and power limits enter the remaining shortages. The reference inputs still need effective operating limits and the distinction between binding physical floors and historical targets before those constraints can be calibrated. See `eraa-tyndp-2050-retained-water-peak-shortfalls.json`.

The published Portuguese open-loop turbine output exceeded the PEMMDB and Supply Tool capacity of 4,469.4 MW in 518, 766, 842 and 872 hours in the 2030, 2035, 2040 and 2050 NT+ cases. Every published hour stayed within the matched PECD dated turbine limit. Published pumping stayed within the static 3,837 MW capacity in all four cases and exceeded the dated PECD pumping limit in 1,102, 1,634, 1,732 and 1,566 hours. The full-year checks are in `tyndp-pt00-reference-power-across-anchors.json`. The Norwegian PEMMDB reserve sheet separately lists 900 MW for NON1 reservoir generation. The official 2050 model reaches 4,809.69 MW, the full published installed turbine power. Subtracting the reserve figure as a constant derating would exclude that modeled dispatch. [TYNDP 2026 scenario files](https://2026.entsos-tyndp-scenarios.eu/download/)

Three 2050 dispatch cases used identical opening states from 31 August at 23:00 UTC and changed only the Portuguese open-loop power assumptions. Across 8,832 paired quarters, applying the dated turbine limit reduced PT00 unserved energy from 51.29 to 40.92 GWh. Whole-market unserved energy increased from 203.00 to 217.48 GWh, including 15.81 GWh more in NON1 and 8.88 GWh more in SE01. Applying the static pumping cap together with the dated turbine limit gave 51.67 GWh unserved in PT00 and 200.07 GWh across all zones. Across the 9,024 quarters through the two extra lookahead days, the EU27 native-demand-weighted price MAEs were 40.36, 40.30 and 40.36 EUR/MWh. Each case passed independent quarter-hour market and storage balance checks with zero artificial balancing. The evidence supports the different source limits used by the published model and shows the remaining dispatch calibration gap. See `tyndp-2050-pt00-effective-power-cases/`.

The 2050 published NON1 reservoir output and PECD inflow require at least 11.069 TWh at the start of the modeled year to respect the pilot's dated energy limits. The retained-water archive carries 10.764 TWh into that year. The resulting 305.38 GWh opening gap is a constraint on replaying the published reservoir dispatch with the modeled inflows. The estimate comes from modeled inputs and published hourly generation. See `tyndp-2050-reference-dispatch-energy-feasibility.json`.

A paired carryover test started both cases from identical archived reservoir states on 30 November 2049 at 23:00 UTC. In one case a dated minimum in the last hour of December required the reservoir to carry 11.069 TWh into January. The actual opening states were 10.809 and 11.070 TWh. Over the same 35,036 quarters in 2050, the target cut NON1 unserved energy from 222.04 to 158.38 GWh and EU27 unserved energy from 136.25 to 123.52 GWh. Whole-market unserved energy fell from 358.29 to 281.90 GWh in the 2050 comparison. Including the December preparation period, it fell from 358.29 to 327.07 GWh because the target incurred 45.16 GWh in December. EU27 native-demand-weighted price MAE moved from 36.35 to 36.27 EUR/MWh and its mean from 56.43 to 55.77 EUR/MWh, versus 70.58 EUR/MWh in the reference. Both 38,016-quarter archives passed the independent balance and storage checks with zero artificial balancing. This same-reference sensitivity leaves the coupled dispatch calibration open. See `tyndp-2050-non1-opening-energy-cases/`.

The PEMMDB thermal census found positive 2050 forced-outage entries on 161 of 162 offer groups. The published hourly nuclear output falls below the simple monthly capacity-times-must-run percentage in 3,846 CZ00 hours, 672 FI00 hours, 1,653 HU00 hours and 504 SK00 hours. The collection guidelines describe aggregate commitments that interact with scheduled and forced availability. The NT+ modelling report specifies a fixed outage pattern. Replaying the 2030, 2035, 2040 and 2050 references requires the effective hourly schedules and the rules used to meet must-run commitments. The public input workbooks provide aggregated rates and commitments. See `tyndp-thermal-fields-audit.json` and `tyndp-nuclear-must-run-reference-audit.json`. [PEMMDB collection guidelines](https://eepublicdownloads.blob.core.windows.net/public-cdn-container/clean-documents/sdc-documents/ERAA/ERAA_2025/ERAA2025%20_%20TYNDP2026%20Data%20Collection%20Guidelines.pdf) · [NT+ modelling principles](https://2026.entsos-tyndp-scenarios.eu/scenarios-methodology-report/modelling-methodologies/)

The supply import records the PEMMDB Thermal sheet's fixed generation reduction separately from installed capacity and applies it to dispatch availability. Its aggregate effect is 6.15, 6.03, 5.98 and 4.11 GW in 2030, 2035, 2040 and 2050. In 71 matched national fuel-and-plant groups, every published dispatch hour stayed within 1 MW of the reduced capacity or below it. Italy's 2050 CCGT with carbon capture reached 11,225.24 MW in the reference, matching the reduced capacity to within 0.01 MW. The source receipts and group checks are in `tyndp-daily-demand-response/thermal-fixed-reductions/`. [TYNDP 2026 model inputs and outputs](https://2026.entsos-tyndp-scenarios.eu/download/)

A paired 768-quarter replay from 5 to 13 February 2050 isolated the fixed reductions. Italian hourly generation MAE fell from 3,654 to 2,534 MW for CCGT with carbon capture and from 4,263 to 3,899 MW for older CCGT. The demand-weighted modeled Italian price MAE against the published national hourly price rose from 36.65 to 50.68 EUR/MWh. Unserved energy rose from 0.15 to 3.23 GWh, concentrated in ITN1 at 07:00 UTC and ITCN at 17:00 UTC on 6 February. Both cases passed the market and storage balance audits with zero artificial balancing. The thermal capacity evidence supports the import correction. The price and adequacy errors leave calibration open. See `thermal-fixed-reductions/february-paired-comparison.json` and `february-shortfall-resources.json` in the same folder.

Increasing the lookahead from 48 to 72 hours preserved the same 3.23 GWh shortfall in this experiment. At both affected hours, modeled Italian imports were within 26 MW of the published national total and local storage was at its discharge power limit in the shortfall zone. The needed NT+ WS091 hourly results include dispatched generation, storage discharge availability and stock by Italian market node on 6 February 2050 at 07:00 and 17:00 UTC, especially ITN1 and ITCN. The public Italy time-series dashboard aggregates these records nationally. On the common 32-zone EU27 price sample, native-load-weighted MAE rose from 97.96 to 99.87 EUR/MWh with the fixed reductions. The corresponding price means were 96.89 and 98.92 EUR/MWh, versus 184.64 EUR/MWh published. See `thermal-fixed-reductions/february-italy-critical-hours.json` and the paired KPI reports.

The `ELECTRICITY_PROSUMER` and `EV_FIXED_LOAD_PROFILES_ELECTRICITY_PROSUMER` input workbooks provide hourly consumption for all seven Italian market zones. Adding `--prosumer-loads` during `tyndp-reference` import makes these profiles available for apportioning aggregated national prosumer exchange in a conditioned TYNDP case. This uses the source consumption shares as a proxy for the local net exchange. In the February comparison, the national load and exchange stayed unchanged. ITN1 load fell by 5.70 and 2.53 GW in the two affected hours, and all 768 quarters served modeled load. The common EU27 price MAE fell from 99.87 to 96.52 EUR/MWh. The EU27 published price mean remained 184.64 EUR/MWh, compared with 96.58 EUR/MWh in this case. See `february-prosumer-allocation.receipt.json` and `february-prosumer-allocation-kpi/kpi.comparison.json` under `thermal-fixed-reductions/`. [TYNDP prosumer model](https://2026.entsos-tyndp-scenarios.eu/scenarios-methodology-report/modelling-methodologies/)

With the earlier load allocation, adding duration-limited demand response to the fixed thermal reductions activated 218.36 GWh across the February window and retained the 3.23 GWh Italian shortfall. Both independent audits verified the 768 committed quarters, 168 band-days and zero artificial balancing. See `thermal-fixed-reductions/february-combined/`.

The normal source workflow imported 39 hourly prosumer series for each of the four TYNDP anchors. In the 2050 February case, it reproduced the seven Italian demand profiles from the isolated experiment and preserved their national total. The replay with all three changes activated the same 218.36 GWh, served all modeled load and passed both archive audits. The matched 32-zone EU27 price MAE was 97.42 EUR/MWh and the modeled mean was 95.81 EUR/MWh, versus 184.64 EUR/MWh published. See `thermal-fixed-reductions/february-all-three/` and `february-all-three-kpi/`.

The Czech market contributes 51.1% of the February common-weight absolute price error on 2.2% of official EU27 native demand in the prosumer-allocation case. The published WS091 Czech e-market price reaches at least 2,800 EUR/MWh in 432 hours of 2050. The associated prosumer node dispatches the dashboard's “Adequacy Units” in 245 of those hours, providing 677.46 GWh. The median prosumer price premium is 169.30 EUR/MWh over the Czech e-market price. The e-market dashboard records zero unserved energy in those hours. This comparison retains all zones and identifies when the reference uses a separate prosumer balancing resource. The effective prosumer adequacy offer schedule and its price linkage to the e-market remain unverified. See `thermal-fixed-reductions/february-czech-price-error-attribution.json`. [TYNDP prosumer model](https://2026.entsos-tyndp-scenarios.eu/scenarios-methodology-report/modelling-methodologies/) · [Published role of adequacy units](https://2026.entsos-tyndp-scenarios.eu/tyndp-2026-scenario-results-supply/)

The public `BTM-behind_the_meter.zip` and `TYNDP_2026_Scenario_Methodology_DataTables.xlsx` both downloaded successfully. The archive's operational profiles cover Austrian, Swiss and Hungarian solar and batteries plus German batteries. The CZ00RETE adequacy offer schedule and wheeling cost for the 2050 WS091 operating year, including the 5–13 February comparison, remain unavailable in these files. The methodology tables supply the offer categories. The download checksums are in `data/raw/tyndp-2026/methodology-btm-download-audit.json`. [TYNDP data catalog](https://2026.entsos-tyndp-scenarios.eu/download/) · [Behind-the-meter scope](https://2026.entsos-tyndp-scenarios.eu/scenarios-methodology-report/annex-vii-behind-the-meter-capacities/)

`Line-data.zip/Line-data/WHEELING_CHARGES.xlsx` provides the missing CZ00 tariff. The `Prosumer` sheet charges 169.30 EUR/MWh into the prosumer node and zero in the reverse direction. Over the four NT+ benchmark weather years, 32,174 hours with more than 1 MW of imports matched the published price spread within 0.01 EUR/MWh. This includes all 432 scarce market hours in 2050 WS091, defined here as a Czech market price of at least 2,800 EUR/MWh. The 1,572 reverse-flow hours in 2030 also matched the published zero charge. The NT+ KPI workbook reports 6.50 GW of Czech adequacy capacity in 2040 and 11.50 GW in 2050. The installed capacity and tariff are verified. The unit's effective operating constraints and offer rules are still open. See `thermal-fixed-reductions/czech-prosumer-tariff-source-audit.json`. [TYNDP input archive](https://2026.entsos-tyndp-scenarios.eu/download/) · [Prosumer modelling methodology](https://2026.entsos-tyndp-scenarios.eu/scenarios-methodology-report/modelling-methodologies/#8-2-modelling-topology)

A conditional Czech scarcity replay on 5–13 February 2050, with an exclusive UTC end, restored the adequacy relief already embedded in the published prosumer exchange to the e-market load. It then allowed an endogenous offer up to the published 11.50 GW and the reconstructed prosumer import requirement. A single offer price of 2,830.20 EUR/MWh came from the 169 hours of interior adequacy dispatch in the separate 2040 WS065 case, adjusted by the published wheeling charge. The 768-quarter replay activated 63.93 GWh of Czech adequacy and detected 212 of 576 published Czech scarcity quarters, compared with zero in the control. Czech price MAE fell from 2,267.44 to 1,300.71 EUR/MWh. EU27 native-load-weighted price MAE fell from 97.16 to 75.85 EUR/MWh. Both cases passed market, storage and activation-duration checks with zero unserved or artificial energy. This experiment uses published prosumer outputs to reconstruct load and leaves the full-year calibration open. See `thermal-fixed-reductions/electrolyzer-source-case/early-february-czech-adequacy-paired-audit.json`.

The first 2,976 quarters of the corresponding annual sensitivity give a separate January 2050 check. EU27 native-load-weighted price MAE moved from 49.73 to 49.53 EUR/MWh, and the Czech MAE from 389.94 to 377.75 EUR/MWh. Both runs detected zero of the 168 published Czech scarcity quarters. The official prosumer unit delivered 10.70 GWh in 11 of the 42 source scarcity hours, from 26 through 30 January. The pilot offer did not activate in January. See `electrolyzer-source-case/annual-2050-czech-january-paired-audit.json` and `electrolyzer-source-case/czech-january-published-adequacy-diagnostic.json` in `thermal-fixed-reductions/`.

During those 42 scarcity hours the official Czech market imported 6,441 MW, the sum of the five directional import limits. The sensitivity averaged 6,430.81 MW, with almost all of the difference on the Slovak corridor. The published flows stayed within the imported corridor limits. Compared with the published dispatch in the same hours, the sensitivity averaged 147 MW more Czech gas generation, 82 MW more hydro discharge and generation, and 101 MW more utility battery discharge. Nuclear output matched at 5,415 MW. The corridor and generation checks point to domestic dispatch, storage and thermal availability for further calibration. See `electrolyzer-source-case/czech-january-scarcity-corridor-audit.json` and `electrolyzer-source-case/czech-january-scarcity-generation-audit.json`.

The demand-response bands with daily activation limits below 24 hours provide 18.13, 26.72, 32.35 and 37.71 GW of installed capacity in 2030, 2035, 2040 and 2050. In 2050 they include 21.94 GW in UK00 and 8.03 GW in FR00. Use the updated `tyndp-supply` import for each planning anchor, then add `--daily-demand-response` to `tyndp-scenario` to include their published hourly availability, activation prices and daily limits. The run treats the dated source profile as UTC. Every quarter with more than 0.000001 MW of dispatch consumes one full quarter of the band’s daily limit. Committed use carries across windows and saved checkpoints, then resets at UTC midnight. Mixed-integer windows enforce the time limits with discrete operating modes and report the dispatch objective gap under a 0.01% relative tolerance. [PEMMDB demand-response fields](https://eepublicdownloads.blob.core.windows.net/public-cdn-container/clean-documents/sdc-documents/ERAA/ERAA_2025/ERAA2025%20_%20TYNDP2026%20Data%20Collection%20Guidelines.pdf)

The 2050 paired stress replay started both cases from the same archived storage position at 23:00 UTC on 17 December and committed 384 quarters. The added bands delivered 134.34 GWh. Independent archive checks verified all 105 band-days, both market and storage balance, and zero artificial balancing. Unserved energy fell from 182.41 to 1.93 MWh. UK00 activation rose from zero to 112.11 GWh compared with 99.66 GWh published for the same hours. Four windows required integer repricing. The maximum objective bound gap was 232,969.80 EUR across the 48-hour optimizations. See `tyndp-daily-demand-response/stress-2050-paired-audit.json` and the paired archive receipts under `tyndp-daily-demand-response/`.

The scenario builder also enables an LP check for proposed activation schedules. It accepts a schedule when each time limit and storage mode is feasible and the objective is within 0.01% of the lower bound. Other windows use the mixed-integer solver. In the 2050 stress replay this check certified all four windows, retained the same 134.34 GWh of limited activation and 1.93 MWh unserved energy, and reduced the largest objective gap to 40,142.12 EUR. Independent audits confirmed 14 binding band-days, all 384 quarters and zero artificial balancing. The retained-water case with duration limits also passed separate 192-quarter checks across the January phase changes in 2030, 2035, 2040 and 2050. See the input receipts and the audit files under `tyndp-daily-demand-response/`.

When input quarters repeat within each hour and the remaining response limits cover whole hours, the hourly LP can now certify a feasible quarter-hour schedule under the same tolerance. It checks every reconstructed storage quarter and every activation limit. The paired 5–13 February 2050 replay used hourly certification in five of eight windows and took 211 seconds in this run, compared with 275 seconds for the earlier quarter-hour dispatch. Both cases served all modeled load with zero artificial balancing, delivered 218.36 GWh from the limited bands and reached the duration ceiling on 20 band-days. EU27 price MAE was 97.32 and 97.42 EUR/MWh, respectively. See `thermal-fixed-reductions/february-all-three-hourly-certified/` and its KPI receipt.

On the same December stress quarters, the common 32-zone EU27 native-load-weighted price MAE fell from 59.08 to 51.79 EUR/MWh. The modeled common-weight mean fell from 107.30 to 93.25 EUR/MWh, compared with the published mean of 126.35 EUR/MWh. The conditional stress replay tests the new constraints and leaves the annual and continuous price comparisons open. See `stress-control-kpi/kpi.comparison.json` and `stress-lp-screen-kpi/kpi.comparison.json` in the experiment directory.

The duration-only annual replay committed all 8,640 quarters from 1 January through 31 March 2050. This prefix matched the archived biofuel control on all scored quarters and used the same official native-load weights. The duration-limited bands delivered 1.87 TWh and reached their daily limit on 175 band-days. Modeled unserved energy fell from 6.94 to 6.52 GWh, and the common-weight EU27 price MAE rose from 50.37 to 51.82 EUR/MWh. Both cases used zero artificial balancing over the quarter. These are first-quarter results from the annual comparison. See `annual-work-in-progress-first-quarter-comparison.json`.

The first-half comparison extends the same pair through 30 June 2050, covering 17,376 committed quarters. The duration-limited bands delivered 4.18 TWh and reached their daily limit on 384 of 3,801 band-days. Unserved energy fell from 7.59 to 7.17 GWh, both cases used zero artificial balancing, and EU27 price MAE rose from 38.37 to 39.13 EUR/MWh under the same official native-load weights. See `annual-work-in-progress-first-half-comparison.json` for the committed payload hashes and matched comparison.

The first-half case with all three corrections delivered 4.18 TWh of duration-limited response and had 39.15 EUR/MWh EU27 price MAE on the same quarters. Unserved energy was 26.36 GWh, compared with 7.17 GWh in the duration-only case, with zero artificial balancing in both. The increase was 9.57 GWh in ITN1, 5.12 GWh in ITCN and 4.50 GWh in NOS3, concentrated on 30 January and 2, 16, 18 and 19 February. The published hourly case reports zero unserved energy for Italy and NOS3 in the first half. See `annual-work-in-progress-first-half-three-way-comparison.json` and `annual-first-half-adequacy-error-attribution.json`.

Both cases completed all 35,040 quarters of calendar 2050 UTC. Across the 116-node market, the archived biofuel control, duration-only case and duration-plus-thermal-and-prosumer case recorded 41.04, 8.81 and 37.62 GWh of unserved energy, respectively. Their 32-zone EU27 native-load-weighted price MAEs were 35.60, 35.94 and 36.08 EUR/MWh, and the same weights gave modeled mean prices of 51.15, 48.11 and 48.46 EUR/MWh versus the published 70.58 EUR/MWh. Each of the two new cases passed independent market and storage balance checks with zero artificial balancing. Their limited bands delivered 8.450 and 8.445 TWh across all modeled areas, reaching their duration limits on 781 and 782 of 7,665 band-days. See `annual-2050-lp-screen/` and `thermal-fixed-reductions/annual-2050-calibration-case/` for the balance, duration and KPI receipts.

An independent aggregation reproduced the three annual price MAEs from the committed windows and attributed the error under the same official native-load weights. In the thermal-plus-prosumer case, December, January and February accounted for 40.50% of total absolute price error. The largest contributions came from DE00 at 14.65%, CZ00 at 12.61%, FR00 at 10.73% and FI00 at 10.18%. Czech quarters with published prices of at least 2,800 EUR/MWh contributed 8.55% of the total. See `annual-2050-price-attribution.json` for the source and archive hashes and the monthly and zonal breakdown.

A four-case replay of 15–21 February 2050 used the same archived opening stocks, duration limits and market network. Adding just the thermal reductions increased market unserved energy from 7.84 to 17.87 GWh. Changing only the allocation of Italian prosumer exchange gave 4.96 GWh. Applying both changes gave 15.85 GWh, including 8.72 GWh in ITN1 and 3.91 GWh in ITCN. At 18:00 UTC on 16 February, ITN1 gas output reached its reduced 16.54 GW limit, and the combined case served 3.83 GW less than modeled demand. All four 576-quarter archives passed the balance and duration audits with zero artificial balancing. See `thermal-fixed-reductions/february-late-shortfall-factorial/factorial-audit.json`.

At the two analyzed Italian evening peaks, aggregate market demand matched the official workbook within 1 MW and weather-derived wind availability matched published wind dispatch within 5 MW. The modeled market dispatched 38.92 and 35.69 GW of wind at those hours, while the reference dispatched 43.03 and 39.74 GW. The modeled utility-scale battery fleet and the workbook both give 20.32 GW of power and 153.89 GWh of stored-energy capacity. Modeled battery output was 5.23 and 4.80 GW, compared with 13.95 and 13.41 GW in the published case. Across the six days, the modeled fleet charged 330.15 GWh compared with 652.28 GWh in the reference. At 85% round-trip efficiency, the reference’s aggregate battery dispatch needed at least 45.33 GWh in opening stock, and the pilot carried 38.95 GWh. This national energy calculation leaves the reference’s zonal state and charging schedules unverified. See `thermal-fixed-reductions/february-late-shortfall-factorial/italian-battery-energy-feasibility.json`, the Italian storage and corridor snapshots, and the published wind checks in the same folder.

A replay with 6.38 GWh of additional opening battery energy reduced six-day market unserved energy from 15.85 to 14.60 GWh. A separate sensitivity used a hypothetical 150 GW envelope at the 13 internal Italian corridors and produced 4.56 GWh. Applying both changes produced 4.92 GWh. These are replay sensitivities. The official NT+ 2050 WS091 hourly results guide and Italian workbook publish country-level market batteries and exchanges between countries. The zonal charging and internal Italian exchanges for 15–21 February 2050 remain unavailable in that release. See `february-late-shortfall-factorial/battery-and-transfer-sensitivity/` and `data/raw/tyndp-2026/model-results-readme-download-receipt.json`. [Model results data guide](https://2026-data.entsos-tyndp-scenarios.eu/output/model-results/README.docx)

The official `P2G_emarket_template.xlsx` workbook provides dated grid-connection limits. The earlier market-demand split exceeded ITN1’s 2.72 GW limit in 4,698 hours of 2050 WS091, including 8.40 GW of assigned load at 18:00 UTC on 16 February. The `tyndp-reference` importer now records rated power from `P2G.zip`. The scenario builder assigns published aggregate electrolyzer load by these connection shares where the complete zone set and national capacity support the hourly series. At the February peak, ITN1 receives 1.92 GW and Italy’s published total stays at 14.14 GW. The 2030, 2035 and 2040 dashboards already identify the zones. See `electrolyzer-source-case/italian-grid-capacity-and-allocation-audit.json`. [TYNDP national-trends inputs](https://2026.entsos-tyndp-scenarios.eu/download/)

The revised allocation passed the balance and duration audits on 5–13 February (768 quarters) and 15–21 February (576 quarters), using exclusive UTC ends. The first replay served all modeled load. The second started from the same storage stocks as the four-case replay above and reduced market unserved energy from 15.85 to 4.11 GWh. Both used zero artificial balancing. EU27 native-load-weighted price MAE remained 97.16 and 85.02 EUR/MWh over the two windows. The calibrated annual comparison is still open. See `electrolyzer-source-case/early-february/`, `electrolyzer-source-case/late-february/` and the matching `*-kpi/` folders.

The first 17,376 committed quarters of the standalone annual replay cover 1 January through 30 June 2050 UTC. On the same quarters and official native-load weights as the earlier combined case, the revised electrolyzer allocation reduced market unserved energy from 26.36 to 0.73 GWh and EU27 price MAE from 39.15 to 38.33 EUR/MWh. The reductions were 13.92 GWh in ITN1, 7.21 GWh in ITCN and 4.50 GWh in NOS3. Both cases used zero artificial balancing. The revised case delivered 4.18 TWh from duration-limited bands and passed checks on all 3,801 band-days. The modeled common-weight mean was 39.36 EUR/MWh compared with the published mean of 71.25 EUR/MWh. See `electrolyzer-source-case/annual-2050-first-half-electrolyzer-comparison.json` for the committed payload hashes and regional changes.

The annual and continuous replays for the revised allocation use the hashed inputs in `thermal-fixed-reductions/electrolyzer-source-case/scenario-overlays-receipt.json`. In the continuous input, the only changed profiles are electrolyzer loads in seven Italian bidding zones in the 2050 phase. The continuous replay carries its own storage state through the transition. The standalone annual replay covers the full UTC year for comparison with the NT+ dashboard.

The revised continuous replay matched the preceding hourly-certified case byte for byte for the opening 90 daily windows from 3 December 2026 at 23:00 UTC through 3 March 2027 at 23:00 UTC exclusive. The partial audit covers 8,640 committed quarters. See `thermal-fixed-reductions/electrolyzer-source-case/continuous-first-90-day-prefix-audit.json`.

A four-window comparison for 5–9 February 2050 started the certified demand-response solve with the fractional daily-duration constraint. It avoided five linear solves and took 51.01 seconds versus 70.53 seconds for the control. Both runs wrote byte-identical compact dispatch archives for all 384 quarters. Independent checks found zero artificial balancing or unserved energy, 110.45 GWh of limited activation, and identical EU27 price MAE. The production solver falls back to the original physical dispatch path if the first relaxation fails. See `thermal-fixed-reductions/duration-relaxation-first/` for the timing, dispatch and KPI receipts.

A repeat through the production command matched the earlier compact dispatch archive byte for byte for 15–21 February 2050 UTC, including its 576 quarters, 139.31 GWh of limited activation, 4.11 GWh of unserved energy and 85.02 EUR/MWh EU27 price MAE. The production replay also passed the independent balance, storage and activation-duration checks. All 112 tests passed, including the fallback when the initial relaxation cannot solve. See `thermal-fixed-reductions/electrolyzer-source-case/late-february-relaxation-first/`.

```powershell
$case = 'outputs/pilot/verification-2026-12-04/tyndp-daily-demand-response/thermal-fixed-reductions/electrolyzer-source-case'
python -m euroenergy scenario --inputs "$case/annual-2050.json" --output "$case/annual-2050-recheck" --start 2050-01-01T00:00Z --end 2051-01-01T00:00Z --compact --no-cache
python -m euroenergy scenario --inputs "$case/continuous.json" --output "$case/continuous-2026-2050-recheck" --start 2026-12-03T23:00Z --end 2050-12-31T23:00Z --compact --no-cache
```

The combined configuration carries the fixed thermal reductions, duration-limited demand response and retained-water assumptions across all six planning anchors. Its 2050 phase check committed 288 quarters in 120 zones, served all modeled load and used no artificial balancing. The duration audit verified 84 band-days and 44.55 GWh of limited activation. See `thermal-fixed-reductions/continuous-source-case/retained-water-and-daily-response.receipt.json` and `thermal-fixed-reductions/integrated-transition-2050/` in the experiment directory.

The continuous configuration with the hourly prosumer allocation assembled through the normal importer. Its January 2050 phase check passed the market, storage and activation-duration audits for all 192 quarters in 120 zones, with zero unserved or artificial energy. It dispatched 43.46 GWh from the duration-limited bands. The same configuration is the input for the revised full-horizon run.

The continuous demand-response replay committed 480 quarters from 29 December 2029 at 23:00 UTC to 3 January 2030 at 23:00 UTC. Its market and storage balance checks passed with zero artificial balancing. It dispatched 1.49 GWh from duration-limited bands after entering the 2030 planning case. The archived prior case and the demand-response case each recorded 62.02 GWh of unserved energy, all in NOS3. In the 31 December 10:00 UTC source hour, pilot imports reached the combined 1,900 MW cap and the reservoir held about 0.99 GWh above its modeled minimum at the highest shortfall. See `continuous-work-in-progress-first-tyndp-transition-audit.json`, `continuous-work-in-progress-first-transition-adequacy-comparison.json` and `continuous-work-in-progress-nos3-2030-peak-resources.json`.

From the same archived opening water stock, a 2,016-quarter sensitivity doubled the ERAA 2028 phase’s NOS3 reservoir terminal value from 30 to 60 EUR/MWh. Over the 21-day run, NOS3 unserved energy fell from 174.48 to 167.67 GWh, and the 480-quarter transition within that run fell from 62.02 to 61.11 GWh. The peak remained 1,758 MW. The two archives passed independent balance checks. See `nos3-carryover-recheck/paired-adequacy-comparison.json`.

The ERAA 2025 `HourlyENSData.zip` publishes positive events. The 2028 file has no positive NOS3 WS01 event on 29–31 December across its reported outage draws. The pilot repeats the ERAA 2028 weather case in 2029 and uses bilateral transfer limits. A network-only calculation on the 134 published Nordic flow-based constraints for those source hours yielded maximum NOS3 net imports of 2,051 MW, 1,900 MW and 1,201 MW at 30 December 10:00, 31 December 10:00 and 31 December 23:00 respectively. The calculation fixes advanced-hybrid and evolved DC exchanges to zero and excludes supply constraints. Those values do not establish achievable dispatch imports. The public NOS3 2028 water inputs name `MIN_RES` and `MAX_RES`. The edition’s methodology distinguishes technical hard limits from historical trajectories that can be softened during scarcity. Its exact technical series and applied NOS3 trajectory penalties for the 2028 WS01 end-of-December hours are absent from the inspected inputs. See `eraa-2025-nos3-ens-reference-coverage.json`, `eraa-2025-nordic-nos3-network-envelope.json` and the archive receipts in `data/raw/eraa-bridge/`. [ERAA 2025 modelling data](https://www.entsoe.eu/eraa/2025/modelling-data/) · [Published loss-of-load results](https://www.entsoe.eu/eraa/2025/reports&results/) · [Reservoir constraint methodology](https://www.acer.europa.eu/sites/default/files/documents/Individual%20Decisions_annex/ACER-Decision-06-2026-ERAA-2025-Annex-Ic-Methodology.pdf#page=17)

Allowing the 12 advanced-hybrid exchanges within their dated ERAA 2028 NTCs and bounding the evolved DC variables increased those network-only envelopes to 2,695 MW, 2,544 MW and 1,920 MW respectively. At the peak-shortfall source hour, the network-only peak allowed about 644 MW of additional imports above the pilot’s 1,900 MW ceiling. The pilot would have needed 1,758 MW to serve the remaining load with the same local generation. A sensitivity with looser evolved-link bounds added less than 1 MW at all three hours. See `eraa-2025-nordic-nos3-network-envelope-with-external.json`. [ERAA 2025 flow-based workbook](https://eepublicdownloads.blob.core.windows.net/public-cdn-container/clean-documents/sdc-documents/ERAA/ERAA_2025_FBDomains.zip)

A second 2,016-quarter sensitivity evaluated NOS3’s published minimum in the first source hour of each week. The hard weekly case reproduced the continuous hard minimum’s 174.48 GWh of unserved energy. A soft weekly case with an assumed penalty of 3,500 EUR/MWh at the checkpoint reduced the result to 2.23 GWh. Minimum stored energy stayed 2.35 TWh above a conservative proxy derived from the earlier ERAA 2026 technical minimum. Both replays passed the balance audits with zero artificial balancing. The NOS3 technical minimum and applied trajectory penalty for 2028 WS01 still need direct evidence before changing the calibrated inputs. See `nos3-carryover-recheck/weekly-trajectory-sensitivity/paired-weekly-trajectory-comparison.json`. [Reservoir constraint methodology](https://www.acer.europa.eu/sites/default/files/documents/Individual%20Decisions_annex/ACER-Decision-06-2026-ERAA-2025-Annex-Ic-Methodology.pdf#page=17)

NVE’s measured NO3 fill history shows 44.51% in ISO week 51 and 42.14% in ISO week 52 of 2010, compared with ERAA 2028 source levels of 53.5% and 49.2% for source weeks with those numbers. One of the 31 measured years through 2025 went below each source level. NVE uses ISO weeks and its own historical reservoir coverage. This gives observed context for the seasonal minimum. See `nve-nos3-reservoir-observed-seasonal-context.json` and the three source checksums in `data/raw/nve/nos3-reservoir/download-receipt.json`. [NVE reservoir statistics API](https://api.nve.no/doc/magasinstatistikk)

A third sensitivity used the smaller of the published floor and NVE’s published 20-year minimum fraction for the matching week numbers, with the original profile timing. In the 2,016-quarter replay, NOS3 unserved energy was 113.37 GWh and whole-market unserved energy was 114.61 GWh. Within the first TYNDP transition it produced 33.50 GWh of NOS3 unserved energy. The independent audit found zero artificial balancing. This sensitivity applies NVE’s measured seasonal fractions to the planning model’s reservoir size. See `nos3-carryover-recheck/weekly-trajectory-sensitivity/nve-historical-floor-verification.json`.

The two continuous cases with revised supply and demand response had identical payloads for all 1,123 windows before their lookahead reached the first TYNDP phase. The common ERAA bridge spans 107,808 committed quarters up to 30 December 2029 at 23:00 UTC. See `continuous-through-eraa-bridge-common-prefix.json` for the matched payload and input hashes.

Both continuous cases then passed independent balance and duration checks for the same 480 quarters across the actual January 2030 transition. Their NOS3 opening reservoir states and unserved energy matched, with 62.02 GWh unserved in each case. Each dispatched 1.49 GWh from the duration-limited bands, met all 72 band-day limits and used zero artificial balancing. See `continuous-paired-first-tyndp-transition-audit.json`.

```powershell
$root = 'outputs/pilot/verification-2026-12-04/tyndp-daily-demand-response/thermal-fixed-reductions/prosumer-sources'
python -m euroenergy scenario --inputs "$root/normal-continuous/retained-water-revised-supply-and-prosumer.json" --output "$root/continuous-2026-2050-hourly-certified" --start 2026-12-03T23:00Z --end 2050-12-31T23:00Z --compact --no-cache
```

```powershell
$root = 'outputs/pilot/verification-2026-12-04/tyndp-daily-demand-response'
python -m euroenergy scenario --inputs "$root/stress-lp-screen.json" --output "$root/stress-lp-screen-replay" --start 2050-12-17T23:00Z --end 2050-12-21T23:00Z --compact --no-cache
```

The supply import now prices the source biofuel share separately. It applies the reported custom biofuel price where available, uses the primary fuel price as the documented fallback, and prices carbon on the fossil share. Where a workbook gives separate unit counts for a mixed fleet and only one aggregate generating capacity, the importer assigns MW by unit-count share. Total nameplate MW remain fixed. Across the four anchors, the affected capacity was 10.21, 6.96, 5.49 and 4.79 GW. In the Dutch 2050 1,580 MW group reported with 100% biofuel, the offer fell from 405.26 to 35.42 EUR/MWh. The dated supply tables and exact case inputs are in `tyndp-2050-biofuel-reference/`. [PEMMDB secondary fuel guidance](https://eepublicdownloads.blob.core.windows.net/public-cdn-container/clean-documents/sdc-documents/ERAA/ERAA_2025/ERAA2025%20_%20TYNDP2026%20Data%20Collection%20Guidelines.pdf)

A paired experiment completed all 35,040 quarters of 2050 with the retained-water assumptions. The revised case reduced EU27 unserved load from 51.15 to 41.04 GWh. Dutch biofuel generation rose from zero to 4.13 TWh, compared with 9.55 TWh in the published hourly case. EU27 native-demand-weighted price MAE was 35.61 and 35.60 EUR/MWh, respectively. The modeled common-weight annual mean fell from 54.36 to 51.15 EUR/MWh, compared with 70.58 EUR/MWh in the reference. Both archives passed the market and storage balance checks with zero artificial balancing. The remaining annual price and adequacy errors keep calibration open. See `tyndp-2050-biofuel-reference/full-year-paired/` and `tyndp-2050-biofuel-reference/biofuel-generation-comparison.json`.

The normal `tyndp-scenario` command assembled the corrected source tables with the 2026 and 2028 ERAA bridge and all four TYNDP anchors. The resulting 120-zone case keeps the previous demand, exchange, storage and terminal-water inputs and adds eight mixed-fleet biofuel offers. Separate four-day replays across the January 2030, 2035, 2040 and 2050 phase changes each completed 384 quarters. Independent balance checks verified those windows. The corrected full-horizon input and its source receipts are in `tyndp-2050-biofuel-reference/continuous-supply-case/`. The annual biofuel comparison and these transition checks cover the revised assumptions. The full-horizon archive audits above refer to the earlier continuous cases.

The annual KPI command accepts either a standalone calendar-year archive or a continuous archive containing the full requested UTC year. It selects UTC quarter-hours across commit windows and excludes 29 February from the source weather-year match. The existing 2040 replay retained the same 35,040 matches and reproduced its annual and hourly scores with this selection logic. The standalone 2050 archive includes the final UTC hour required by the annual benchmark. For the continuous pilot ending at Berlin midnight, use `tyndp-kpi --overlap-only` to match 2050 prices over the shared quarters. This reports the exact benchmark window and places the workbook's full-calendar-year figures in a separate field. A two-day check with windows starting at 23:00 UTC matched all 192 quarters and all 49 published price zones.

```powershell
foreach ($year in 2030, 2035, 2040, 2050) {
    $coverage = @()
    if ($year -eq 2050) { $coverage += '--overlap-only' }
    python -m euroenergy tyndp-kpi --scenario-dir "$root/eraa-tyndp-2050-continuous-resumable" --inputs "$root/eraa-tyndp-2050-weekly-checkpoint-case/scenario.json" --workbook 'data/raw/tyndp-2026/NT+_KPI_Dashboard.xlsx' --hourly-reference "$root/nt-plus-hourly/tyndp-hourly-$year/official_hourly.npz" --year $year --output "$root/eraa-tyndp-2050-continuous-kpi-$year" @coverage
    python -m euroenergy tyndp-kpi --scenario-dir "$root/eraa-tyndp-2050-retained-water-recovered" --inputs "$root/eraa-tyndp-2050-retained-water-case/scenario.json" --workbook 'data/raw/tyndp-2026/NT+_KPI_Dashboard.xlsx' --hourly-reference "$root/nt-plus-hourly/tyndp-hourly-$year/official_hourly.npz" --year $year --output "$root/eraa-tyndp-2050-retained-water-continuous-kpi-$year" @coverage
}
```

All 111 tests passed, including full-quarter counting for partial demand-response dispatch, hourly and quarter-hour LP certification, preservation of a partially used daily limit across a checkpoint, and apportionment of prosumer exchange and electrolyzer load. The two original metered-flow comparisons also reproduced their previous results. The price-driver replay reproduced all five CSVs and its summary byte for byte across 672 quarters and 33 areas. The rechecks and receipts are under `tyndp-daily-demand-response/`.

The forecast development checks with the restrictive evaluation window reproduced the prior metrics and kept the acceptance period untouched. See `de-lu-input-only-checkpoint-preflight.json` for the latest price-revision and auction-input check. It reported no eligible auction quarters and no original price revisions. It left the evaluation file closed. The 13 April–10 May 2026 holdout remains sealed.
