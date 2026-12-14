# March 2026 European replay archive audit

## Scope and result

The replay used 16–22 March for calibration and 23–29 March for assessment, in UTC. The [coverage report](benchmarks/march-2026-verified-coverage.json) describes the 47-area configuration and its source checks. The [original nine-case study](italian-replay.md#matched-european-results) remains a separate experiment on 37 directly comparable zones. This follow-up holds three previously studied configurations fixed and checks an expanded set of observations after clearing.

| Configuration | Market areas | Supported | Approximated | Unsupported | Elapsed seconds |
| --- | ---: | ---: | ---: | ---: | ---: |
| National control | 33 | 20 | 24 | 6 | 56.44 |
| Norway, Sweden, Denmark and Italy split | 47 | 38 | 6 | 6 | 61.56 |
| Sweden and Italy split with Terna market load | 42 | 31 | 13 | 6 | 63.50 |

The last three coverage columns count the 50 area codes in the ENTSO-E March price catalog. The inventory also lists Bosnia and Herzegovina, Great Britain and Moldova outside this catalog. Elapsed time includes process startup, clearing, one grid solution and the observation audit. It excludes scoring. These single runs do not establish a speed ranking.

For each of the three configurations, the SHA-256 digests of the clearing, generation, commercial exchanges, grid branches, grid borders and redispatch CSVs matched the archived run. The old run's summary, coverage, price comparison and clearing also matched the [original benchmark hashes](benchmarks/march-2026-europe.json). The new observations therefore changed the comparison perimeter without changing any of the 18 physical or market result files checked.

### Interpretation

The common comparison uses the 47-area case to define 38 directly matched zones and 17 internal spreads. The national and partially split cases use their actual area solutions as proxies for unsplit zones. There are 25,536 zone-quarter and 11,424 spread-quarter pairs. A second comparison removes the union of ten intervals with artificial balancing across all three runs. The remaining 662 quarters give the same rankings.

The Sweden and Italy configuration has the smallest errors for prices, spreads and country-level generation by fuel. The national control has the smallest commercial exchange error. Splitting all four countries improves prices and generation over the national control but worsens spreads and exchanges. Keep the 47-area case for its geographic detail and retain both controls. These development results do not settle the choice for independent periods.

Each run still has 38,471.79 MWh of unserved energy and 951.68 MWh of artificial absorption. Recomputed zonal balance residuals are below 4 × 10⁻¹¹ MW. A small balance residual only shows that the accounting closes with those adjustments included. See the [Italian](italian-replay.md#grid-treatment), [Nordic](nordic-replay.md) and [Norwegian](benchmarks/march-2026-norwegian-spatial.json) physical checks for the separate meter comparisons. This three-case audit checks the exported grid snapshot at 12:00 UTC on 23 March. It does not extend that snapshot to a week of metered validation.

## Source register and gaps

The input window starts at 00:00 UTC on 16 March 2026 and ends at 00:00 UTC on 30 March, exclusive. The [base archive](data-sources.md) manifest SHA-256 is `db90bc7241e4e6e9ba7d5f617006a7dc682e63c70ef7088ec009d1b186d2556a`. Each replay with an archived manifest verifies the expected request for each area, raw file digest and grid publisher checksums. The local `base_sources.json` records 115 available and 11 unavailable inputs. Its schema distinguishes file times from publication evidence. The scorecard verifies the files again. The audit applies to the base archive. Country-specific registry, settlement and meter archives retain their separate receipts.

All 110 available time-series files contain the expected delivery starts at their recorded cadence. The public-power files contain 6,722 null native values across 11 countries, including 8 load readings and 3,712 readings in fuel categories used by the offer model. The remainder includes auxiliary series such as shares and consumption. Null readings do not establish zero generation. The original model's handling of missing observations is unchanged. The comparison excludes missing observations from the generation score.

| Energy-Charts dataset for the full input window | Failed requests | Effect and alternative |
| --- | --- | --- |
| `price` | GR and IT-Sicily returned repeated HTTP 429 responses | The pinned ENTSO-E extract supplies both. The earlier Italian split already used it for Sicily. |
| `price` | AL, BA, GB, MD, MK and XK returned HTTP 400 | ENTSO-E supplies hourly MK and XK. Albania is grid-only. BA, GB and MD have no suitable price series here. |
| `public_power`, `cbet` | AL returned HTTP 400 on both endpoints | No Albanian market balance. Retain the grid and flag the commercial data gap. |
| `public_power` | UA returned HTTP 404 | Ukraine remains grid-only. The available UA-IPS price response is in UAH/MWh and excluded from EUR comparisons. |

**Reuse review is open.** Of 41 archived Energy-Charts price responses, 26 carry a private and internal use notice covering raw and derived data. The other 15 identify SMARD and CC BY 4.0. The report lists each response under `source_quality.base_price_notices`, including excluded UA-IPS. Check the original response and [provider terms](https://api.energy-charts.info/) before distribution or commercial use. Review existing published figures and their inputs before further dissemination. Keep the archived files, native price exports and detailed comparison results local. Corroboration against a second provider does not change the terms of a retained series.

### Native price evidence

- The [ENTSO-E 12.1.D r3.1 file](https://transparencyplatform.zendesk.com/hc/en-us/articles/47308268140689-EnergyPrices-12-1-D-r3-1) has SHA-256 `52a073fc8220a2ce0c544b5b79534b51419624d3e54d9266219a13aeca3d4b07`. The selection uses day-ahead BZN records in EUR/MWh, sequence 1 for AT and DE-LU and unnumbered records elsewhere. This selection is specific to this archive. Every retained series must cover the native clock exactly once, with the expected EIC, unit, instance and update timestamp.
- The [Energinet DayAheadPrices](https://www.energidataservice.dk/tso-electricity/DayAheadPrices) response has SHA-256 `175dce0da27f1e61275640d266f3677be499be542ca748f988be35920b901d14`. The [API query](https://www.energidataservice.dk/guides/api-guides) uses local times from 16 March 01:00 to 30 March 02:00, spanning Denmark's clock change. Both DK1 and DK2 have 1,344 observations. The importer cross-checks each UTC timestamp with Copenhagen local time and validates both sources against the retained series. A revised download requires review before reuse.
- The national control checks all 40 EUR price files against the catalog and gains GR, IT-Sicily, MK and XK. The 47-area case compares 34 Energy-Charts series, reuses seven Italian catalog series and gains GR, MK and XK. The same Italian file provides no independent cross-check. The importer preserves the existing series only when every difference is below €0.005/MWh.
- The local native export contains 54,096 observations from 39 quarter-hourly and five hourly series. CH, IE(SEM), ME, MK and XK retain hourly resolution even where quarter-hour timestamps repeat a price. The Irish model covers only part of the all-island market. Serbia has nominal quarter-hour data with no within-hour price variation. All six are approximations. The unsupported catalog entries are AL, CY, IT-SACOAC, IT-SACODC, NO2NSL and UA-IPS.
- Of those native records, 1,720 carry an update after delivery began. An update does not establish a price change or the first publication time. These observations are retrospective only. The [DE-LU preflight and holdout rules](pilot-validation.md) remain unchanged. The [reserved July and November windows](replay.md#independent-historical-checks) remain separate.

### Dispatch comparison

The audited `european-compare` report checks each offer, corridor and area for complete quarter-hour keys, finite values and feasible bounds. It recomputes generation plus net imports, unserved demand and artificial supply, less demand and artificial absorption. It reconciles diagnostics and aggregate adjustments to the replay summary.

Generation is compared across 297 common country and fuel pairs, using 197,049 nonnegative measured values. Negative net output cannot identify gross generation. Norway's additional “Others” offer has no matching control. The separate 132,904-observation comparison excludes wind, solar, marine and run-of-river hydro, where realized production can set availability. All scores remain retrospective. Native values coarser than a quarter-hour are held only inside their delivery period.

Commercial exchange uses 27 common directed corridors and 18,144 paired observations. It excludes fixed schedules and missing observations, checks reported values agree across cases and preserves the sign convention from origin to destination. Each case had 17,472 fixed-trade quarters. These exchanges measure commercial schedules separately from physical flows.

## Reproduction

Use the [base archive](replay.md), [Norwegian](zonal-replay.md#reproduction), [Nordic](nordic-replay.md) and [Italian](italian-replay.md#reproduction) setup, including the original March ENTSO-E ZIP, source receipts and crosswalks. The PowerShell commands below reuse their `Invoke-EuroEnergy`, `$common`, `$italianCases` and `$catalog` definitions. Do not refresh the original manifest in place. Later provider snapshots can differ. The Danish command verifies an existing archive or fetches it once.

```powershell
python -m euroenergy.replay_prices --root data
if ($LASTEXITCODE -ne 0) { throw 'Check the source vintage and receipt' }
$study = 'outputs/data-foundation/market-geography/audited-reproduction'
if (Test-Path -LiteralPath $study) { throw 'Choose a new study directory' }
foreach ($case in 'national-eur', 'joint', 'sweden-italy') {
    $options = $common + '--validate-prices'
    if ($case -ne 'national-eur') { $options += $italianCases[$case] }
    $timer = [System.Diagnostics.Stopwatch]::StartNew()
    Invoke-EuroEnergy replay @options --output "$study/$case"
    $timer.Stop()
    $timer.Elapsed.TotalSeconds.ToString([Globalization.CultureInfo]::InvariantCulture) | Set-Content -LiteralPath "$study/$case/replay_seconds.txt" -Encoding ascii
    Invoke-EuroEnergy scorecard --replay-dir "$study/$case" --border-spreads
    Invoke-EuroEnergy replay-coverage --replay-dir "$study/$case" --price-catalog $catalog --output "$study/$case/coverage.json"
}
Invoke-EuroEnergy european-compare --reference "$study/joint" --cases "$study/national-eur" "$study/sweden-italy" --price-catalog $catalog --output "$study/comparison.json"
python -m pytest -q
```

The recorded run is under `outputs/data-foundation/market-geography/audited-march-2026/`. The comparison and its independent rerun over the same exports both hashed to `39cded3ef5c4bfb60c486729b6ce29379c6a9af83f10dec4d035b36e2352d8d3`. Re-solving changes runtime fields. Reacquisition can also change receipt times and hashes. Compare the input digests, measured values, panel membership and physical exports separately.
