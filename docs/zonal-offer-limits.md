# Outages and dispatchable offer limits

The [six-month comparison](zone-outage-audit.md) matched revisions to dated register identities. The [technology breakdown](benchmarks/march-2026-zonal-offer-limits.json) applies the same selection over two 672-quarter UTC windows, 16–22 and 23–29 March 2026. Selection uses the latest version with a reported publication timestamp no later than 00:00 UTC on the preceding day. This is a retrospective convention. The missing early versions listed in the [revision audit](benchmarks/march-2026-zone-outage-revisions.json) still limit the evidence.

## How to interpret the profiles

Each column measures unavailable MW in a bidding zone and production category. Use the tighter constraint where facility and unit outages overlap. Integrate over the reported time boundaries, then average to native quarters. Exclude conflicted identity keys separately in each week. A zero means no matched restriction for that interval. None of these profiles certifies full availability.

The complete study calculation reproduces the previous quarter-hour hash across 18 zones and three aggregation methods. For paired comparisons, exclude any facility whose currently matched rating took effect on or after 16 March. In Centre-South, the 900 MW gas facility `26W-1129698CNTRE` has an implementation date of 21 March. Its excluded contribution is 151,200 MWh in each week. Included restrictions sum to 3,195,240.92 MWh in calibration and 3,392,525.25 MWh in the study across 28 zone and technology combinations. Two independent builds produced identical profiles.

## Market comparison fixed before clearing

Use the [Italian generation cases](italian-generation.md) and original Norwegian A75 archive. Apply restrictions only where the offer has the same zone and technology, a positive preceding-week peak, complete preceding-week generation and a ceiling of 110% of that peak. Keep realized variable production, missing series and unmatched technologies unchanged. The Italian annual capacity allocation does not qualify as a zonal peak. Retain the original supply profile wherever the rule does not apply.

Estimate gross MW as the maximum of 1.10 times generation plus concurrent unavailable MW across the preceding week. Subtract the matched study restriction once, bounded below by zero. A constant restriction then leaves the original ceiling unchanged. Report increases, decreases and intervals where restrictions exceed estimated gross capacity. These ceilings are inferred from output. Availability, plant commitment, bids and water values remain uncertain.

Run the March 47-area market with the original reference and Norwegian changes alone. On the Italian zonal-peak case compare four treatments, unchanged, Norway alone, Italy alone and both. Repeat the unchanged and joint treatment on the charging case. Retain the original prices, schedules and trade bounds as comparison inputs. Evaluate observed output above the inferred ceilings and errors for dispatch, prices, spreads and commercial exchanges. Keep the existing independent comparisons and default settings unchanged.

## Reproduction

Use the [verified register outputs](zone-configuration.md) and [outage revision archives](zone-outage-audit.md). Write to a new directory.

```powershell
$lineage = 'outputs/data-foundation/input-lineage'
$study = 'outputs/data-foundation/italian-generation'
python -m euroenergy.zonal_offer_limits --register "$lineage/verified-zone-configuration-checked-01" --output "$study/restrictions-repeat"
python -m pytest -q tests/test_zonal_offer_limits.py
```

## Results on 23–29 March 2026

The [eight-case comparison](benchmarks/march-2026-zonal-outage-replay.json) reproduced the original reference, zonal-peak and charging solutions. Two separate builds matched all 24 output hashes and every score. Each case cleared the same 672 quarters over 47 areas and 92 corridors. The individual solves took 8.8–11.0 seconds. These are development results.

