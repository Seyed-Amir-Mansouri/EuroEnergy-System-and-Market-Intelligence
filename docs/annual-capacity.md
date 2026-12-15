# Annual capacity checks for 2026

The [capacity comparison](benchmarks/source-inventory-annual-capacity-2026.json) checks 36 documents from two ENTSO-E products across four control areas and 18 bidding zones. It compares 17 dated generation registers with the annual production-unit listing. It also checks the [stable March register](zone-configuration.md) separately. These files are retrospective and separate from market dispatch and the forecast holdout.

## What the sources measure

[Installed generation capacity by type](https://transparencyplatform.zendesk.com/hc/en-us/articles/16648300912916-Installed-Generation-Capacity-Aggregated-14-1-A) reports annual net MW by production type. [Installed capacity per production unit](https://transparencyplatform.zendesk.com/hc/en-us/articles/16648452972180-Installed-Capacity-Per-Production-Unit-14-1-B) describes existing and planned facilities. The published scope includes facilities rated at least 100 MW. We also retain 48 reported records below 100 MW, including zero ratings. The comparison uses the 1 January 2026 reference date. It does not interpret annual capacity as contemporaneous availability.

A production unit here is a **facility**. It may contain several generating machines. The two annual products cover different populations. Do not add the unit listing to the aggregate or add the bidding-zone listing to its parent control area. The annual and dated records may have the same provider. Agreement supports a registry link, with no independent confirmation of physical injection or operating status.

| Area | A68 control area (MW) | A68 zone sum (MW) | Unambiguous A71 facilities | Listed A71 MW |
| --- | ---: | ---: | ---: | ---: |
| Norway | 41,056.3 | 41,056.3 | 146 | 28,358.4 |
| Sweden | Unavailable | 44,028.0 | 117 | 28,325.2 |
| Denmark | 14,868.53 | 14,872.73 | 24 | 8,368.4 |
| Italy | 107,858.0 | Unavailable | 187 | 72,618.0 |

Norway's zone sums agree with all 11 control-area technologies. Denmark's seven common categories agree. The zonal returns also report 4.2 MW under B11, absent from the control-area document. That difference remains open. Italy's A68 total is 35,845.876 MW below the December 2025 [Terna net total](independent-configuration.md#capacity-quality-and-exclusions). Coverage and classification require reconciliation before either is used to replace individual ratings.

## Matching production units

The 2026 listing from the four control areas contains **474 unambiguous records with 137,670 MW**. All 474 have matching zone-level records. The same Swedish conflict appears at both levels. The parser drops 172 previous-year series from the four control returns. It counts an identical Italian 150 MW filing once and excludes both alternatives for a Swedish EIC reported at 1,040 and 1,100 MW. The source order cannot decide which rating to use.

Positive matches require the same EIC, name, technology, bidding zone, zone EIC, voltage and capacity. Of 475 stable March facilities, 455 match on all fields for 132,788.6 MW. Fourteen have attribute differences, three lack an annual counterpart, two have matching zero ratings and one has conflicting annual records. The [machine-readable tables](benchmarks/source-inventory-annual-capacity-2026.json) separate results for every zone.

| Evidence level for March | Facilities | Matched parent MW |
| --- | ---: | ---: |
| Annual match and reconciled A95 machines | 297 | 90,941.3 |
| Annual match without a reconciled machine list | 158 | 41,847.3 |

The second group includes **52 of SE2's 54 stable facilities, totalling 9,046 MW**. One other SE2 facility has a rating discrepancy and one has no annual counterpart. SE2 still has no reconciled set of individual generating machines. The annual evidence supports the parent record only. Neither group supplies an operator-confirmed network bus.

The [Italian scale exclusions](independent-configuration.md#capacity-quality-and-exclusions) remain in force. On 2 November, 65 dated ratings equal 1,000 times the positive annual figure for the same EIC. Those diagnostics agree with the March cross-check. The annual values cannot certify a later correction.

## Access and source history

The query period is 31 December 2025 at 23:00 UTC through 31 December 2026 at 23:00 UTC, end exclusive. The returned native interval must be `P1Y`. The requests use process A33 and document A68 or A71. The two products were requested for each of the 22 areas on 15 December 2026. Of 44 scopes, 36 returned usable data. All 22 A71 scopes succeeded.

- The Swedish control-area A68 request and A68 for IT-North, IT-Centre-North, IT-Centre-South, IT-South, IT-Calabria, IT-Sicily and IT-Sardinia returned HTTP 200 acknowledgements with reason 999 and no matching data. Keep the four-zone Swedish sum and the Italian control-area figure at their original reporting levels.
- The first requests for NO1 A68, SE1 A71 and IT-South A68 returned HTTP 599. The retry recovered the first two. The last returned the no-data acknowledgement above.
- The [reviewed index](../data/annual-capacity-2026.json) binds the source digests, raw requests, creation and retrieval times, document revision, aggregation, geographic scope, counts and exclusions to the inventory. Neither a reported revision number nor XML creation establishes the first publication date. [ENTSO-E reuse terms](https://www.entsoe.eu/data/transparency-platform/) apply.

## Reproduction

Use the original `controls-01`, `zones-01` and `zones-02` folders under `data/raw/entsoe/priority-annual-capacity-2026`, the March registers and both screened [independent builds](independent-configuration.md#reproduce-the-comparison). Two builds reproduced eight files byte for byte, including the 16,369-record inventory. No records are forecast eligible. Preserve unit and facility exports locally.

```powershell
$lineage = 'outputs/data-foundation/input-lineage'
python -m euroenergy.annual_capacity_inventory index --attempts 2 --output "$lineage/annual-index-repeat.json"
if ($LASTEXITCODE -ne 0) { throw 'Annual evidence mismatch' }
if ((Get-FileHash "$lineage/annual-index-repeat.json").Hash -ne '06fdb6cae0a9c1b6edb4fa29026e18a2dfe47a3d0bb842beaff785661d830dba') { throw 'Changed index' }
foreach ($id in '01','02') {
    $parent = if ($id -eq '01') { '03' } else { '04' }
    python -m euroenergy.annual_capacity_inventory verify --original "$lineage/verified-independent-configuration-$parent" `
        --march "$lineage/verified-zone-configuration-checked-$id/stable.json" --output "$lineage/annual-repeat-$id"
    if ($LASTEXITCODE -ne 0) { throw $id }
}
foreach ($file in Get-ChildItem "$lineage/annual-repeat-01" -File) {
    if ((Get-FileHash $file.FullName).Hash -ne (Get-FileHash (Join-Path "$lineage/annual-repeat-02" $file.Name)).Hash) { throw $file.Name }
}
python -m pytest -q tests/test_annual_capacity.py tests/test_independent_configuration.py tests/test_source_inventory.py
```

For fresh captures set `ENTSOE_API_KEY` locally and choose a new root. Use the retry command only after a transient failure. The versioned index continues to require the reviewed receipts.

```powershell
$root = 'data/raw/entsoe/annual-capacity-repeat'
python -m euroenergy.annual_capacity_sources --mode controls --output "$root/controls-01"
python -m euroenergy.annual_capacity_sources --mode zones --output "$root/zones-01"
python -m euroenergy.annual_capacity_sources --mode zones --retry "$root/zones-01" --output "$root/zones-02"
```
