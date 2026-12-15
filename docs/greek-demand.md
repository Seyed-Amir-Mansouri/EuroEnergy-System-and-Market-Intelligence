# Greek demand resolution and Bulgaria–Greece exchange

The [March development replay](benchmarks/march-2026-greek-load.json) recovered 671 Greek quarter-hour loads and reduced the number of interpolated inputs from four to one. The native series improved European price MAE by less than €0.001/MWh while generation and exchange errors increased. **Keep the original 47-area reference.** Retain the native series for further studies of load shape and commercial exchange. This experiment used no independent evaluation weeks or forecast acceptance data.

## Controlled comparison

The [national comparison](source-inventory.md#independent-checks-of-national-load-gaps) showed that Greece's archived hourly load is the first quarter of each complete hour in 16–29 March 2026. A separate [ENTSO-E Transparency Platform](https://transparency.entsoe.eu/) A65/A16 request for Greece for 23–29 March 2026 UTC returned 671 quarter-hours. They agree exactly with the corresponding fortnightly archive. Both captures omit 29 March 01:00–01:15 UTC. The report retains the XML and receipt hashes, identity, resolution and missing interval.

Each case uses the [same reference](european-price-evidence.md) across 47 market areas, 92 corridors and 672 quarters. Only the Greek demand column changes. All offers, limits, fixed exchanges, other loads and the preceding week's calibration remain fixed.

- The original reconstruction repeats the first quarter in each hour. At the missing hour it interpolates the four absent values.
- The hourly mean case interpolates only the missing 15 minutes using the two adjacent quarters. It repeats each four-quarter average for the hour.
- The native case applies the same one-quarter interpolation and keeps the remaining 671 observations. The two alternatives have identical energy in every hour. Both raise Greek demand from 929,696.00 to 931,181.88 MWh for the week.

The control reproduced every original simulated price and matched generation and exchanges within 1.4 × 10⁻¹¹ MW. The two builds reproduced all nine market exports byte for byte. The price panel contains 25,536 observations across 38 zones and 11,424 domestic spreads across 17 pairs. Generation uses 197,049 observed values by country and fuel. Commercial exchanges use 18,144 values for 27 freely cleared borders.

| Demand | European price MAE (€/MWh) | Greek price MAE (€/MWh) | Spread MAE (€/MWh) | Generation MAE (MW) | Exchange MAE (MW) | Clearing time across two runs (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Original | 44.10482 | 42.20982 | 18.78216 | 334.2608 | 1,393.0172 | 9.00, 8.62 |
| Hourly mean | 44.10106 | 42.20086 | 18.78216 | 334.2650 | 1,393.2001 | 8.55, 8.69 |
| Native | 44.10410 | 42.20488 | 18.78172 | 334.2708 | 1,393.3404 | 8.84, 8.58 |

Every case left 38,471.79 MWh unserved, used no artificial supply and absorbed 951.68 MWh artificially. The maximum recomputed balance error was below 3 × 10⁻¹¹ MW. Excluding the entire affected hour leaves 668 quarters. The small price improvement and the generation and exchange regressions persist in both alternatives.

## Border diagnosis

The same archive contains separate directional A09/A01 day-ahead schedules and A11/A66 metered flows. All five requests returned HTTP 200. Only load enters the new case inputs. Comparison data enter after clearing. The report nets each pair with Bulgaria to Greece positive. It compares all 672 schedules at native resolution and averages the modeled exchanges over each of 168 complete metered hours.

| BG to GR exchange | Mean (MW) | Quarters opposite to schedule | MAE vs schedule (MW) | Mean absolute difference from meter (MW) |
| --- | ---: | ---: | ---: | ---: |
| Original | +589.64 | 314 | 1,269.34 | 1,093.84 |
| Hourly mean | +592.53 | 314 | 1,271.64 | 1,091.18 |
| Native | +590.75 | 311 | 1,270.43 | 1,090.14 |

Day-ahead schedules averaged −504.61 MW and metered flows −201.71 MW. The average absolute difference between hourly schedules and metered flows was 628.59 MW. The national commercial observations differed from the schedule by 102.71 MW MAE. These quantities measure different processes. The meter column compares a market result with a physical measurement. This experiment did not solve a new nodal power flow.

All schedules fell inside the original ±1,672 MW limit. The original model reached the positive limit in 200 quarters and the negative limit in 45. The direction discrepancy persists after correcting Greek load resolution. The result warrants checking the neighboring offers, available transfer capacity and fixed exchanges independently before changing the border model.

The [commercial routing analysis](commercial-routing.md#bulgaria-and-greece) separates the effect of alternative flow paths from that of equally optimal generation. With fixed dispatch, 313 of the 314 opposite quarters must retain the opposite direction.

## Reproduction

Use the [audited March market exports](european-price-evidence.md#reproduction), [national load receipts](source-inventory.md#independent-checks-of-national-load-gaps) and the separate local capture at `data/raw/entsoe/greek-load-march-2026/capture-01`. Use a new output directory.

```powershell
$work = 'outputs/data-foundation/greek-load-reproduction'
python -m euroenergy.greek_load_replay --output "$work/first"
python -m euroenergy.greek_load_replay --output "$work/second"
python -m euroenergy.greek_load_verify --first "$work/first" --second "$work/second" --output "$work/verified.json"
python -m pytest -q tests/test_greek_load_replay.py
```

Compare `verified.json` with the [benchmark](benchmarks/march-2026-greek-load.json) after excluding `timings_seconds`. For a separate new acquisition, set `ENTSOE_API_KEY` and run `python -m euroenergy.greek_load_sources --acquire data/raw/entsoe/greek-load-march-2026/capture-02` with a fresh directory. Review the new receipt separately. Neither the retrieval time nor document revision establishes what was available before an auction.