| Starting case | Adjusted offers | European price €/MWh | Spread €/MWh | Generation MW | Exchange MW | Norway dispatch MW | Italy dispatch MW |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Reference | None | 44.105 | 18.782 | 334.261 | 1,393.017 | 1,430.04 | 621.21 |
| Reference | Norway | 44.105 | 18.781 | 334.387 | 1,392.085 | 1,377.56 | 621.21 |
| Zonal peaks | None | 43.967 | 18.482 | 333.862 | 1,370.234 | 1,340.77 | 590.60 |
| Zonal peaks | Norway | 43.967 | 18.481 | 333.948 | 1,370.150 | 1,230.92 | 590.60 |
| Zonal peaks | Italy | 43.970 | 18.486 | 333.995 | 1,370.626 | 1,340.77 | 590.52 |
| Zonal peaks | Both | 43.970 | 18.485 | 334.081 | 1,370.542 | 1,230.92 | 590.52 |
| With charging | None | 44.525 | 18.641 | 333.509 | 1,371.156 | 1,340.71 | 594.65 |
| With charging | Both | 44.503 | 18.542 | 333.809 | 1,371.494 | 1,230.86 | 596.67 |

All reported errors are MAE. European results use the [unchanged common panel](italian-generation.md#march-results). Norway and Italy dispatch columns use four and twelve matched zone-technology series respectively, covering 2,688 and 8,064 cells. The reference column for Italy measures those same series against the original allocation. None of the cases changed European unserved energy of 38.47 GWh, artificial supply of zero or artificial absorption of 0.952 GWh.

**Norway.** The restrictions apply to NO2 pumped storage and NO2, NO4 and NO5 reservoirs. Estimated offer ceilings increased by 34.81 GWh and decreased by 164.18 GWh across different quarters and technologies. Observed production remained within both sets of ceilings. With Italian zonal peaks, Norway-only adjustments reduced the matched dispatch error by 109.85 MW. A large share of that difference can arise from equivalent choices in the linear program.

**Italy.** The matched series include gas, coal, coal-derived gas, pumped storage and reservoir generation. The correction raised ceilings by 178.17 GWh and reduced them by 271.24 GWh. Output exceeded the inferred ceilings in 85 cells totalling 4,772.33 MWh, up from 63 cells and 4,341.13 MWh. Calabria gas accounts for 2,629.90 MWh in both cases. Adding the matched notices left several observations inconsistent with the inferred limits. The national allocator had 99,485 MWh of excess on the same panel, which highlights the greater effect of the change to zonal peaks.

## Equivalent solutions

For each pair the verifier checks that demand, offers, prices and corridor bounds are identical apart from availability. It recomputes generation costs, unserved load penalties and artificial balancing costs. The historical market has no transmission charges. In each changed quarter it checks whether either solution satisfies both sets of offer limits within 0.00001 MW and whether their objective values agree within €0.0001. This is a sufficient test for a shared optimum within tolerance. Failure leaves open the possibility of another shared solution.

With only the Norwegian correction and Italian zonal peaks, four Norwegian series changed in aggregate across 304 quarters. In 301 quarters total costs were equal within tolerance. In 287 quarters one dispatch was also optimal under the other ceiling. Those 287 quarters accounted for 101.71 MW of the 109.85 MW reduction in MAE. The same check using the original reference found 287 shared solutions contributing 44.66 MW of a 52.48 MW reduction. Apply this interpretation to the single-country trials because simultaneous changes elsewhere also affect the European objective.

**Decision.** Leave the existing offer method in place. The apparent Norwegian improvement depends heavily on which solution the solver chose. The Italian adjustment increased production above the estimated ceiling, and the European generation error rose in every paired comparison. These tests establish no independent price improvement or causal effect of the outages.

## Replay commands

Run the profile build twice, once against each checked register. The study also requires the [Italian data](italian-generation.md#reproduction) and original [Norwegian archive](zonal-replay.md#reproduction). Use the same environment for both runs because the verification compares the original CSV bytes.

```powershell
python -m euroenergy.zonal_offer_limits --register "$lineage/verified-zone-configuration-checked-02" --output "$study/restrictions-second"
python -m euroenergy.zonal_outage_replay --folder "$study/restrictions-repeat" --output "$study/notices-first"
python -m euroenergy.zonal_outage_replay --folder "$study/restrictions-second" --output "$study/notices-second"
python -m euroenergy.zonal_outage_verify --folder "$study/restrictions-repeat" --first "$study/notices-first" --second "$study/notices-second" --output "$study/verified.json"
python -m pytest -q tests/test_zonal_outage_replay.py
```
