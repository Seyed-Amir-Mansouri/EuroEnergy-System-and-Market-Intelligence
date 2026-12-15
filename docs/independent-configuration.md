# Dated production registers in five independent weeks

The [register audit](benchmarks/source-inventory-independent-configuration-2026.json) compares facility and generating-unit identities at the boundaries of the five [verified joint market replays](planning-bridge.md#dated-planning-links-for-independent-replays). Every comparison is retrospective. The assignments change no market offers, demand, transmission limits or physical dispatch. The A95 register describes installed equipment. It cannot establish actual production, operational availability or what was published before a forecast cutoff.

## Scope and acquisition

The [ENTSO-E Transparency Platform](https://transparency.entsoe.eu/) requests use document type A95, business type B11, bidding zone EIC and implementation date. All 18 zones are included across Norway, Sweden, Denmark and Italy. Each study uses the first day of calibration, the first day of the replay and the first day after the replay. The 13 July document serves two adjacent studies. This yields 14 dates and 252 distinct requests. See [ENTSO-E reuse terms](https://www.entsoe.eu/data/transparency-platform/).

| Replay week in 2026 UTC | Register dates |
| --- | --- |
| 18–24 May | 11, 18 and 25 May |
| 6–12 July | 29 June, 6 and 13 July |
| 20–26 July | 13, 20 and 27 July |
| 24–30 August | 17, 24 and 31 August |
| 9–15 November | 2, 9 and 16 November |

On 15 December 2026 the first capture returned 237 documents and 15 HTTP 599 responses. The exact failures were as follows.

| Bidding zone | A95/B11 implementation dates in 2026 with initial HTTP 599 |
| --- | --- |
| NO5 | 6 July |
| SE3 | 29 June, 6 and 20 July, 31 August |
| SE4 | 13 July |
| DK1 | 18 May |
| DK2 | 18 May and 31 August |
| IT-North | 25 May |
| IT-Centre-North | 20 July and 17 August |
| IT-Centre-South | 25 May |
| IT-South | 31 August |
| IT-Sicily | 27 July |

All 15 requests succeeded on the second attempt. No A95 request remains missing in this panel. Every accepted document has a distinct identifier and checksum. The audit checks the zone and control-area EICs, implementation dates, registered units, resource and unit identities, raw checksums, request parameters, retrieval order and chained receipts. Selection excludes 3,973 versions with implementation dates after the requested day. The count includes appearances in separate extracts. The creation timestamp belongs to the retrieved XML and does not prove original publication.

## Capacity quality and exclusions

**Italian capacity and bus assignments are withheld for the August and November weeks.** Internal agreement between a parent and its units missed large scale inconsistencies. On 2 November, 65 facilities reported exactly 1,000 times their 23 March parent rating, even though each of those 65 reconciled with its listed units. One example had parent and unit quantities of 938 on 11 May, 938,000 on 2 November and 1,053 on 9 November, always labeled `MAW`. The latter change also shows why dividing by 1,000 would be unsafe. We retain the original quantities and have no verified replacement ratings.

The check uses Terna's [GenerationPlants workbook](https://dati.terna.it/en/download-center) and [Table 9, page 4](https://download.terna.it/terna/03_IMPIANTI%20DI%20GENERAZIONE_8df305a81b289bb.pdf#page=4) for 31 December 2025. All 20 gross regional totals and the national total agreed within 0.045 MW. There are 914 data rows with no exact duplicates. The 30 repeats of a province, region, type, year and source have different values and are retained. The workbook totals 145,895.1751 MW gross and 143,703.87572 MW net. These are two publications from the same operator.

The review flags an Italian snapshot if either the sum of reported parent MW or the internally reconciled subset exceeds the prior national gross total. This is a conservative scale warning, since the dates, definitions and coverage differ. It cannot certify lower values or determine which individual records are correct. A warning at any of the three dates excludes all seven Italian areas from the week's screened capacity comparison and spatial output. This diagnostic was added after the archive check. It changes no independent model outcomes.

| Implementation date in 2026 | Reported Italian parent MW | Internally reconciled MW | Facilities individually above national reference |
| --- | ---: | ---: | ---: |
| 17 and 24 August, each | 4,002,226 | 3,998,642 | 2 |
| 31 August | 3,960,746 | 3,957,162 | 2 |
| 2 November | 40,894,649 | 40,811,085 | 79 |
| 9 and 16 November, each | 4,327,553 | 4,244,103 | 2 |

The 42 affected documents have `capacity_status=quarantined_scale`. The raw snapshots and raw comparisons retain these data solely for audit. In the screened output, omitted Italian zones and null Italian candidate counts mean unavailable capacity. Zero reconciled capacity in SE2 means no facility passed the unit checks. Neither means zero physical generation. All other dates still require individual record checks. On 25 May multiple Italian parent capacities became zero while individual units retained positive ratings. The comparison discards such incompatible values.

A fresh scale reference can be acquired with `python -m euroenergy.italian_scale_sources --output data/raw/terna/annual-2025/capture-02`. The offline build uses the original workbook and PDF in `capture-01` and verifies both digests before comparison. Review provider terms before redistributing any of the underlying material.

## Comparison with carrying March forward

We compared the register for 23 March with the register from seven days before each replay. Both were compared with the same direct opening extract using the same resource EICs. An exact match requires the complete selected record, including zone, version, reported capacity and all unit details. Repeated facilities count once per study week. The MW comparison includes only facilities with reconciled ratings in all three extracts. It sums absolute MW differences across facility-week pairs.

| Week beginning | Opening records after exclusions | Exact from March | Exact from preceding week | Common MW comparisons | Absolute difference from March (MW) | Absolute difference from preceding week (MW) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 18 May | 477 | 468 | 476 | 307 | 18.9 | 0 |
| 6 July | 478 | 378 | 478 | 250 | 18.9 | 0 |
| 20 July | 478 | 378 | 478 | 250 | 18.9 | 0 |
| 24 August, excluding Italy | 291 | 282 | 291 | 169 | 18.9 | 0 |
| 9 November, excluding Italy | 292 | 271 | 292 | 167 | 32.6 | 0 |
| Total | 2,016 | 1,777 | 2,015 | 1,143 | 108.2 | 0 |

The preceding week's file recovered 238 more exact matches on the screened panel. All 108.2 MW of common rating differences came from Norwegian records. Thirty changes from March retained the earlier implementation date, so comparing only identifiers and dates would miss them. For the full panel, including the suspect Italian versions, the March and preceding-week extracts matched 1,931 and 2,477 of 2,600 opening records. The corresponding raw common-rating differences were 759,546.2 and 24,349,699 MW. The latter regression is preserved in the report. The sensitivity demonstrates why recent data still need scale checks. All three snapshots were downloaded in December, so this measures agreement within a retrospective archive. It does not measure forecast skill or the accuracy of the real plant ratings.

## Weekly assignments

The weekly register uses direct opening and closing snapshots. It excludes any facility with an implementation change from the opening through the closing check inclusive, or with a conflicting boundary projection. The end check is intentionally conservative. The May comparison excludes 91 changed versions, including changes dated 25 May just after the replay. The August closing snapshot omits one facility present in the opening projection. The files retain the reason counts and source digests by bidding zone.

| Week beginning | Stable facilities after scale exclusions | Reconciled facilities | Reconciled units | Reconciled MW | Norwegian hydro bus candidates | Italian bus candidates |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 18 May | 386 | 249 | 527 | 75,141.4 | 39 | 23 |
| 6 July | 478 | 252 | 530 | 75,543.4 | 39 | 24 |
| 20 July | 478 | 252 | 530 | 75,543.4 | 39 | 24 |
| 24 August | 291 | 169 | 447 | 37,148.4 | 39 | Withheld |
| 9 November | 292 | 167 | 443 | 36,681.5 | 39 | Withheld |

The last two rows have narrower geographic coverage. The MW totals cannot be compared as fleet growth. The [Norwegian name and zone screen](zone-configuration.md#norwegian-site-candidates) and [Italian municipal screen](italian-locations.md) retain their original confidence classes. The bus assignments were checked against each replay's dated partition. Neither screen confirms injection sites. The unit files are for historical inspection only. They are unsuitable for operational dispatch or training.

Two builds reproduced nine files byte for byte, including the 16,333-record source inventory. The first 16,081 records retain their original content. None of the records carries forecast eligibility. Use `reconciled.json` for the screened unit set and `candidate-assignments.json` for separate geographic hypotheses. Fields prefixed with `raw` are diagnostics and include implausible quantities. The first local trials in `verified-independent-configuration-01` and `-02` lack this filter and are superseded by `-03` and `-04`.

## Reproduce the comparison

Use the original A95 receipts and XML files, the March [register builds](zone-configuration.md), [national inventory](source-inventory.md#four-additional-national-comparisons), [Norwegian station tables](norwegian-spatial.md), [Italian administrative files](italian-locations.md#reproduction) and two [joint replay builds](planning-bridge.md#dated-planning-links-for-independent-replays). Install the `spatial`, `sequence` and `test` extras. Choose unused output directories. The two builds validate the same pinned source documents against separate upstream inventory, site and replay exports.

```powershell
$base = 'outputs/data-foundation'
$lineage = "$base/input-lineage"
$work = "$base/independent-register-repeat"
New-Item -ItemType Directory -Path $work -ErrorAction Stop
python -m euroenergy.independent_configuration index --attempts 2 --output "$work/index.json"
if ($LASTEXITCODE -ne 0) { throw 'Register evidence missing' }
if ((Get-FileHash "$work/index.json").Hash -ne '6ed3d653988aa50ad24b00bcda40bd6f31ab66c72fc2d169f6cdce00b6aa3177') { throw 'Changed register index' }
foreach ($id in '01','02') {
    $cases = if ($id -eq '01') { 'controls-03' } else { 'controls-04' }
    $sites = if ($id -eq '01') { 'spatial' } else { 'spatial-recheck' }
    python -m euroenergy.independent_configuration verify --original "$lineage/verified-additional-national-$id" `
        --march "$lineage/verified-zone-configuration-checked-$id/stable.json" `
        --cases "$base/dated-planning/$cases" --sites "$base/market-geography/no-march-2026/$sites/hydro_plants.csv" `
        --output "$work/verified-$id"
    if ($LASTEXITCODE -ne 0) { throw $id }
}
foreach ($file in Get-ChildItem "$work/verified-01" -File) {
    if ((Get-FileHash $file.FullName).Hash -ne (Get-FileHash (Join-Path "$work/verified-02" $file.Name)).Hash) { throw $file.Name }
}
python -m pytest -q tests/test_independent_configuration.py tests/test_zone_configuration.py tests/test_source_inventory.py tests/test_italian_scale.py
```

For a new acquisition, set `ENTSOE_API_KEY` locally. Use `python -m euroenergy.independent_configuration_sources --root data/raw/entsoe/priority-independent-configuration-new --attempt 1`. Increment the attempt number only for unresolved requests after checking the failure report. Each attempt writes a fresh folder and records the previous receipts. Use `python -m euroenergy.independent_configuration --root data/raw/entsoe/priority-independent-configuration-new index --attempts N --output new-index.json` with the actual number of attempts. New timestamps, document identifiers and possible revisions require separate review. The verified build accepts the [reviewed source index](../data/independent-generation-registers-2026.json) only. Raw captures, individual identities and bus lists remain local.
