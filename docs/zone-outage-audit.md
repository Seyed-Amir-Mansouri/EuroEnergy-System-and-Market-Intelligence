# Outage restrictions across 18 bidding zones

The [March comparison](benchmarks/march-2026-zone-outage-audit.json) matches facility and machine identifiers to the [reconciled register](zone-configuration.md) before estimating reported capacity restrictions for 23–29 March 2026 UTC. This is a historical diagnostic. The numbers represent unavailable MW integrated over time. They cannot establish actual foregone generation, unserved energy or a forecast input. The workflow leaves market clearing and the forecast holdout unchanged.

## March archive alone

The March 2026 [ENTSO-E generation and production outage archive](https://transparencyplatform.zendesk.com/hc/en-us/articles/16652173943828-Planned-Unavailability-Changes-in-Actual-Availability-of-Generation-Production-Units-15-1-A-15-1-B-15-1-C-15-1-D) contains 4,832 bidding-zone segments, 4,007 distinct versions and 1,329 notice identifiers in the 18 areas. Of these identifiers, 59 have only superseded versions in this monthly file. The result depends on how these gaps are handled.

| Version selection | Asset keys observed | Matched keys | Distinct matched facilities | Parent MW | Integrated restriction (MWh) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Published by the preceding UTC midnight | 98 | 74 | 72 | 37,705.8 | 3,643,665.25 |
| Highest version present in March | 113 | 82 | 78 | 39,889.8 | 3,757,406.60 |
| Only versions marked current | 110 | 79 | 76 | 39,546.8 | 3,611,168.90 |

The first case selects the last version with a reported publication timestamp no later than 00:00 UTC on the preceding day. This is a development convention. The other cases use later information. All three choose a version before checking active status and delivery overlap. A cancellation supersedes earlier active segments.

The absolute change from the first to the second case sums to 247,990.28 MWh across 18 zones and 672 quarters. Dropping superseded records from the second reduces the total by 146,237.70 MWh. No calculation from this single archive proves historical availability. Zero in a profile means no matched restriction for the period. Missing notices, missing assets and unresolved capacity are possible.

## Identity and time checks

An asset key combines bidding zone, production facility or generating unit type and EIC. Require matching zone, technology, date eligibility and a positive reconciled rating. Discard any key with conflicting selected segments. Of the 24 excluded keys under the preceding-midnight convention, 11 are absent from the opening register, ten fail the capacity or technology reconciliation, one changes date, one lacks an asset type, and one conflicts on zone. Kilberget (`46WPU0000000224N`) appears as SE1 in the notice and SE4 in the register. A NO5 notice has no asset type for `50WP000000008791`. Neither is reassigned.

For each period with constant capacity, take the lowest reported available MW on each asset. The facility's available power cannot exceed either its own limit or the sum of its machines' available MW. Unrestricted machines retain their registered rating for this calculation. Adding both levels of restrictions would overstate the first and second cases by **6,710 MWh** each. The model does not resolve other unobserved simultaneous outages.

In the first case 22 asset keys have boundaries within a quarter. The [event calculation](../euroenergy/zone_outage_audit.py) splits each quarter at every reported boundary. A [separate reader](../euroenergy/zone_outage_minutes.py) uses the source CSV to rebuild one-minute arrays of available capacity and averages them over each quarter. It verifies exact minute timestamps and checks all 36,288 zone-quarter values across the three cases. The maximum absolute difference was below 2e-12 MW.

## Reproduction

Use the [paired register outputs](zone-configuration.md#acquisition-and-reproduction) and `2026_03_UnavailabilityOfProductionAndGenerationUnits_15.1.A_B_C_D_r3.1.zip` in `data/raw/entsoe/generation-outages`. Both runs produced identical three-profile sets and reports. The report binds the source and capacity hashes and the quarter-hour profile checksums.

```powershell
$one = "$lineage/zone-notices-first"
$two = "$lineage/zone-notices-second"
python -m euroenergy.zone_outage_audit --folder $first --output $one
python -m euroenergy.zone_outage_audit --folder $second --output $two
if ((Get-FileHash "$one/verified.json").Hash -ne (Get-FileHash "$two/verified.json").Hash) {
    throw 'Outage comparisons differ'
}
python -m euroenergy.zone_outage_minutes --folder $second --outputs $one
python -m pytest -q tests/test_zone_outage_audit.py
```
