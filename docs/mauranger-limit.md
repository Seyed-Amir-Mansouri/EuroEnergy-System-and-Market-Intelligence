# Dated rating for the Mauranger–Blåfalli circuit

Replacing the grid's 1,005.455 MW nominal limit with the published 981 MW day-ahead base-case value reduced NO5 to NO2 flow MAE from **410.80 to 406.38 MW** with combined hydro and municipal allocation. The comparison covers all 672 UTC quarters of 23–29 March 2026. The operator's dynamic operating limits for those quarters remain unverified. Keep the nominal case for comparison and the published value as a separate dated sensitivity. [Results and checksums](benchmarks/march-2026-mauranger-limit.json)

## Scope of the evidence

The [JAO Nordic handbook](https://publicationtool.jao.eu/PublicationHandbook/Nordic_PublicationTool_Handbook_v1.8.1.pdf#page=11) defines Fmax in MW for the monitored network element and contingency. The [Nordic final computation service](https://publicationtool.jao.eu/nordic/) supplied both ends of the Statnett 300 kV line in each quarter. The audit requires one base-case record per direction with matching positive Fmax, valid status and distinct monitoring identifiers. All 672 pairs gave 981 MW. The other 6,016 records for these terminals describe contingencies and are excluded.

[Statnett's operating notice](https://www.statnett.no/om-statnett/nyheter-og-pressemeldinger/nyhetsarkiv-2024/okt-kapasitet-i-nettet-pa-sor-vestlandet/) identifies dynamic line rating on this circuit. The notice supplies no 15-minute operating limit history for 23 March 00:00 through 30 March 00:00 UTC exclusive. The evidence available here cannot establish the rating actually in force or the complete publication history. The 14 and 15 December 2026 captures matched all 14 uncompressed responses, their source modification times and all terminal values. A separate restoration reproduced all 14 digests. Both are retrospective checks. The workflow retains retrieval times independently and excludes these records from forecast inputs.

## Results

The [rating sensitivity screen](norwegian-cut-limits.md) identified Mauranger–Blåfalli as the line with the largest mean upper-end sensitivity among internal AC branches in the combined case. The new experiment changes only that branch's symmetric bound. It preserves the same country correction, zone assignments, three-line cut, scheduled net imports and physical parameters. Every quarter is solved again before opening the meter. The comparison is on the full bidding-zone cut, using the [same three selection rules](norwegian-cut-range.md).

| Allocation | Selection | Nominal MAE (MW) | JAO MAE (MW) | Reduction (MW) |
| --- | --- | ---: | ---: | ---: |
| Equal site weights | Dual simplex | 453.87 | 448.84 | 5.03 |
| Equal site weights | Interior point | 450.65 | 446.25 | 4.41 |
| Equal site weights | Interval midpoint | 450.65 | 445.74 | 4.90 |
| Hydro and municipal demand | Dual simplex | 410.80 | 406.38 | 4.42 |
| Hydro and municipal demand | Interior point | 413.47 | 409.47 | 4.00 |
| Hydro and municipal demand | Interval midpoint | 412.30 | 407.91 | 4.39 |

The nominal default solution exceeded 981 MW on this circuit in 163 equal-weight and 130 combined quarters. Flow on the three-line cut changed by more than 1 MW in 163 and 129 quarters respectively. No previously compliant default solution changed by more than 1 MW. Neither case changed the minimum redispatch requirement. The tighter rating increased external path rerouting by 2.85 and 2.95 GWh respectively, counting each transfer once.

The observed flow still lay more than 1 MW outside the feasible interval with minimum path deviation in 637 equal-weight and 627 combined quarters. The improvement is small compared with the remaining error. This March comparison uses no independent period and supports no change to other dates. The [earlier single-circuit sensitivity](pilot-validation.md#maurangerblåfalli-metered-flow-check) used a different dispatch and boundary treatment.

## Reproduction

Start with the [solver comparison](norwegian-cut-range.md#reproduction) including both original solution directories. The [versioned receipt](../data/mauranger-march-2026-receipt.json) contains the original public request parameters and response hashes. Source data stay local. The restore command needs a new directory. It only reinstates the archived receipt if every live response matches the original hash. A different payload is retained for review with its retrieval time. Skip restoration if the original archive already exists.

```powershell
python -m euroenergy.mauranger_archive --restore --output data/raw/jao/norway-mauranger-cnecs-march-2026
```

The repeat command compares a separate capture with the archived bytes and records failed requests by date. Add `--verify-only` for an existing repeat folder. Runtime and repeat retrieval times vary across captures. Use the same input paths for both solve and validation.

```powershell
python -u -m euroenergy.mauranger_archive --output data/raw/jao/mauranger-march-2026-repeat-01
python -u -m euroenergy.mauranger_limit --replay outputs/data-foundation/market-geography/no-march-2026/split-eur --grid-dir data/grid --registry data/norway-market-march-2026.json --crosswalk outputs/data-foundation/commodities/other-non-res/norway-march-electrical --country-assignments data/raw/pilot-market-geography/norway-march-2026/fingrid-utsjoki/replay-country-assignments.csv --spatial outputs/data-foundation/market-geography/no-march-2026/spatial --solutions outputs/data-foundation/market-geography/no-march-2026/cut-range-01 --output outputs/data-foundation/market-geography/no-march-2026/mauranger-limit-01
python -m euroenergy.mauranger_validation --directory outputs/data-foundation/market-geography/no-march-2026/mauranger-limit-01 --solutions outputs/data-foundation/market-geography/no-march-2026/cut-range-01 --spatial outputs/data-foundation/market-geography/no-march-2026/spatial --observations data/raw/entsoe/no5-no2-20260323-20260330 --output outputs/data-foundation/market-geography/no-march-2026/mauranger-limit-01/summary.json --repeat data/raw/jao/mauranger-march-2026-repeat-01
python -m pytest -q tests/test_mauranger_limit.py tests/test_cut_limits.py tests/test_cut_range.py
```
