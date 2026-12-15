# How moved outages change historical inputs

The same outage can appear in several delivery months. A later notice can move the entire outage into a different month. Reading only the files for the dates being modelled can then retain a limit the operator already revised. The order of operations matters. First select the highest version published by the cutoff across the supplied files. Then apply status, delivery overlap and the lowest limit per unit per quarter.

For **1 January–12 April 2026 in Germany–Luxembourg**, adding the May file removed 316 daily notice segments. Counts changed in all 9,788 development quarters. The more complete archive improved the reconstruction of unit notices. Neither model using the revised counts beat the previous day's price on the available development sample. Preserve the existing forecast selection and the [DE-LU acceptance rules](pilot-validation.md#germany-luxembourg-acceptance-period).

## Archive and document evidence

The [revision audit](benchmarks/outage-revisions-2026.json) compares six monthly files of [ENTSO-E generation outage data](https://transparencyplatform.zendesk.com/hc/en-us/articles/16652173943828-Planned-Unavailability-Changes-in-Actual-Availability-of-Generation-Production-Units-15-1-A-15-1-B-15-1-C-15-1-D) from December 2025 through May 2026 against individual A80 histories. The [archive hashes](benchmarks/march-2026-french-nuclear.json) identify the exact ZIPs. Requests to the [Transparency Platform Web API](https://web-api.tp.entsoe.eu/api) use the notice identifier, bidding-zone EIC and a UTC delivery year. The [request list](../euroenergy/outage_revision_archive.py) freezes all 28 requests. Their local receipts include retrieval times and checksums. Check ENTSO-E terms before reuse. No source ZIPs or credentials are included.

| Cross-check | DE-LU development | French nuclear replay |
| --- | ---: | ---: |
| Notice histories selected | 9 | 8 |
| Versions in both sources | 34 | 72 |
| Monthly segments checked against the XML profiles | 105 | 306 |
| Additional versions in the API | 13 | 39 |
| Missing numbers up to the highest version found, after merging | 0 | 0 |

The 25 successful ZIPs contained 196 XML documents, including 38 byte-identical repeats. In all 106 shared versions, the asset, interval, status and MW profile matched. The monthly version publication timestamp truncated to seconds matched the API document creation time. A03 curve positions use one-minute offsets. The audit checks the quantity on every overlapping step against the archived segment, including month boundaries. All 52 newly recovered versions cover delivery intervals outside the relevant comparison windows. Even so, a later version moving an outage elsewhere can supersede an earlier restriction.

**Limits of the evidence.** The individual requests cover all eight incomplete French sequences, the five incomplete or superseded DE-LU histories applied in the development run and four further histories affected by the May file. Another 49 of 3,928 DE-LU identifiers have gaps or superseded latest flags in the six files and were absent from both sets of active development snapshots. They were outside the targeted API check. A contiguous sequence to the highest observed number cannot rule out later versions, missing identifiers or delayed publication. Original availability remains unverified.

Three French requests returned HTTP 200 with acknowledgement 999, “No matching data found”. These concerned `aBW7XE01jAulDWF499lcJQ` for 2017 and `Ry5Sic3B7qqfGzZplJbVOg` for 2016 and 2017, each for the entire UTC calendar year. The 2018 and 2020 queries recovered the remaining version numbers for these two cancelled notices. All 141 applied [French nuclear segments](france-nuclear.md) remained unchanged.

## Effect on the DE-LU development clock

The original five-file reconstruction matched the saved 5,961 segments. All three diagnostics use the prior day's 11:00 Berlin cutoff and 102 local delivery days ending at 22:00 UTC on 12 April, exclusive. Each unit-quarter contributes at most one count, even when multiple active notices overlap.

| Inputs | Daily segments | Distinct notices | Unit-quarters with a notice | Unit-quarters at zero MW |
| --- | ---: | ---: | ---: | ---: |
| December–April files | 5,961 | 909 | 396,725 | 239,586 |
| December–May files | 5,645 | 905 | 368,345 | 212,170 |
| Six files plus a creation-time sensitivity | 5,544 | 904 | 361,541 | 205,366 |

The six-file run uses the monthly `VersionPublicationTimestamp(UTC)` and removes stale segments for six notices. It reduces counts by up to six units per quarter. The original source inventory remains reproducible. It describes the five-file experiment and should be interpreted with this correction.

The final row tests what would happen if an API-only document became available one second after creation. For unit `11WD8MARK1H---EE`, the monthly files retained a superseded restriction starting 5 January 2026. A80 revisions 2–4 were created on 23 June 2023 for a June–July 2026 interval. This assumption removes 101 additional daily segments and 6,804 unit-quarters. For unit `11WD7VOLK5S-HKVM`, revision 5 moved delivery into an earlier year but was created on 24 April 2026. It cannot change the prior development inputs. The sensitivity is excluded from all forecast runs. The comparison never substitutes an API creation time for a confirmed publication time.

## Paired development scores

The [repeated comparison](benchmarks/de-lu-outage-development-2026.json) uses the Luxembourg development revision archive and a separate development-only outcomes file. At the 15 March 10:00 UTC fit cutoff, 3,744 of 7,104 training quarters were usable. Of 2,684 potential development outcomes, 580 matched all required predictors on 19–20 March, 1–2 April and 7–9 April in Berlin time. Only four quarters on 2 April matched. The small, uneven sample limits generalization.

| MAE (€/MWh) | Without notice counts | Five files | Six files |
| --- | ---: | ---: | ---: |
| Ridge | 48.68 | 52.29 | 52.37 |
| Gradient boosting | 52.79 | 52.00 | 55.60 |

On those same 580 quarters the 24-hour persistence error was €32.49/MWh and the 168-hour error was €62.22/MWh. Every non-outage predictor, price, control forecast and fit cutoff agreed. Both runs reproduced each case's exports byte for byte and the saved predictions reproduced all MAEs. This comparison says nothing about performance on the sealed 13 April–10 May holdout.

## Reproduce

Use the original six generation outage ZIPs under `data/raw/entsoe/generation-outages`, the saved five-file development run under `outputs/pilot/de-lu-walk-forward` and the [development archives](pilot-validation.md). Supply the four A80 capture folders or create them once with `ENTSOE_API_KEY` set. Fresh responses may change. The acquisition command requires new folders.

```powershell
$raw = 'data/raw/entsoe/revision-2026'
foreach ($batch in @('batch-01', 'batch-02', 'batch-03', 'batch-04')) {
    python -m euroenergy.outage_revision_archive --batch $batch --output "$raw/$batch"
}
```

The remaining steps run offline. The audit reads outage facts and the original development metadata. The two forecast comparisons use only the named pre-holdout files for prices. Choose a new output directory.

```powershell
$work = 'outputs/data-foundation/outage-reproduction'
$meta = 'outputs/pilot/verification-2026-12-04/de-lu-public-snapshot-metadata'
python -m euroenergy.outage_revision_audit --archive $raw --output "$work/audit"
$common = @('--archive-root','data/raw/entsoe','--include-outages','--evaluation-prices',"$meta/development-outcomes-only.csv",'--price-revisions',"$meta/luxembourg-price-development-revisions.csv")
foreach ($run in @('first', 'second')) {
    python -m euroenergy forecast-development @common --output "$work/$run/original"
    python -m euroenergy forecast-development @common --outage-revision-month 2026-05 --output "$work/$run/six_months"
}
python -m euroenergy.outage_feature_comparison --first "$work/first" --second "$work/second" --audit "$work/audit" --output "$work/development.json"
python -m pytest -q tests/test_outage_revisions.py tests/test_entsoe_outages.py tests/test_french_nuclear.py
```

The repeated audit produced identical receipts, segment tables, features and summary. Compare `audit.json` and `development.json` with the checked-in reports. Environment, source paths and serialization can affect byte hashes. Neither workflow verifies auction closures or original day-ahead price revisions.
