# European market and grid replay

## First checkpoint

Reproduce seven days of quarter-hourly market clearing and trace one interval through the physical network. The checkpoint requires an offline example, a run using historical observations, documented source and geographic coverage, and numerical checks for market balance, scheduled exchange bounds, nodal balance, and post-redispatch line ratings.

## Run the replay

Run these commands from the repository root with Python 3.11 or later.

```powershell
python -m pip install -e '.[test]'
python -m euroenergy example
python -m euroenergy download
python -m euroenergy replay
python -m pytest -q
```

The example runs offline. The download command caches the source files and records successful and unavailable requests. The historical replay works offline once the relevant files are cached. The default source window starts on 16 March 2026 at 00:00 UTC. The first seven days provide calibration inputs. The replay covers 23 March at 00:00 UTC through 30 March at 00:00 UTC, exclusive of the end. Use `--grid-interval` to select the quarter-hour for physical flow and redispatch, or `--output` to retain results from different runs.

Use `--day-ahead-exchanges` to fix selected zonal exchanges to published schedules in a historical replay. The CSV needs `utc_start`, `origin`, `destination`, and `exchange_mw` columns, with one row per supplied border per replay quarter. Use explicit UTC timestamps and positive MW from origin to destination. Either orientation is accepted, and negative values represent flow in the reverse direction. Supply `--output` to retain the conditioned replay separately. The summary records the CSV hash and its coverage, and the border export identifies the supplied schedules and retains the original observed reference values.

The [Swiss regional grid replay](swiss-grid-validation.md) extends the physical solve across the study window and compares four Swiss borders with operator records.

| File in `outputs/europe-march-2026/` | Contents |
| --- | --- |
| `summary.json` | Interval, market and grid counts, balance checks, observed comparison metrics, unmet demand, redispatch and archive manifest checksum |
| `coverage.csv` | Represented areas, local delivery time zones, native load resolution, observed price series, grid buses and missing coverage |
| `zonal_clearing.csv` | Quarter-hourly demand, simulated marginal prices, unmet demand and balance residuals by model area |
| `border_exchanges.csv` | Simulated and observed commercial exchange, assumptions about border capacity and provenance of fixed schedules |
| `generation_dispatch.csv` | Simulated offer dispatch, marginal cost and available capacity by country and technology |
| `price_comparison.csv` | Observed and simulated prices with native resolution and the geographic relationship between the observed zone and the model area |
| `grid_branches.csv`, `grid_redispatch.csv`, `grid_borders.csv` | Physical branch flows, bus adjustments and cross-border flows at the selected quarter-hour |

Positive exchange denotes export from the origin to the destination. A quarter-hour at 100 MW represents 25 MWh. The model uses UTC throughout and includes local delivery timestamps for zonal results. Coarser observations are carried forward only within the source interval. A repeated hourly observation therefore contributes four quarter-hour pairs to an error metric.

## How to interpret the results

The price importer accepts explicitly labelled EUR/MWh observations. It lists missing or incompatible units in `summary.json` under `excluded_price_units`. For 23–29 March 2026 the Energy-Charts UA-IPS file contained UAH/MWh. Older exports included those observations under a euro column, with no simulated price. Regenerating the national and both Norwegian zonal cases removed 672 such rows per case and retained every one of the 26,880 EUR/MWh rows. The price and spread scorecards, dispatch, exchanges and grid branch results were byte-identical in each pair. The source files are preserved. No exchange rate was assumed.

- The market clears a linear merit order with fixed demand, technology-level offers and assumed corridor capacities. Price estimates are the HiGHS zonal balance duals. Multiple equivalent marginal prices can exist at an exact tie. Cross-market trades may use observed commercial exchange as a boundary input. Exchange errors exclude those fixed trades.
- The grid stage spreads area demand and generation over mapped substations using equal site weights. It models alternating-current branches with linearized voltage angles and optimizes controllable direct-current connections within rated limits. Redispatch minimizes total adjustment subject to nodal balance and thermal limits. Load shedding and residual imbalances are penalized and reported.
- Short interior load gaps of up to three hours are linearly interpolated and flagged in the interval results. If a fixed trade makes a market interval infeasible, a second solve retains that trade and records any unmodelled supply or absorption needed for balance. The interval stays visible and is excluded from price accuracy statistics.
- Denmark, Italy, Norway and Sweden have national market proxies in this replay. Observed bidding-zone prices within those countries share one simulated national price. The Irish model area is compared with the wider Single Electricity Market as a partial coverage proxy. The matched-area price metric excludes both types of proxy.
- The observed load and renewable production make this a historical reconstruction. The capacity assumptions, redispatch and unmet demand are model outputs. The latter two do not establish that the same actions or supply shortfalls occurred historically.

