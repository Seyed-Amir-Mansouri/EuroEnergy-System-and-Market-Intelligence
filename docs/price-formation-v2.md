# Price formation and generation economics · G02 v2

**18 December 2026 · Control and input checkpoint.** The new
[registration](../data/validation/formation-development-v2.json) at `45f7c12`
preserves the [original decision](price-formation-decision.md) and its
`water_median` nomination. The 47-area joint model stays in use.
The [completed development comparison](price-formation-v2-decision.md)
retains the existing model. No new candidate qualified. The DE-LU
forecast holdout and both 2027 panels remain sealed.

## Controls

Both historical linear programs reproduced all 672 quarters of each of six
weeks. The [control record](benchmarks/formation-controls-v2.json) includes
the 33-area and 47-area source hashes, all six archive fingerprints, the
configuration identifiers and runtime. All 8,064 solves matched archived
price outputs exactly. The largest recorded power difference was below
3.1 × 10⁻¹¹ MW. All non-timing fields agreed with the original control
replay. Solver time totaled 46.46 seconds for this run. No purchases were made.

The five-week comparison covers 18 May, 6 July, 20 July, 24 August and
9 November 2026, starting Monday at 00:00 UTC. Keep the 23 March week
separate. Each calibration uses the previous seven days. The clocks and
denominators are checked against the [baseline](validation-baseline.md)
and [native dispatch](price-formation-dispatch.md) records. There is no
winter sample or independent accuracy estimate.

## Source decisions

The [aggregate gap report](benchmarks/formation-gaps-v2.json) identifies the
effect of the source gaps on input coverage. The private audit preserves the
exact timestamps, interpolation endpoints, receipt hashes and native hours.
Neither conditional repair currently has equivalent source records.

| 2026 week in UTC | Missing production cells | Interpolated national load cells | Fully missing Danish technology-hours | Partially observed Danish technology-hours | DK1 MWh in fully missing hours | DK2 MWh in fully missing hours |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 18 May | 170 | 16 | 31 | 14 | 4,134.80 | 989.22 |
| 6 July | 132 | 0 | 20 | 13 | 390.81 | 20.35 |
| 20 July | 18 | 0 | 1 | 8 | 0.30 | 0.21 |
| 24 August | 42 | 1 | 5 | 6 | 2.66 | 2.34 |
| 9 November | 0 | 0 | Existing fallback | Existing fallback | — | — |
| **Regression panel** | **362** | **17** | **57** | **41** | **4,528.57** | **1,012.13** |
| 23 March, diagnostic | 367 | 24 | 74 | 10 | 670.21 | 54.13 |

A production cell is one national technology and quarter on the model grid.
A technology-hour is one national technology across four quarters. The table
reports the sum of settlement energy by area only for fully missing hours.
The original [input audit](price-formation-dependencies.md) identified 729
missing production cells across all windows, including 634 Danish cells.
The 131 fully missing hours account for 524 of the latter. The other 110
are in 51 partial hours. No residual energy was assigned to those quarters.

**Energy-Charts public_power and Energinet ProductionConsumptionSettlement.**
The files were accessible locally for the registered dates. The Danish national
file uses the archive's MW convention without explicit units in the payload.
Compare only complete national hours, summing four readings multiplied by
0.25 hours. Energinet provides hourly MWh separately for DK1 and DK2.
Sum the three solar size classes and the two size classes for each wind
technology. Exclude the separate solar self-consumption field. The zonal
allocation already uses settlement shares, so it cannot independently
establish zonal accuracy. Neither receipt timestamps nor HTTP Last-Modified
establish the original publication or complete revision history.

For the 1,918 complete technology-hours in the four affected regression
weeks, settlement minus national reported energy averaged +59.61 MWh
per technology-hour. Mean absolute difference was 123.14 MWh. March had
420 complete comparisons with a mean difference of −132.78 MWh and mean
absolute difference of 134.10 MWh. Coverage equivalence remains unresolved.
The 6,265.05 MWh recorded across fully missing hours including March cannot
be interpreted as verified available generation or a price effect.

- Danish solar gaps occurred on 23–29 March, 20–24 May, 8–12, 20–21,
  24 and 26 July, and 24–26 August. Offshore wind gaps occurred on 23 March,
  21 May and 11 July. Onshore wind had gaps on 21 May.
- Other production gaps affected Moldova on 25 March and 21 May, Estonia on
  29 March, Spain on 21 May, Ireland and Slovakia on 8 July, and Sweden on
  25 August. The private report lists each fuel separately.
- The [November exception](../euroenergy/danish_replay.py) is unchanged.
  The Danish national series ends at 07:45 UTC on 4 November, during
  calibration. All 504 raw delivery technology-hours are missing. The
  historical reference already uses hourly settlement proxies for this week,
  so those raw gaps are outside the 729 cells.

**Energy-Charts public_power load.** The saved observations lack original
readings in Moldova on 25 March, Greece and Serbia on 29 March, Denmark and
Moldova on 21 May, and Estonia on 28 August. Verification reproduced linear
interpolation across 41 national area-quarters, including the Danish totals
after splitting demand across DK1 and DK2. This checks how the historical
inputs were constructed. It cannot verify the missing readings.

Both input corrections stayed excluded. The separate offer and constraint
comparisons retained the original inputs. The [cost and availability
review](price-formation-v2-sources.md) documents the remaining exclusions.
No historical result can authorize commercial use or release.

## Reproduce locally

Use the [G01 environment](validation-protocol.md) and the original local
archives. Choose unused directories for each repeat. All commands are offline.

```powershell
$base = 'outputs/data-foundation/g02-v2'
python -B -m scripts.formation_v2_plan
python -B -m scripts.formation_clearing --output "$base/controls-repeat/clearing.json"
python -B -m scripts.formation_v2_plan --controls "$base/controls-repeat"
python -B -m scripts.formation_v2_gaps --output "$base/gaps-repeat"
python -B -m pytest -q -rs --tb=short tests/test_formation_v2_plan.py tests/test_formation_v2_gaps.py
python -m pytest -q -rs --tb=short
python -S -m scripts.verify_foundation
```

The two gap audit reruns produced identical private details and summaries.
At this checkpoint all 85 focused tests and all 1,057 full-suite tests passed.
The foundation verifier found agreement across 25 reports. The forecast
holdout remains sealed and pilot release remains unverified.

Compare the summary to the checked-in JSON with LF line endings and the
control replay to the saved `verification.untimed_sha256`. The control-only
command above also reproduces the incumbent without applying any alternative.
All new outputs are separate. No change to a production default needs reversal.
