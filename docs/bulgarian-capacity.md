# Bulgarian day-ahead capacity in the European replay

The [23–29 March 2026 comparison](benchmarks/march-2026-bulgarian-capacity.json) replaced fixed symmetric limits on two borders with separate hourly offers by direction. Using both changes reduced the 27-border commercial exchange MAE from 1,393.02 to 1,384.78 MW. Applying the same [minimum gross routing rule](commercial-routing.md) to both configurations reduced the error from 1,225.82 to 1,217.31 MW. Generation improved slightly, but the Greece–southern Italy schedule error increased. Keep the new bounds as a historical development case. The reference and independent studies are unchanged.

## What the capacity records measure

The ENTSO-E Transparency Platform reports [implicit day-ahead offers](https://transparencyplatform.zendesk.com/hc/en-us/articles/16647501527188-Offered-Transfer-Capacities-Implicit-11-1-Day-Ahead) and [explicit nominations](https://transparencyplatform.zendesk.com/hc/en-us/articles/16647441458580-Total-Capacity-Nominated-12-1-B) separately. The [day-ahead commercial schedule](https://transparencyplatform.zendesk.com/hc/en-us/articles/16583853635092-Scheduled-Commercial-Exchanges-12-1-F) includes both types of allocation. A single nominated amount may already include previous horizons. Adding the long-term, daily and intraday publications together would double count.

Let positive MW denote export from Bulgaria. For the bilateral market model, the reconstructed interval extends from net explicit daily nominations minus the reverse implicit offer to net daily nominations plus the forward offer. This is a retrospective approximation. The documents cannot establish original availability, and the calculation does not represent every regional coupling constraint. The hourly records are held for four quarters each.

| Border | Original limit (MW) | Mean revised lower and upper limits (MW) | Check against 672 A09/A01 schedules |
| --- | ---: | ---: | --- |
| Bulgaria–Greece | ±1,672 | −1,314.1 to +1,490.1 | Both implicit directions cover the schedules. Only long-term A06 nominations were returned. No daily offset was added. Substituting A06 would put 12 schedules outside the bounds by up to 4 MW. |
| Bulgaria–Romania | ±2,460 | −2,257.7 to +2,043.6 | The implicit offers alone exclude 141 schedules by up to 473 MW. Including explicit A26/B08 daily nominations of 368–480 MW net eliminates these discrepancies. All three horizons in the archive have the same net series. Only A01 enters the reconstruction. |

The schedule comparison checks the bounds after clearing. Six separate input captures for four A31 and two A26 directions matched the archived verification series across 1,008 native hours. The [source reader](../euroenergy/bulgarian_capacity.py) accepts only those six inputs. It never uses the schedules to set a limit.

## Matched outcomes

All four cases retain the [audited market](european-price-evidence.md), 47 areas, 92 corridors, original Greek load, generator availability, bid prices and fixed external trades. Each row covers the same 672 UTC quarters. The exchange panel has 18,144 observations. Price and generation use 25,536 and 197,049 observations respectively.

| Changed limits | Price MAE (€/MWh) | Generation MAE (MW) | Exchange MAE (MW) | Exchange MAE after rerouting (MW) | Clearing and rerouting time, first build (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Neither | 44.10482 | 334.26 | 1,393.02 | 1,225.82 | 8.90 + 8.77 |
| Bulgaria–Greece | 44.10003 | 334.05 | 1,386.92 | 1,219.63 | 9.09 + 8.74 |
| Bulgaria–Romania | 44.10737 | 334.23 | 1,390.11 | 1,222.65 | 9.05 + 8.13 |
| Both | 44.10219 | 334.03 | 1,384.78 | 1,217.31 | 9.42 + 8.09 |

All configurations had spread MAE of €18.78216/MWh, 38,471.79 MWh unserved energy, zero artificial supply and 951.68 MWh artificial absorption. Recomputed market imbalance stayed below 3 × 10⁻¹¹ MW. Rerouting preserves every area's net export, so the hourly net position comparisons do not change with this second solve.

| Primary exchange vs day-ahead schedule | Original MAE (MW) | Both limits changed (MW) | Original and revised opposite quarters |
| --- | ---: | ---: | ---: |
| Bulgaria–Greece | 1,269.34 | 1,187.10 | 314 and 314 |
| Bulgaria–Romania | 1,117.20 | 1,035.82 | 212 and 210 |
| Greece–southern Italy | 263.19 | 274.48 | 178 and 177 |

The two changed limits improve the magnitude of the Bulgarian discrepancies. They do not explain the [opposite direction on Bulgaria–Greece](commercial-routing.md#bulgaria-and-greece). On represented commercial boundaries, hourly modeled net exports versus A11 meter totals improved from 487.99 to 474.23 MW MAE for Bulgaria and from 1,081.67 to 1,018.24 MW for Greece. These are aggregate commercial comparisons. The nodal grid and its physical flows require separate verification.

The [separate physical comparison](balkan-grid.md) checks two grid topologies and both market cases against hourly A11 measurements on seven borders. The selected noon hours have identical bus injections under both market cases.

## Acquisition and gaps

The [archived report](benchmarks/march-2026-bulgarian-capacity.json) contains request parameters, source identities and revisions, UTC timestamps, licensing links, coverage and hashes. The study spans 23 March 00:00 to 30 March 00:00 UTC exclusive, including the clock change. It reuses the four [Bulgaria–Greece meter and schedule documents](greek-demand.md#border-diagnosis). The first new batch contributed 36 series with 8,880 native observations. A second batch added 5,376 observations across products and overlapping nomination horizons. Repeated captures corroborate earlier quantities and do not add new coverage.

- ENTSO-E A31/A01 implicit offers between Greece and IT-South returned HTTP 200 with acknowledgement 999 in both directions for the entire week. The legacy Italian exchange domain returned 168 hours per direction. The comparison records these only as an aggregate proxy. The original Italy limit remains unchanged.
- A09/A01 schedules in both Bulgaria–Türkiye directions lack 96 quarters from 26 March 23:00 to 27 March 23:00 UTC. Focused queries returned HTTP 200 with acknowledgement 999 and no series. This leaves 144 complete hours for Bulgaria's full commercial net position and all 168 for the represented borders. No missing trade is filled with zero.
- Greece–Albania, Greece–Türkiye and Bulgaria–Türkiye do not enter the market replay. The full commercial and metered totals include observations across those borders where available. Over 168 hours the mean Greek modeled export in the reference was 102.80 MW against 1,041.18 MW measured over all five borders. Even on the three matched borders the mean error was −813.71 MW.

## Reproduction

Use the [original March archive](european-price-evidence.md#reproduction), [Greek trade sources](greek-demand.md#reproduction) and local `capture-01`, `recheck-01` and `replay-01` under `data/raw/entsoe/bg-gr-march-2026`. The published checksums refer to these immutable local files.

```powershell
$work = 'outputs/data-foundation/market-geography/bulgaria-reproduction'
python -m euroenergy.bulgarian_replay --output "$work/first"
python -m euroenergy.bulgarian_replay --output "$work/second"
python -m euroenergy.bulgarian_verify --first "$work/first" --second "$work/second" --output "$work/verified.json"
python -m pytest -q tests/test_bulgarian_capacity.py tests/test_trade_ranges.py
```

The two local builds reproduced 16 solution exports byte for byte. Compare the verification file with the report after excluding `run_seconds_clear_then_reroute`. New acquisitions require `ENTSOE_API_KEY` and separate review before use.

```powershell
$raw = 'data/raw/entsoe/bg-gr-march-2026'
python -m euroenergy.balkan_exchanges --acquire "$raw/capture-02"
python -m euroenergy.balkan_nominations --acquire "$raw/recheck-02"
python -m euroenergy.bulgarian_capacity --acquire "$raw/replay-02"
```
