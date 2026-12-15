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
