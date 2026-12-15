# Regional effects of the 2026 storage split

## Full comparison through 2050

Keep the original storage allocation as the reference. In the [complete paired simulation](benchmarks/closed-loop-all-8794-days.json), the [revised DE00 and LUV1 split](eraa-closed-loop.md) increased simulated unserved energy by **217.537 GWh** or 0.313%. The effect changed over time. Shortfalls fell by 9.50 GWh in the first 180 days, rose by 511.063 GWh over the first twenty years and fell by 293.526 GWh in the remaining 1,489 days relative to the same control.

The [physical audit](benchmarks/closed-loop-audit-2050.json) covered all 844,224 committed quarters from 3 December 2026 at 23:00 UTC to 31 December 2050 at 23:00 UTC, end exclusive. The revised solve took 48,826.69 seconds for 8,794 daily windows. It used the original 48-hour lookahead, no cached windows and the same planning references at all six phases. Maximum market imbalance was below 0.000000001 MW. The largest storage carryover difference between days was below 0.000000004 MWh across 141 stores. All 173,852 weighted demand-response limits passed. Neither case used artificial balancing.

| Simulated shortage | Original allocation | Revised split | Change |
| --- | ---: | ---: | ---: |
| All planning areas (GWh) | 69,563.933 | 69,781.469 | +217.537 |
| Northern Sweden, SE01 (GWh) | 44,350.163 | 44,574.817 | +224.654 |
| Northern Norway, NON1 (GWh) | 2,066.625 | 1,823.372 | −243.253 |
| SE01 duration (hours) | 20,625.25 | 20,747.25 | +122.00 |
| NON1 duration (hours) | 3,451.75 | 2,799.00 | −652.75 |

Changes use unrounded inputs. Sixteen areas accumulated 505.332 GWh more unserved energy and ten accumulated 287.795 GWh less. On the 21,245 quarters when SE01 worsened, net storage supply fell by 10,883.158 GWh and imports fell by 293.792 GWh. Local generation rose by 66.612 GWh. Other quarters offset most of this shortfall. In NON1, extra storage supply during improving quarters more than offset lower imports. The model reallocates water and power across regions and dates. These changes do not identify a real equipment outage.

The mean absolute difference between scenario prices was €2.169362/MWh across 120 areas, reaching €60.850540/MWh in SE01. These figures measure sensitivity to the storage assumptions. The shortfalls in both scenarios leave long-term adequacy and price calibration open.

### Shortage duration and annual results

The [independent archive reader](benchmarks/closed-loop-hours-8794.json) recovered the same regional shortage durations at all eight comparison dates. At the final date the largest discrepancy in unserved energy was below 0.0005 MWh. The report covers the opening 28 days of 2026 and all 24 full years from 2027 to 2050, with each year ending at 23:00 UTC on 31 December.

| System measure | Original allocation | Revised split |
| --- | ---: | ---: |
| Shortage duration (hours) | 42,322.25 | 41,820.75 |
| Hours with shortages for only part of the hour | 9,138 | 9,034 |
| Maximum quarter-hour shortage (MW) | 48,281.434 | 48,281.434 |
| Duration summed across planning areas (hours) | 50,093.00 | 49,581.50 |

System shortages lasted **501.50 fewer hours** with the revised allocation, yet the total energy left unserved increased. Shortfall rose in 41,776 quarters and fell in 43,361. The calculation counts each system quarter once, regardless of how many areas had a shortage. Summing regional duration answers a different question. Averaging the prices within each hour before comparing the two simulations reduced the mean absolute price difference to €2.168820/MWh.

### Reproduce the full comparison