## One interval in the offline case

The market schedules 60 MW from area A to B. The border constraint binds, so A clears at €20/MWh and B at €90/MWh. The schedule sends 60 MW through B's internal line, which is rated for 20 MW. Physical redispatch reduces generation in A by 40 MW and raises generation at B's load bus by 40 MW. The internal flow falls to 20 MW and all load is served.

## One interval in the historical replay

At 12:00 UTC on 23 March 2026, the reference run cleared its French area at €18/MWh and its aggregated Italian area at €95/MWh. It scheduled 4,504 MW from France to Italy, versus 3,604 MW in the source trading series. The physical solve put 948.1 MW on branch `merged_way/333332920-225+1` before enforcing line ratings. The redispatch solve brought that branch down to its 502.7 MW rating. Across the modelled grid, it increased and reduced generation by about 1,365 MW each. The 17 modelled overloads cleared while all load passed from the market stage to the grid stage was served.

## Reference run results

| Check | Result for 23-29 March 2026 UTC |
| --- | --- |
| Market run | 672 unique quarter-hours per market area, 33 market areas and 69 simulated corridors |
| Source availability | 115 of 126 archived requests succeeded, including all five network files |
| Physical network | 6,737 buses and 9,974 branches across 36 countries |
| Market balance and exchange bounds | Maximum balance residual 2.9e-11 MW. All scheduled exchanges respected their configured bounds. |
| Delivery calendar | The Netherlands has 92 quarter-hours on the local 29 March clock-change day. Automated tests also cover the 100-quarter-hour autumn day. |
| Observed prices | 26,480 matched zone-interval pairs at EUR 66.64/MWh mean absolute error. The 14,564 matched-area pairs averaged EUR 64.48/MWh. |
| Commercial exchange | 28,224 matched pairs on optimized corridors at 1,156 MW mean absolute error |
| Modelled unmet demand | 38,472 MWh of 60.3 TWh modelled demand. Kosovo, Moldova, Switzerland and Ireland accounted for nearly all of it. |
| Physical snapshot at 12:00 UTC on 23 March | 17 overloads before redispatch and zero after. The model adjusted 1,365 MW up and 1,365 MW down, with zero unserved load and a maximum nodal balance residual of 2.8e-7 MW. |

Albania and Ukraine had insufficient market inputs and appear as grid-only in the coverage table. The Great Britain market area used the demand and fuel-generation fallback. The grid outputs cover one selected interval. Published market capacities, finer bidding-zone inputs, and observed grid events are the next validation inputs.

See the [source register](data-sources.md) for units, provenance and data terms.

See the [day-ahead price benchmark](price-benchmark.md) for a comparison with previous-day and previous-week prices on matched intervals.

## European coverage report

The `replay-coverage` command reconciles the replay's country inventory, market areas, grid bus counts, observed prices and matched quarters. It writes one JSON record per country or territory and one per expected or catalogued price zone. Germany and Luxembourg have separate grid and load records and share a single DE-LU price comparison. Grid-only areas and countries outside the reference grid remain visible. Each report includes the SHA-256 hashes of its input files.

