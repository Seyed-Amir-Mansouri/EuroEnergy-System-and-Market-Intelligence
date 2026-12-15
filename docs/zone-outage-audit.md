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

## Revisions that move an outage out of March

Use the [six-month comparison](benchmarks/march-2026-zone-outage-revisions.json) for historical diagnostics. A notice can stop appearing in the March file when the operator moves the outage to a different month. Keeping its earlier version can overstate the unavailable capacity. The effect is material even with unchanged asset mappings.

| Version evidence at the preceding UTC midnight | Matched asset keys | Integrated restriction (MWh) | Change from preceding row (MWh) | Zone-quarters changed |
| --- | ---: | ---: | ---: | ---: |
| March publication records | 74 | 3,643,665.25 | — | — |
| Six months of publication records | 71 | 3,543,725.25 | −99,940.00 | 1,588 |
| Additional API creation-time sensitivity | 70 | 3,503,319.55 | −40,405.70 | 672 |

The first reduction splits into 52,080 MWh in NO2, 13,420 MWh in NO5 and 34,440 MWh in IT-Sicily. It also removes the overlap between facility and machine restrictions in the single-month comparison. The additional sensitivity affects IT-Centre-South only. Two builds reproduced the files byte for byte. An independent one-minute calculation reproduced all 36,288 values within 2e-12 MW.

**Monthly evidence.** For the 1,329 March notice identifiers, the six monthly files from December 2025 through May 2026 contain 8,834 segments representing 4,343 versions. The 336 additional versions reduce the number of histories with only superseded versions from 59 to five. All 54 newly located current versions fall outside the study week. The calculation uses the reported version publication times. It applies the latest version visible at each cutoff before testing delivery overlap.

**API evidence.** The five remaining histories cover IT-North, IT-Centre-South and IT-Sicily. Requests to the [ENTSO-E Web API](https://web-api.tp.entsoe.eu/api) on 15 December 2026 covered calendar year 2026 using A80, the original notice identifier and bidding-zone EIC. The IT-North request for `HvTzYjRz-EP1anUnyl6Ydw` returned HTTP 400 because 209 documents exceeded the limit of 200. Offsets 0 and 200 returned all 209. The four planned histories and one forced history total 224 distinct revisions. Among these, 127 revisions match 408 monthly segments on asset, outage type, interval, status, MW and publication time to the second. The other 97 revisions cover delivery outside the week. They have creation timestamps only. The sensitivity waits until the creation second has elapsed before allowing one to displace an obsolete restriction. It cannot introduce a new restriction.

**Remaining gaps.** All five targeted histories have consecutive numbers through the highest observed API version. Fourteen other monthly histories lack earlier versions, including nine used in the six-month comparison. The [report](benchmarks/march-2026-zone-outage-revisions.json) lists those identifiers and missing numbers. Every gap precedes the first observed version of the corresponding notice. Additional archives or earlier API histories would be needed to check those prefixes. The study does not establish a complete population of notices, an original publication timestamp for the extra API versions, or forecast eligibility.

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

For the cross-month comparison, use the same six monthly archives as the [outage revision study](outage-revisions.md). The [reader](../euroenergy/zone_outage_revisions.py) pins each ZIP checksum and selects only the 18-zone March notice identifiers from adjacent months. Place the original targeted API receipts and payloads under `data/raw/entsoe/priority-outage-2026/batch-01` and `pages-01`. Use a new destination for every build.

```powershell
python -m euroenergy.zone_outage_revisions --folder $first --output "$lineage/revisions-first"
python -m euroenergy.zone_outage_revisions --folder $second --output "$lineage/revisions-second"
if ((Get-FileHash "$lineage/revisions-first/verified.json").Hash -ne (Get-FileHash "$lineage/revisions-second/verified.json").Hash) {
    throw 'Revised outage comparisons differ'
}
python -m euroenergy.zone_outage_minutes --folder $second --outputs "$lineage/revisions-first" `
    --revisions data/raw/entsoe/priority-outage-2026
python -m pytest -q tests/test_zone_outage_revisions.py
```

For a new API capture, set `ENTSOE_API_KEY` and keep the results separate from the checked receipts. These requests retrieve the same five Italian histories. The offset queries reproduce the recovery of the IT-North history. Review changed publication evidence, archive contents, terms and receipt hashes before updating any reference.

```powershell
$history = 'data/raw/entsoe/priority-outage-2026'
python -m euroenergy.zone_outage_revisions --capture initial --output "$history/batch-02"
python -m euroenergy.zone_outage_revisions --capture pages --output "$history/pages-02"
```
