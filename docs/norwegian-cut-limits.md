# Which restrictions matter for NO5 to NO2 flow?

For the 23–29 March 2026 UTC replay, retaining the modeled national net exchange while allowing different external routes made the meter attainable to within 1 MW in **456 additional quarters** with the combined Norwegian allocation. Removing transformer limits alone made no material difference. The evidence favors investigating external positions and routes before changing transformer ratings.

The [solver comparison](norwegian-cut-range.md) showed that different feasible dispatches at the same objective can imply different physical flows. This follow-up holds the same market replay, signed three-line cut, grid and national net exchange fixed. It measures the **smallest possible absolute error** to the A11 meter for each quarter across all flows allowed by each variant. Each number below is the mean distance to the attainable interval. Calculating these lower bounds uses the meter after solving. They are unsuitable as model scores.

| Restrictions | Equal-site floor (MW) | Equal-site quarters outside by over 1 MW | Combined floor (MW) | Combined quarters outside by over 1 MW |
| --- | ---: | ---: | ---: | ---: |
| Closest simulated path schedules, original grid | 428.92 | 637 | 388.17 | 627 |
| Free external routing, original grid | 115.61 | 245 | 91.04 | 171 |
| Free routing, transformer limits removed | 115.61 | 245 | 91.04 | 171 |
| Free routing, line limits removed | 68.24 | 123 | 59.71 | 93 |
| Free routing, both AC limits removed | 61.94 | 99 | 59.20 | 82 |

**Interpretation.** The first change removes the requirement to minimize total path deviation. It preserves all eleven external link capacities and total net exchange. For the combined allocation the average attainable width expanded from 51.97 to 902.98 MW. Freedom to adapt routes to the meter can flatter any such comparison. The actual default MAE remains 410.80 MW. The wider range is useful for diagnosing inconsistent assumptions. It provides no validation of an alternative dispatch rule.

Of the remaining 171 quarters, removing the line limits brought 78 more within 1 MW. Removing transformer limits as well recovered another eleven. This interaction matters because a transformer can become consequential once a different constraint is lifted. In 82 quarters the combined meter still lay outside the interval by over 1 MW, even with both AC rating classes removed. External and converter limits, fixed injections, electrical parameters, network representation and the cut definition remain possible explanations. Only Mauranger–Blåfalli has corroboration at both ends of the modeled cut.

## Physical checks

- The market and grid inputs reproduce the archived [March study](norwegian-spatial.md). In all quarters the original minimum-cost actions were zero. The restriction studies keep the existing 0.0001 MW allowance for total up and down redispatch. They allow no shortage or artificial injection. Only the inequality bounds on the selected branch classes change. Susceptances, all 411 lines, 34 transformers, four converters, eleven external links and the DC equations remain in the model.
- Each quarter and allocation requires eight LPs, a minimum and maximum for each free-routing case. All 10,752 solves completed with dual simplex. The largest constraint violation was below 0.000001 MW and the largest national net change below 0.00000001 MW. The audit checks the interval inclusions in both directions of the comparison between line and transformer restrictions. The two one-class relaxations need not contain one another.
- A [fixed-injection check](benchmarks/march-2026-cut-bindings.json) removed every adjustment variable and repeated the combined case's 1,344 thermal-limit endpoint solves. The largest endpoint change was 0.000075 MW. No transformer reached its rating in those solutions. Among internal AC branches, Mauranger–Blåfalli had the largest mean upper-end sensitivity. Its 1,005.455 MW model bound was active in 229 upper solutions. A rating marginal measures the local effect on feasible reach at a particular LP solution. Degeneracy and a change of binding constraint limit extrapolation.

The [restriction report](benchmarks/march-2026-cut-limits.json) gives daily distances, nested interval tests, directional misses, hashes and solve times. Both the free-routing and rating-removal experiments are retrospective sensitivities. The nominal grid and solver defaults are unchanged.

The [dated Mauranger experiment](mauranger-limit.md) then tested the operator's published 981 MW day-ahead base-case limit. Combined-case MAE fell by 4.42 MW with the default solver. No other rating changed.

The [47-area routing experiment](norwegian-routes.md) separately checks whether changing Nordic clearing and external route targets improves measured flows without fitting any paths to meters. It retains the original ratings and compares all nine Norwegian external connections.

## Reproduction

First run the [cut range workflow](norwegian-cut-range.md#reproduction) on the same captured market, weights, corrected grid and meter archive. The first command below can resume in blocks of 24 quarters. The second runs the fixed-injection comparison. The last validator reads the observations after both restriction runs pass input and nesting checks. Use new destinations for the two JSON reports.

```powershell
python -u -m euroenergy.norwegian_cut_limits --replay outputs/data-foundation/market-geography/no-march-2026/split-eur --grid-dir data/grid --registry data/norway-market-march-2026.json --crosswalk outputs/data-foundation/commodities/other-non-res/norway-march-electrical --country-assignments data/raw/pilot-market-geography/norway-march-2026/fingrid-utsjoki/replay-country-assignments.csv --spatial outputs/data-foundation/market-geography/no-march-2026/spatial --solutions outputs/data-foundation/market-geography/no-march-2026/cut-range-01 --output outputs/data-foundation/market-geography/no-march-2026/cut-limits-01 --cases both control
python -u -m euroenergy.norwegian_binding --replay outputs/data-foundation/market-geography/no-march-2026/split-eur --grid-dir data/grid --registry data/norway-market-march-2026.json --crosswalk outputs/data-foundation/commodities/other-non-res/norway-march-electrical --country-assignments data/raw/pilot-market-geography/norway-march-2026/fingrid-utsjoki/replay-country-assignments.csv --spatial outputs/data-foundation/market-geography/no-march-2026/spatial --limits outputs/data-foundation/market-geography/no-march-2026/cut-limits-01 --output outputs/data-foundation/market-geography/no-march-2026/cut-limits-01/binding.json
python -m euroenergy.cut_limit_validation --limits outputs/data-foundation/market-geography/no-march-2026/cut-limits-01 --solutions outputs/data-foundation/market-geography/no-march-2026/cut-range-01 --observations data/raw/entsoe/no5-no2-20260323-20260330 --output outputs/data-foundation/market-geography/no-march-2026/cut-limits-01/summary.json
python -m pytest -q tests/test_cut_limits.py tests/test_cut_range.py
```