Run this example after the [Norwegian development cases](zonal-replay.md#reproduction). The optional [ENTSO-E 12.1.D catalog](data-sources.md#bidding-zone-identifiers-and-native-intervals) adds source metadata for the chosen replay window. It reads identifiers, delivery timestamps, cadence and currency without importing price values. The catalog need not supply the observations used in the replay. Only include a catalog that covers the study window.

```powershell
$runs = 'outputs/data-foundation/market-geography/no-march-2026'
$catalog = 'data/raw/entsoe/prices/2026_03_EnergyPrices_12.1.D_r3.1.zip'
foreach ($case in 'national', 'split', 'reservoir') {
    python -m euroenergy replay-coverage --replay-dir "$runs/$case" --price-catalog $catalog --output "$runs/$case-coverage.json"
    if ($LASTEXITCODE -ne 0) { throw "Coverage failed for $case" }
}
```

The status measures the ability to compare historical quarter-hour prices. It makes no claim about model accuracy, eligibility for forecasting or the completeness of the physical grid.

| Price comparison in the 23–29 March 2026 catalog | National control | Each Norwegian split |
| --- | ---: | ---: |
| Supported with matching geography, complete 15-minute observations and no cadence flags | 19 | 24 |
| Approximated by an area proxy or flagged for cadence or gaps | 21 | 16 |
| Unsupported with no matched price | 10 | 10 |
| Supported zone-quarters after excluding ten diagnostic quarters | 12,578 | 15,888 |

Both split cases gained NO1–NO5. Their 16 approximated areas comprise DK1–DK2, SE1–SE4, six Italian zones, Ireland's SEM, Switzerland, Montenegro and Serbia. The 10 unsupported codes were AL, CY, GR, IT-SACOAC, IT-SACODC, IT-Sicily, MK, NO2NSL, UA-IPS and XK. The report also includes BA, GB and MD from the replay geography outside this catalog, with no price comparison. The country inventory covers 36 grid countries and territories and 13 outside the source grid.

The Energy-Charts price files for Ireland's SEM, Montenegro and Serbia had 15-minute timestamps and one unique price within each of the 168 hours. ENTSO-E reported hourly records for SEM and Montenegro and quarter-hour records for Serbia. The report conservatively flags a series with no variation within any complete hour for review. Constant prices alone do not prove the source resolution. The raw series, original scorecards and counts of observed quarters remain unchanged. The country records separately expose coarser native load inputs and interpolated demand.

## Bidding-zone benchmark

The [Italian and combined European study](italian-replay.md) adds seven Italian market areas. It compares the national and split cases on the same 37 price zones and 17 internal spreads. The [expanded inventory](benchmarks/march-2026-coverage.json) gives the support status of each area.

The [Nordic settlement replay](nordic-replay.md) evaluates separate and joint Swedish, Danish and Norwegian market balances. It includes a comparison against operator observations and a diagnosis of the Danish border model.

The [Norwegian multi-zone workflow](zonal-replay.md) replaces the national area with five market balances, tests separate reservoir offers and compares both cases with the national control.

The reference at commit `978f785` uses one price for each of the four countries below. The table measures the error that remains even if we could choose the best single price after observing every zone. For each quarter, the median of the observed zonal prices minimises the sum of absolute errors. Both columns give every observed zone and quarter equal weight.

| Market | Observed zones | Replay MAE (€/MWh) | Lowest possible MAE with one price (€/MWh) |
| --- | ---: | ---: | ---: |
| Norway | 5 | 32.25 | 26.10 |
| Sweden | 4 | 66.71 | 18.28 |
| Denmark | 2 | 43.48 | 3.49 |
| Italy | 6 | 56.25 | 12.51 |

This diagnostic uses all 672 UTC quarters from 23–29 March 2026, including the ten flagged quarters that the regular price scorecard excludes. All listed observations have native 15-minute resolution. The Italian comparison lacks Sicily. The national price implies zero spread between any two zones in the same country. The observed mean absolute NO5–NO2 spread was €15.90/MWh.

To reproduce the table, run the [historical replay](#run-the-replay) and use the following Python from the repository root.

```python
import pandas as pd

prices = pd.read_csv("outputs/europe-march-2026/price_comparison.csv")
for area, count in {"NO": 5, "SE": 4, "DK": 2, "IT": 6}.items():
    rows = prices.loc[prices.model_market_area == area]
    actual = rows.pivot(index="utc_start", columns="observed_zone", values="observed_price_eur_per_mwh")
    model = rows.pivot(index="utc_start", columns="observed_zone", values="simulated_price_eur_per_mwh")
    assert actual.shape == (672, count) and rows.native_minutes.eq(15).all()
    assert actual.notna().all().all() and model.notna().all().all()
    assert model.nunique(axis=1).eq(1).all()
    best = actual.median(axis=1)
    print(area, (actual - model).abs().mean().mean(), actual.sub(best, axis=0).abs().mean().mean())
```

### Source verification and common dispatch comparisons

The [March archive audit](european-price-evidence.md) adds a native-clock check against ENTSO-E and Energinet, an [area-by-area inventory](benchmarks/march-2026-verified-coverage.json) and a common comparison of generation and commercial exchanges. It also identifies restricted price files. Keep the underlying data and derived results local while reuse rights are under review.

### Independent historical checks

The development week is 23–29 March 2026 UTC. On 14 December 2026 we reserved **6–12 July** and **9–15 November 2026** UTC for independent checks of the multi-zone replay before inspecting their outcomes. Each week starts at 00:00 UTC on Monday and ends at 00:00 UTC the following Monday, with 672 expected quarters. Use the preceding seven days for the reference calibration in each case. Freeze model choices before scoring either week.

The [fixed comparison design](../data/independent-replay-2026.json) records the model choices before opening either week's outcomes. The 47-area reference checks geographic detail against the 33-area national control. A separate 42-area sensitivity splits Sweden and Italy with Terna market load. Its inclusion follows the [March development study](european-price-evidence.md). Keep the results for each independent week separate and do not refit with either week's outcomes.

| Study | Calibration, UTC | Scoring, UTC | Registry and assignment metadata |
| --- | --- | --- | --- |
| March rehearsal | 16–22 March | 23–29 March | Available for the rehearsal |
| July 2026 | 29 June–5 July | 6–12 July | Missing NO, SE, DK, IT and Utsjoki validity |
| November 2026 | 2–8 November | 9–15 November | Missing NO, SE, DK, IT and Utsjoki validity |

The [metadata check](benchmarks/independent-replay-geography-2026.json) tests the coverage of the available registries and country correction. It reads no outcome files. The four registry windows and the electrical correction end at 00:00 UTC on 30 March. Re-establish dated evidence for each independent period before preparing country inputs. The replay now checks that simultaneously active registries agree on shared commercial links and cover both calibration and delivery.

Run the check with the country correction from the [Norwegian setup](zonal-replay.md#reproduction). Use a new output file for each audit. The second command rehearses the fixed comparison against the three March exports produced by the [archive workflow](european-price-evidence.md#reproduction).

```powershell
$plan = 'data/independent-replay-2026.json'
$correction = 'data/raw/pilot-market-geography/norway-march-2026/fingrid-utsjoki/replay-country-assignments.csv'
python -m euroenergy.validation_plan --plan $plan --registries data/norway-market-march-2026.json data/sweden-market-march-2026.json data/denmark-market-march-2026.json data/italy-market-march-2026.json --country-assignments $correction --output "$study/geography-check.json"
Invoke-EuroEnergy european-compare --reference "$study/joint" --cases "$study/national-eur" "$study/sweden-italy" --price-catalog $catalog --plan $plan --output "$study/fixed-comparison.json"
```

The plan pins the input dates, configuration names, split order, offer and transfer settings, grid snapshot, selected country correction, 38 price zones, 17 oriented domestic spreads and 27 common commercial corridors. The March rehearsal reproduced the unrestricted three-case comparison on those same observations. It verifies implemented settings and panel membership. It does not certify the underlying sources or the physical network.

The native price importer is still pinned to the March archive. A File Library reproduction would require the June and July price and capacity files for the first comparison, and November files for the second. The [Web API alternative](#independent-web-api-archives) provides a separate source path. Each period also needs its own base market archive, crosswalks, Norwegian zonal load, generation and schedules, eSett volumes for Sweden and Denmark, Danish production, Terna load and the separate validation meters. The check has not established those inputs for either week.

On 14 December 2026, the [File Library catalog check](benchmarks/independent-replay-entsoe-access-2026.json) found the June, July and November files for both `EnergyPrices_12.1.D_r3.1` and `OfferedTransferCapacitiesImplicit_11.1_r3.1`. The two [catalog requests](https://transparencyplatform.zendesk.com/hc/en-us/articles/38943763721105-How-to-list-folder-content-from-FMS-via-Python) returned HTTP 200. The June download for each dataset returned HTTP 403 without a File Library token. The July and November requests were skipped after each authorization failure. The [download service](https://transparencyplatform.zendesk.com/hc/en-us/articles/36523801579025-How-to-download-file-from-FMS-via-Python) uses separate account authentication. These access checks inspected no prices or capacities. The catalog timestamps describe the file versions and do not establish original publication times.

Compare all cases on identical timestamps and observed zones. Report zonal and spread MAE, generation, commercial exchanges, metered flows, unserved energy, artificial balancing and elapsed time. Report missing observations and diagnostic intervals separately. Keep the validation meters out of model inputs and report any conditioned boundary flows. These weeks are separate from the [Germany–Luxembourg day-ahead forecast holdout](pilot-validation.md#germany-luxembourg-acceptance-period).

### Independent Web API archives

The [offline archive check](benchmarks/independent-replay-entsoe-archives-2026.json) verifies the metadata and records original file hashes for 108 responses obtained from the [ENTSO-E Web API](https://web-api.tp.entsoe.eu/api) on 14 December 2026. Each independent window includes the preceding seven days of calibration. A preliminary NO1 request for 2–15 November UTC timed out after 15 seconds. The subsequent archive collection obtained both complete sets of documents.

| UTC window, end exclusive | A44 price documents | A31 implicit capacity documents | Quarter-hours covered by declared periods per document |
| --- | ---: | ---: | ---: |
| 29 June–13 July 2026 | 38 | 16 | 1,344 |
| 2–16 November 2026 | 38 | 16 | 1,344 |

The collector checks the document type, revision, creation time, contract, origin and destination EICs, unit, auction, sequence, curve type and native 15-minute delivery periods. It clips full local delivery days to the requested UTC window and rejects gaps or overlaps. A44 uses the frozen March price selection. A31 covers both directions of eight Italian links, including both legs of the SACOI transit route. The implicit day-ahead query uses auction type A01 and contract A01. See the [query parameter reference](https://entsoe-apy.berrisch.biz/ENTSOE/market/).

Only the **March development sample** was compared numerically. For IT-Centre-North to IT-North, the Web API's A31 capacities and the archived 11.1 file agreed on all 1,344 quarters from 16 to 29 March UTC. That one-direction cross-check cannot establish equality elsewhere. For July and November, individual points and their coverage remain unexamined. The API response creation time and revision number provide no first-publication guarantee. The XML archives still require a replay adapter and point-level checks before they can replace the File Library inputs.

For acquisition, set `ENTSOE_API_KEY` through the local environment. Existing receipts and raw responses are checked offline and preserved. Use a fresh directory for a new acquisition vintage. Keep the source files and per-request receipts local. The offline audit takes no credentials. It verifies every archived response and writes a new aggregate inventory.

```powershell
$plan = 'data/independent-replay-2026.json'
$prices = 'data/raw/entsoe/independent-prices-2026/capture-01'
$capacities = 'data/raw/entsoe/implicit-web-2026/capture-01'
python -m euroenergy.independent_prices --plan $plan --directory $prices --output "$prices-recheck.json"
python -m euroenergy.independent_prices --plan $plan --kind italian-capacity --directory $capacities --output "$capacities-recheck.json"
python -m scripts.audit_independent_archives --plan $plan --prices $prices --capacities $capacities --output outputs/data-foundation/independent-archive-check.json
```

For the optional development comparison, add `--march-sample data/raw/entsoe/implicit-web-2026/first-check/march_rehearsal.xml` to the last command. The sample is the archived A31 response to the exact request in `march_capacity_check.request`. The [Italian reproduction guide](italian-replay.md#reproduction) identifies the comparison ZIP. A new API request can return a different revision.
