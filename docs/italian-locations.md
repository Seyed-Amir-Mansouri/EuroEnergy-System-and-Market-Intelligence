# Italian generation locations for 23–29 March 2026

The [reproducible screen](benchmarks/italian-locations-2026.json) identifies **45 facilities with one candidate bus each**, covering 21,252 MW at 36 model buses. Seven buses have several candidate facilities. All links are geographic hypotheses. No operator has confirmed the injection bus of any of these units. The exercise changes no dispatch, flows or forecast inputs.

## Population and evidence

The [dated A95 register](zone-configuration.md) contains 187 stable Italian production facilities with 73,292 MW of reported parent capacity. Of these, 138 have matching positive parent and unit capacities and matching technology, representing 58,202 MW. Each of the 138 has one listed unit. The candidates cover **32.61% of these facilities and 36.51% of their MW**. The other 93 reconciled facilities account for 36,950 MW. Keep the 49 excluded parents separate. The 187 facilities form a register sample, with no claim to complete coverage of Italy.

| Bidding zone | Stable facilities | Candidate facilities | Candidate MW |
| --- | ---: | ---: | ---: |
| North | 83 | 24 | 11,554 |
| Centre-North | 8 | 2 | 786 |
| Centre-South | 33 | 7 | 3,524 |
| South | 16 | 2 | 1,169 |
| Calabria | 11 | 4 | 2,055 |
| Sicily | 21 | 1 | 794 |
| Sardinia | 15 | 5 | 1,370 |

[Terna’s Gaudì guide](https://download.terna.it/terna/0000/0653/95.PDF#page=24) describes Istat location identifiers. We tested whether the A95 location string combines a three-digit region with a six-digit municipality. The guide does not establish that encoding for the A95 field. It also cannot distinguish a registered address from a physical connection. The facility and every listed unit must report exactly the same nine digits. Of the 187 facility strings, 171 match a current region and municipality, seven require leading zeros, three use superseded Sardinian codes and six are zero.

The screen uses Istat’s [municipality list of 21 February and Sardinian crosswalk effective 1 January 2026](https://www.istat.it/classificazione/codici-dei-comuni-delle-province-e-delle-regioni/) and both [1 January 2026 boundary products](https://www.istat.it/notizia/confini-delle-unita-amministrative-a-fini-statistici-al-1-gennaio-2018-2/). The February list has 7,894 municipalities. Each January layer has 7,896. All 112 distinct codes tested, including sensitivity cases, occur in both layers. The crosswalk covers 377 former Sardinian codes. Three facilities share the same superseded code, so applying that correspondence alone would not demonstrate their physical locations. Boundary matching and summaries are EuroEnergy calculations using Istat data under the [Istat reuse terms](https://www.istat.it/note-legali/).

## Tests of the location assumptions

The March replay contains 592 Italian buses. Removing six DC buses and the Messina reporting junction leaves 585 AC substations. The Corsican transit point belongs to the French grid and is outside this population. The assignment checks the Italian partition against all nine [dated replay windows](planning-bridge.md#dated-planning-links-for-independent-replays). This checks consistency within the model. The same underlying grid is used throughout.

Project bus coordinates to WGS 84 / UTM zone 32N and require strict containment. Generalized and detailed polygons must select the identical set of substations before applying the bidding-zone and registered-voltage filters. Ten records in five municipalities are sensitive to polygon detail. Seven would otherwise pass the earlier checks. The screen leaves all ten unresolved.

| Rule on the reconciled population | Unique candidates | MW |
| --- | ---: | ---: |
| Exact code, both polygons and same bidding zone, ignoring voltage | 38 | 14,546 |
| Also require exact registered voltage | 45 | 21,252 |
| Also allow normalized location strings and old Sardinian codes | 46 | 22,190 |

Voltage removes 11 otherwise unique assignments covering 3,598 MW and distinguishes 18 facilities covering 10,304 MW that previously had several candidates. Of 19 cases with the right zone but no matching voltage, 18 are at 132 or 150 kV, absent from this grid. No nearby high-voltage bus is substituted. The retained set has 33 candidates at 380 kV and 12 at 220 kV. A further 31 facilities have multiple same-voltage buses. Location normalization adds one potential assignment. That sensitivity stays outside the primary set.

## Reproduction

Install the spatial and test extras and reuse the two verified [March source builds](zone-configuration.md). The four original Istat files and their receipt are required locally under `data/raw/istat/administrative-2026/capture-01`. For a new acquisition run `python -m euroenergy.italian_location_sources --output data/raw/istat/administrative-2026/capture-02` and review the new receipt and edition separately. The current municipality URL can change. The historical workflow checks all four files and the pinned receipt. Preserve raw and unit-level files locally under the applicable [ENTSO-E terms](https://www.entsoe.eu/data/transparency-platform/).

```powershell
$base = 'outputs/data-foundation'
$work = "$base/italian-assignments-repeat"
foreach ($id in '01','02') {
    python -m euroenergy.italian_locations --stable "$base/input-lineage/verified-zone-configuration-checked-$id/stable.json" --output "$work/march-$id"
    if ($LASTEXITCODE -ne 0) { throw $id }
}
foreach ($name in 'assignments.json','report.json') {
    if ((Get-FileHash "$work/march-01/$name").Hash -ne (Get-FileHash "$work/march-02/$name").Hash) { throw $name }
}
python -m pytest -q tests/test_italian_locations.py tests/test_zone_configuration.py
```

The two local builds matched byte for byte. Each local record includes the original facility and unit strings, implementation date, capacity flags, zone, planning area, both containment results, voltage matches and first exclusion reason. Multiple flags can apply to one record. Only the aggregate report is versioned.