First prepare the [reviewed split and physical audit](eraa-closed-loop.md#reproduction). Use the same `$case` and `$work` paths as in that guide. The comparison checks the original control digest, the audited split digest and all 96 committed quarters in every daily window. It requires identical demand, generation availability, corridor bounds and inflows across both runs. The second command reads the raw prices and unserved power independently.

```powershell
python -m euroenergy.closed_loop_trajectory --control "$case/continuous-2026-2050-resumed" `
    --split "$work/continuous" --days 8794 --output "$work/all-8794-comparison.json"
python -m euroenergy.closed_loop_hours --control "$case/continuous-2026-2050-resumed" `
    --split "$work/continuous" --complete-report "$work/all-8794-comparison.json" `
    --output "$work/annual-8794.json"
python -m pytest -q tests/test_closed_loop_trajectory.py tests/test_closed_loop_hours.py
```

The sections below preserve the earlier comparisons at each checkpoint.

## Twenty-year comparison

The [first 7,305 days](benchmarks/closed-loop-first-7305-days.json) span 701,280 quarters from 3 December 2026 at 23:00 UTC to 3 December 2046 at 23:00 UTC, end exclusive. The revised storage split raised simulated unserved energy from **54,042.414 to 54,553.478 GWh**, an increase of **511.063 GWh** or 0.946%. Unserved energy rose in 14 planning areas and fell in 10. Artificial supply and absorption stayed at zero. The original allocation remains the reference.

| Year ending 3 December at 23:00 UTC | Control (GWh) | Split (GWh) | Change (GWh) |
| --- | ---: | ---: | ---: |
| 2042 | 3,087.043 | 3,315.486 | +228.443 |
| 2043 | 3,364.942 | 3,263.657 | −101.285 |
| 2044 | 3,371.396 | 3,540.667 | +169.271 |
| 2045 | 3,497.375 | 3,490.243 | −7.132 |
| 2046 | 3,512.589 | 3,512.864 | +0.275 |

SE01 changed from the largest cumulative reduction at year 15 to the largest increase at year 20, **407.461 GWh**. In the 15,423 quarters with higher SE01 shortages, the split reduced net storage supply by 7,724.218 GWh and imports by 235.191 GWh. Local generation rose 48.264 GWh. Improvements in other quarters offset most of this shortfall. NON1 had the largest cumulative reduction at 188.431 GWh. These shifts make a system-wide average insufficient for selecting a storage allocation.

An independent reader reproduced shortage hours exactly in all 120 areas and matched each reported shortage total within 0.0005 MWh. System shortages increased in 33,722 quarters and decreased in 34,249. The mean absolute price change was €1.971217/MWh across all area-quarters. The 7,310-day checkpoint had archive SHA-256 `9da22a6d0bc8d08d07268745694cfd89b768e518dce28fe4bc83bbc2177dc2fd`. This comparison excludes its final five days.

## Quarter-hour and hourly comparisons

Two builds produced byte-identical reports. The [independent archive reader](benchmarks/closed-loop-hours-7305.json) recovers the first 701,280 quarters without using the scenario export or trajectory reader. It checks each daily index entry and archive checksum, reads the price and unserved power arrays directly, and discards the uncommitted part of the 48-hour solve. It reproduced all 120 regional shortage durations at seven earlier checkpoints. The largest discrepancy in any reported regional or system unserved-energy total was below 0.0005 MWh. The largest difference from a reported mean absolute price change was below €0.0000005/MWh.

| First 20 years | Original storage allocation | Revised split |
| --- | ---: | ---: |
| Simulated unserved energy (GWh) | 54,042.414 | 54,553.478 |
| Hours with system shortages, counted by quarter-hours | 34,258.00 | 33,989.75 |
| Clock hours with a system shortage for part of the hour | 7,514 | 7,453 |
| Regional hours with any shortage, summed across areas | 46,448 | 46,213 |
| Regional shortage duration, summed in quarter-hours and converted to hours | 40,204.00 | 39,989.00 |

The split reduced the duration of system shortages by 268.25 hours and increased their total energy by 511.063 GWh. Counting each affected area-hour as a full hour would overstate the original regional duration by 6,244 hours. The mean absolute price change across the 120 areas was €1.971217/MWh at quarter-hour resolution and €1.970603/MWh after averaging the prices within each hour. Both are comparisons between simulations. Neither measures price error against observed markets.

The report includes a partial first and last year and every complete year between them. The European year boundary is 23:00 UTC on 31 December. Every hour contains four consecutive UTC intervals. Shortage duration uses a power threshold of 0.00001 MW. The count of system quarters with a change uses an energy threshold of 0.00001 MWh.

```powershell
$work = 'outputs/data-foundation/eraa-closed-loop/split-01'
python -m euroenergy.closed_loop_hours --split "$work/checkpoint-7305" --output "$work/twenty-year-hours.json"
python -m pytest -q tests/test_closed_loop_hours.py tests/test_closed_loop_trajectory.py
```

The checkpoint command requires the reviewed archive with 7,310 days. For a completed split use `--split "$work/continuous"` and supply the 8,794-day trajectory report via `--complete-report`. That mode also requires the matching physical audit. It repeats all seven earlier checks and compares all 844,224 quarters.

## Fifteen-year comparison

The [first 5,479 days](benchmarks/closed-loop-first-5479-days.json) cover 525,984 committed quarters across 120 planning areas. The revised storage split raised simulated unserved energy by **221.491 GWh** over the reference, or 0.595%. The increase was 11.614 GWh at the midpoint of the full horizon. This longer comparison supports retaining the original storage allocation.

| Interval ending at 23:00 UTC | Control (GWh) | Split (GWh) | Change (GWh) | Quarters higher | Quarters lower | Mean absolute price change (€/MWh) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| First twelve years to 3 December 2038 | 28,636.021 | 28,646.186 | +10.165 | 20,095 | 20,421 | 1.45 |
| Year to 3 December 2039 | 2,209.430 | 2,319.229 | +109.799 | 1,515 | 1,159 | 1.90 |
| Year to 3 December 2040 | 3,279.396 | 3,253.803 | −25.593 | 1,651 | 1,637 | 2.62 |
| Year to 3 December 2041 | 3,084.222 | 3,211.342 | +127.120 | 1,615 | 1,490 | 1.54 |
| **First fifteen years** | **37,209.069** | **37,430.560** | **+221.491** | **24,876** | **24,707** | **1.56** |

Both cases retained zero artificial supply and absorption. Thirteen planning areas recorded 322.904 GWh more unserved energy and eleven recorded 101.413 GWh less. PT00 and NOS3 had the largest increases at 117.739 and 101.110 GWh. SE01 had the largest reduction at 28.093 GWh. The last three annual changes have opposite signs in successive years. Comparing simulated prices reveals sensitivity to the storage allocation. It cannot establish price accuracy.

A separate reader summed the first 96 quarters of each daily solution in both archives, checked every area's shortage energy and hours, and reproduced the mean absolute price change. The recovered checkpoint contained 5,481 complete days, of which only 5,479 entered the comparison. Its archive SHA-256 was `f60cfa5e57bb8a6eed5331c7694b4062974a5624a126c77d29646876467f7ba2`.

## Half of the continuous horizon

The [first 4,397 days](benchmarks/closed-loop-first-4397-days.json) cover exactly 422,112 of 844,224 committed quarters across 120 planning areas. The checkpoint ends at 17 December 2038, 23:00 UTC exclusive. Cumulative modeled unserved energy increased by 11.614 GWh, or 0.040%, with the revised storage allocation. The reference stays unchanged.

| Interval ending at 23:00 UTC | Control (GWh) | Split (GWh) | Change (GWh) | Quarters higher | Quarters lower | Mean absolute price change (€/MWh) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [First ten years](#ten-year-comparison) | 23,616.687 | 23,633.471 | +16.784 | 17,194 | 17,418 | 1.51 |
| Year to 3 December 2037 | 2,572.844 | 2,619.008 | +46.165 | 1,717 | 1,661 | 1.14 |
| Year to 3 December 2038 | 2,446.490 | 2,393.706 | −52.784 | 1,184 | 1,342 | 1.15 |
| Next 14 days to 17 December 2038 | 698.089 | 699.537 | +1.448 | 89 | 92 | 0.09 |
| **First half** | **29,334.110** | **29,345.723** | **+11.614** | **20,184** | **20,513** | **1.44** |

Across the half-horizon, 13 areas had 145.492 GWh more unserved energy and ten had 133.879 GWh less. PT00 and NOM1 had the largest increases, 62.783 and 57.983 GWh. SE01 had the largest reduction at 79.698 GWh. Both cases had zero artificial supply and absorption. The price differences compare two simulations. They do not measure error against observations.

An independent reader reproduced unserved MWh within 0.0005 MWh of the rounded report and matched shortage hours exactly in every area. The check counted only the committed day of each 48-hour solve. The main audit also reconciled changes in generation, net imports, storage and artificial balance with the shortfall difference. The recovered checkpoint's archive SHA-256 was `5da9327ed9f9d1ad91d1505af64dc5cdb88a3ce2aaa81922679c04b2216c5e8b`.

## Ten-year comparison

The [ten-year report](benchmarks/closed-loop-first-3653-days.json) covers all 350,688 quarter-hours across 120 planning areas from 3 December 2026 at 23:00 UTC to 3 December 2036 at 23:00 UTC exclusive. The [DE00 and LUV1 storage split](eraa-closed-loop.md) raised unserved energy by **16.784 GWh**, about 0.071% of the original case. The reference stays unchanged. Neither case used artificial balancing.

The net increase combines 142.266 GWh of increases across 13 areas with 125.481 GWh of reductions across ten. NOM1 and NOS3 had 57.983 and 38.711 GWh more unserved energy. SE01 and FI00 had 59.088 and 25.635 GWh less. The result changes direction over time. Cumulative unserved energy fell below the control in the year ending in 2035 and then rose above it in 2036. SE01 alone accounted for a 26.752 GWh increase in the final year despite its cumulative improvement.

| Year ending 3 December at 23:00 UTC | Control (GWh) | Split (GWh) | Change (GWh) | Quarters higher | Quarters lower | Mean absolute price change (€/MWh) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [First seven years](#seven-year-comparison) | 16,910.180 | 16,914.596 | +4.416 | 11,187 | 11,566 | 1.41 |
| 2034 | 1,447.320 | 1,445.913 | −1.407 | 1,722 | 1,656 | 2.06 |
| 2035 | 2,391.749 | 2,356.888 | −34.861 | 2,333 | 2,338 | 1.61 |
| 2036 | 2,867.438 | 2,916.074 | +48.637 | 1,952 | 1,858 | 1.54 |
| **All ten years** | **23,616.687** | **23,633.471** | **+16.784** | **17,194** | **17,418** | **1.51** |

The counts compare system unserved energy in the same quarter. The price column measures the difference between two simulations. A separate reader checked cumulative unserved energy by area and the mean absolute price change for each of the four reported durations.

## Seven-year comparison

The [seven-year report](benchmarks/closed-loop-first-2557-days.json) compares 245,472 committed quarters in all 120 planning areas through 3 December 2033 at 23:00 UTC exclusive. The [DE00 and LUV1 storage split](eraa-closed-loop.md) increased system unserved energy by **4.416 GWh** over those seven years, about 0.026% of the control's 16,910.180 GWh. That small total masks large changes in location and timing. SE01 had 74.704 GWh less unserved energy, while NOM1 and NOS3 had 50.084 and 48.451 GWh more. Both Norwegian nodes had lower unserved energy in the opening year. Across all areas, increases totalled 123.208 GWh and reductions totalled 118.792 GWh. Neither case used artificial balancing.

Each simulation year ends at 23:00 UTC on 3 December of the year shown. Positive changes mean more unserved energy in the split case. Price changes compare the two sets of model outputs, with equal weight for each area and quarter. They do not measure error against observed prices.

| Year ending | Control (GWh) | Split (GWh) | Change (GWh) | Quarters higher | Quarters lower | Mean absolute price change (€/MWh) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2027 | 4,178.514 | 4,151.320 | −27.194 | 223 | 473 | 2.29 |
| 2028 | 5,441.984 | 5,470.292 | +28.308 | 1,089 | 1,067 | 1.47 |
| 2029 | 1,130.262 | 1,219.623 | +89.361 | 1,718 | 1,534 | 0.99 |
| 2030 | 1,196.505 | 1,172.686 | −23.819 | 1,960 | 2,133 | 1.18 |
| 2031 | 1,750.177 | 1,716.521 | −33.656 | 2,061 | 2,148 | 1.58 |
| 2032 | 1,593.075 | 1,540.820 | −52.256 | 2,169 | 2,382 | 1.27 |
| 2033 | 1,619.664 | 1,643.334 | +23.670 | 1,967 | 1,829 | 1.07 |
| **All seven years** | **16,910.180** | **16,914.596** | **+4.416** | **11,187** | **11,566** | **1.41** |

The largest increase was in the year ending in 2029, with 68.170 GWh of that year's 89.361 GWh increase in NOM1. By the end of 2032, cumulative unserved energy was lower than the control again. The direction reversed once more in the year ending in 2033. Annual comparisons above use the continuous storage state. They never restart the model on the anniversary.

## First two years

The [two-year comparison](benchmarks/closed-loop-first-731-days.json) covers 70,176 quarters across 120 areas from 3 December 2026 at 23:00 UTC to 3 December 2028 at 23:00 UTC exclusive. The revised case increased unserved energy by **1.115 GWh** over that period. The original case remains the control.

| Simulation interval | Change in unserved energy, split minus control (GWh) | Quarters higher | Quarters lower |
| --- | ---: | ---: | ---: |
| First year, 365 days | −27.194 | 223 | 473 |
| Second year, 366 days | +28.308 | 1,089 | 1,067 |
| Two years | +1.115 | 1,312 | 1,540 |

The control recorded 9,620.497 GWh and the split 9,621.612 GWh. Neither used artificial balancing. Summing changes by area gives 53.225 GWh of increases across 12 areas and 52.110 GWh of reductions across ten. Summing by quarter across the system gives 403.450 GWh of increases and 402.335 GWh of reductions. Each method allows offsets along a different dimension. Values are rounded separately.

The largest net increases were NON1 (+15.785 GWh), NOS1 (+12.757 GWh) and FI00 (+11.849 GWh). NON1 experienced 16 fewer hours of shortage despite higher total unserved energy. On quarters when its shortfall increased, it had 54.972 GWh less net imports and 67.419 GWh less net storage supply. Many other quarters offset those changes. The largest net reduction was NOM1 (−24.445 GWh). Mean absolute price change across all areas and quarters was €1.88/MWh. This measures a difference between two simulations.

## Opening 180 days

The [first 180 days](benchmarks/closed-loop-first-180-days.json) of the DE00 and LUV1 experiment cover 17,280 matched quarters from 3 December 2026 at 23:00 UTC to 1 June 2027 at 23:00 UTC exclusive. Across 120 areas, unserved energy fell from **2,557.27 to 2,547.77 GWh**. Nine areas improved by 14.93 GWh in total. Four worsened by 5.43 GWh. The net reduction was 9.50 GWh, or 0.37%. Neither case used artificial balancing.

This was an interim comparison made during the simulation. The cases use modeled weather and demand. The comparison cannot establish historical price accuracy or full-horizon adequacy. No parameter, transfer rating or reserve rule was selected using these results. The [opening week](eraa-closed-loop.md) and this longer comparison use the same split and unchanged planning assumptions.

## Where the shortfall increased

The report accounts for generation, net imports, net storage discharge and artificial supply at every area and quarter. A decrease in supply must reconcile with the increase in unserved load at constant demand within 0.00001 MW. The table shows the four areas with a net increase. Each hour listed starts on the hour in UTC and includes all four quarters.

| Planning node | Affected hours in 2027 | Additional unserved energy (MWh) | Change in supply |
| --- | --- | ---: | --- |
| NOS2 | 16 February at 06, 07 and 13 | 2,989.76 | Reservoir discharge fell by 2,989.76 MWh. |
| NOS1 | 16 and 17 February at 15 | 1,873.47 | Net imports on the NOS1–NOS2 link fell by 1,873.47 MWh. |
| SE02 | 16 March at 08 | 379.48 | Net imports from SE01 and SE03 fell by 264.73 and 114.75 MWh respectively. |
| LT00 | 22 February at 04 | 191.23 | Net imports on the LT00–SE04 link fell by 191.23 MWh. |

None of the changed flows in these rows hit the revised case's import limit during the affected quarters. For LT00 and SE02, the local price stayed the same even though the system shortfall increased. Neither higher prices nor saturation on those links explains the local increase.

The NOS2 reservoir began the 15 February 23:00 UTC solve at 3,917,974.63 MWh in the control and 3,902,726.84 MWh in the revised case. The latter had 15,247.78 MWh less stored energy. Both 48-hour solutions ended at the same effective lower bound of 3,911,061.06 MWh. The revised case still had at least 7,630 MW of unused turbine capacity during the 12 affected quarters. A test of intertemporal water constraints is therefore more informative here than a turbine uprating. These are storage and dispatch diagnostics. They do not prove a specific physical outage or transmission bottleneck.

The largest reductions were 5,784.26 MWh in NOM1 and 3,973.28 MWh in NOS3. Both also had quarters with higher shortages. The machine-readable report keeps increases and decreases separate within each area. It includes all 20 areas with any material shortage. Across all areas and quarters, the mean absolute difference between simulated prices was €3.79/MWh.

## Reproduction

A fresh 181-day control solve completed in 545.63 seconds. Its physical audit covered 17,376 quarters. The maximum market balance residual was below 5e-11 MW and the maximum storage residual below 5e-9 MWh. The first 180 daily window files, including all 48 hours of each solve, matched the original control byte for byte. The report retains the ordered digest of the 180 payload hashes.

Use the [paired inputs and full revised run](eraa-closed-loop.md#reproduction) and the original compact archive. The first 180 commitments require a further day of lookahead to reproduce the original 48-hour windows. The comparison checks the original archive against the [verified reference hashes](benchmarks/planning-bridge-2026-2050.json) and checks the revised checkpoint or final archive against the split input and planning registry. It compares only committed quarters, verifies storage continuity, and requires identical profiles for demand, available generation, transfer limits and inflows across both cases.

```powershell
$registry = 'data/planning-market-2026.json'
python -m euroenergy scenario --inputs "$work/control.json" --start 2026-12-03T23:00Z `
    --end 2027-06-02T23:00Z --lookahead-hours 48 --compact --no-cache `
    --planning-registry $registry --output "$work/control-181"
python -m euroenergy scenario-audit --inputs "$work/control.json" --scenario-dir "$work/control-181" `
    --planning-registry $registry --output "$work/control-181-audit.json"
python -m euroenergy.closed_loop_trajectory --control "$case/continuous-2026-2050-resumed" `
    --split "$work/continuous" --days 180 --rerun-control "$work/control-181" `
    --output "$work/first-180-comparison.json"
python -m pytest -q tests/test_closed_loop_trajectory.py
```

The 180-day study used a recovered checkpoint of 189 complete days, the two-year study used a checkpoint of 828 days and the seven-year study used one of 2,601 days. The ten-year study used 3,653 committed days. The midpoint used exactly 4,397 committed days. The 15-year comparison uses the first 5,479 days of a 5,481-day checkpoint. The 20-year comparison uses the first 7,305 days of a 7,310-day checkpoint. All seven came from the same simulation. The audited full archive now supplies all seven prefixes. The comparison writes a new file each time. For the complete horizon use `--days 8794` without `--rerun-control`.

```powershell
python -m euroenergy.closed_loop_trajectory --control "$case/continuous-2026-2050-resumed" `
    --split "$work/continuous" --days 731 --output "$work/first-731-comparison.json"
python -m euroenergy.closed_loop_trajectory --control "$case/continuous-2026-2050-resumed" `
    --split "$work/continuous" --days 2557 --output "$work/first-2557-comparison.json"
python -m euroenergy.closed_loop_trajectory --control "$case/continuous-2026-2050-resumed" `
    --split "$work/continuous" --days 3653 --output "$work/first-3653-comparison.json"
python -m euroenergy.closed_loop_trajectory --control "$case/continuous-2026-2050-resumed" `
    --split "$work/continuous" --days 4397 --output "$work/first-4397-comparison.json"
python -m euroenergy.closed_loop_trajectory --control "$case/continuous-2026-2050-resumed" `
    --split "$work/continuous" --days 5479 --output "$work/first-5479-comparison.json"
python -m euroenergy.closed_loop_trajectory --control "$case/continuous-2026-2050-resumed" `
    --split "$work/continuous" --days 7305 --output "$work/first-7305-comparison.json"
```

For an independent check, run this Python snippet on the same pair of archives. It reads only prices and unserved power in the 96 committed quarters of each daily window. It checks seven comparison periods area by area. The threshold for counting changed quarters is 0.00001 MWh.

```python
from datetime import datetime
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np

base = Path("outputs/data-foundation/commodities/other-non-res/continuous-2026-2050-resumed")
split = Path("outputs/data-foundation/eraa-closed-loop/split-01/continuous")
areas = json.loads((base / "summary.json").read_bytes())["areas"]
start = datetime(2026, 12, 3, 23)
ends = [(datetime(y, 12, 3, 23) - start).days for y in range(2027, 2047)]
supply = np.empty((2, ends[-1], len(areas)))
hours = np.empty_like(supply)
price_change = np.empty(ends[-1])
counts = np.empty((ends[-1], 2), dtype=int)
with ZipFile(base / "scenario_windows.zip") as a, ZipFile(split / "scenario_windows.zip") as b:
    for day in range(ends[-1]):
        pair = []
        for j, archive in enumerate((a, b)):
            with np.load(BytesIO(archive.read(f"windows/{day+1}.npz")), allow_pickle=False) as data:
                mwh = data["unserved"][:96].astype(float) / 4
                price = data["price"][:96].astype(float)
                assert mwh.shape == price.shape == (96, 120)
                supply[j, day] = mwh.sum(axis=0)
                hours[j, day] = (mwh * 4 > 1e-5).sum(axis=0) / 4
                pair.append((mwh.sum(axis=1), price))
        delta = pair[1][0] - pair[0][0]
        counts[day] = (delta > 1e-5).sum(), (delta < -1e-5).sum()
        price_change[day] = np.abs(pair[1][1] - pair[0][1]).mean()

for n in (180, 731, 2557, 3653, 4397, 5479, 7305):
    report = json.loads(Path(f"docs/benchmarks/closed-loop-first-{n}-days.json").read_bytes())
    assert abs(price_change[:n].mean() - report["mean_absolute_price_change_eur_per_mwh"]) < 1e-6
    for j, key in enumerate(("control", "split")):
        rows = report["areas_with_unserved_energy"]
        expected = [rows.get(a, {}).get(f"{key}_mwh", 0) for a in areas]
        np.testing.assert_allclose(supply[j, :n].sum(axis=0), expected, atol=0.0006, rtol=0)
        if n in (4397, 5479, 7305):
            expected_hours = [rows.get(a, {}).get(f"{key}_hours", 0) for a in areas]
            np.testing.assert_array_equal(hours[j, :n].sum(axis=0), expected_hours)
for left, right in [(0, 4383), (4383, 4397), *zip([0] + ends[:-1], ends)]:
    control, revised = supply[:, left:right].sum(axis=(1, 2)) / 1000
    print(control, revised, revised - control, counts[left:right].sum(axis=0), price_change[left:right].mean())
print(supply.sum(axis=(1, 2)) / 1000, counts.sum(axis=0), price_change.mean())
for year in (7, 8, 9, 10, 11):
    change = (supply[1]-supply[0])[ends[year-1]:ends[year]].sum(axis=0) / 1000
    print(year+2027, areas[change.argmax()], change.max(), areas[change.argmin()], change.min())
```
