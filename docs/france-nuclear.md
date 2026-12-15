# French nuclear outage revisions and market clearing

In the [23–29 March 2026 UTC replay](benchmarks/march-2026-french-nuclear.json), using six monthly files instead of March alone recovered **104 additional notice versions**. Versions that moved an outage beyond March changed the result in all 672 quarters. The March file alone would have put the nuclear offer ceiling below reported production in **537 quarters**. With the additional versions, that count fell to zero.

The [unit-by-unit check](french-unit-check.md) compares the same four dispatches against individual production and withdrawal readings. The national total can conceal discrepancies at individual units. The six-file case still has 28.67 GWh of reported production above individual ceilings within registered ratings.

Against the existing market model, the revised ceiling reduced French nuclear generation MAE by 57% and improved commercial exchange estimates. French and European price errors increased. **Keep the reference configuration for prices.** This is a development experiment prompted by the [July export discrepancy](france-routing.md). It uses no July fit or independent validation scores to set parameters.

## From the archive to a unit limit

1. Read the six December 2025–May 2026 ENTSO-E File Library archives for `UnavailabilityOfProductionAndGenerationUnits_15.1.A_B_C_D_r3.1`. Match France by EIC `10YFR-RTE------C`, combined area type `BZN/CTA`, generation asset and nuclear production type. A filter requiring the literal type `BZN` alone would exclude these French rows.
2. Follow the 218 March notice identifiers through all six archives. Collapse repeated segments of the same version for chronology, retaining the segments for capacity. The March file has 954 versions. Eight of its highest versions are marked superseded. The six files have 1,058 distinct versions. The latest statuses are 171 active, 44 cancelled and three withdrawn.
3. For each UTC day, select the highest version published by 00:00 UTC on the **preceding UTC day**. Then test its status and overlap with delivery. Filtering on overlap first can revive an obsolete outage. Sorting by publication time gave the same applicable selections at all seven cutoffs despite two reversals in publication order. Four to six units each day lost a stale restriction. The mean correction was +5,776 MW and the maximum was +7,075 MW.
4. Match the W-EIC to the [French register and site audit](french-spatial.md). Count each unit once per quarter, taking the lowest MW limit for any overlapping segment. A partial overlap applies for that entire quarter. Without a notice, nameplate capacity supplies only an upper bound. Actual availability remains unknown.
5. Cap the existing `FR/Nuclear` offer at the lower of its original 52,478.69 MW and the sum of the 57 unit limits. Keep the €18/MWh offer price and all other offers, demand and transfer limits fixed. The original ceiling comes from the preceding week's peak plus 10%.

The 57 units total 62,990 MW at 18 registry-linked sites. The reconciled notices apply to 26 units totalling 28,815 MW at 15 sites. Of these, eight have geographic bus candidates totalling 8,245 MW. No injection bus is operator-confirmed. Of 38,304 unit-quarters, 11,086 have an applicable notice, including 9,052 at zero. Two historical unit codes outside the register had no applicable active notices.

Eight notice identifiers have gaps in version numbering across the six files. The [separate A80 audit](outage-revisions.md) recovered all 39 intervening or earlier version numbers. None changed the applied March segments. The archive identifies each retained version's publication time. It cannot certify an exhaustive history or when a particular version first reached a market participant. The register also relies on later snapshots. The cutoffs are a development convention across seven UTC days, including the 29 March clock change. These inputs are ineligible for forecast acceptance. The final-version case deliberately uses hindsight.

## Paired results

All error columns show MAE. Trade columns cover freely cleared commercial exchanges. Physical meter performance requires a separate grid comparison.

| Case | Mean ceiling (MW) | Reported above ceiling (quarters) | French nuclear (MW) | French trades (MW) | All generation (MW) | All trades (MW) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Existing market | 52,479 | 0 | 8,318 | 2,877 | 334.26 | 1,393.02 |
| March file alone | 41,657 | 537 | 2,919 | 2,725 | 322.28 | 1,380.83 |
| Six files, prior-day cutoffs | 47,434 | 0 | 3,589 | 2,642 | 320.04 | 1,365.31 |
| Latest versions, hindsight | 46,686 | 1 | 2,827 | 2,632 | 318.15 | 1,364.48 |

| Case | France (€/MWh) | 38 price areas (€/MWh) | 17 domestic spreads (€/MWh) | French net exports (GWh) | Clearing time, two runs (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Existing market | 33.33 | 44.105 | 18.782 | 2,924.64 | 8.41 / 8.58 |
| March file alone | 47.86 | 45.587 | 18.938 | 1,456.95 | 9.90 / 9.67 |
| Six files, prior-day cutoffs | 43.37 | 44.894 | 18.816 | 2,273.67 | 9.74 / 9.37 |
| Latest versions, hindsight | 43.36 | 44.830 | 18.828 | 2,171.17 | 9.76 / 9.10 |

The apparent generation improvement from March alone comes with 423.40 GWh of reported production above that ceiling. Even the latest versions miss one quarter by 393.1 MW. With prior-day reconciliation the nuclear ceiling binds in 655 quarters. A single offer cannot distinguish available capacity from flexible output, operating constraints or actual bids.

The common panel includes 25,536 prices, 11,424 spreads, 197,049 observed generation values, 18,144 commercial exchanges and 2,016 French exchanges. Each case had 38,471.79 MWh of European unserved demand, 951.68 MWh of artificial absorption and zero artificial supply. The largest zonal balance residual was below 0.000001 MW. The control matched the [audited 47-area market](european-price-evidence.md) exactly on prices and within 0.000001 MW on generation and exchanges.

## Reproduce

Use the [French assignment commands](french-spatial.md#reproduce) to create the links directory and the [March market inputs](nordic-domain.md#reproduction) under `outputs/data-foundation/market-geography/audited-march-2026`. Supply the original six ZIPs under `data/raw/entsoe/generation-outages` with the names and hashes in the [benchmark](benchmarks/march-2026-french-nuclear.json). Check the [source terms](data-sources.md) before reuse. Use fresh output directories.

```powershell
$links = 'outputs/data-foundation/generation-assets/fr-regional-reproduction/links'
$work = 'outputs/data-foundation/france-nuclear-reproduction'
python -m euroenergy.french_nuclear_replay --links $links --output "$work/first"
python -m euroenergy.french_nuclear_replay --links $links --output "$work/second"
python -m euroenergy.french_nuclear_audit --links $links --first "$work/first" --second "$work/second" --output "$work/verify"
python -m pytest -q tests/test_french_nuclear.py
```

The audit reconstructs all 38,304 unit-quarters per outage case with a separate interval calculation, then recomputes scores from the saved market tables. Both runs produced identical table hashes and scores. Compare `verified.json` with the benchmark except for timings. The 141 daily notice segments in `notice-evidence.json` use `euroenergy.source/1` and remain local. The published report includes their digest.
