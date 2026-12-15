# French generation and storage connections

For 23–29 March 2026 UTC, **742 direct RTE records at 472 electrical sites** pass a retrospective screen. They represent 99,459.741 MW of reported installed power. All 742 are candidates. The audit assigns **zero** confirmed connection points and **zero** model buses. It changes no dispatch, flows or forecast inputs. [Machine-readable results](benchmarks/rte-connections-2026.json)

The [municipal follow-up](french-spatial.md) adds a separate geographic screen and checks regional allocations against half-hourly RTE observations. It preserves the original two-register audit.

## Scope and evidence

The [register workflow](data-sources.md#french-generation-storage-and-electrical-site-identifiers) selects mainland individual W-EICs in service, with a direct connection and the RTE operator EIC. Each register supplies its own denominator. These are records of generation and storage. Installed power is distinct from export capacity, storage discharge limits and energy.

| Evidence | 31 Dec 2025 records | MW | 30 Sep 2026 records | MW |
| --- | ---: | ---: | ---: | ---: |
| Direct RTE | 829 | 104,244.488 | 848 | 105,157.501 |
| Exact unique site code | 820 | 103,368.588 | 838 | 104,127.951 |
| Operating transformer site in June | 816 | 102,392.588 | 834 | 103,151.951 |
| Operating site and connection at the maximum voltage | 735 | 92,906.077 | 754 | 93,612.365 |
| Also allowing lower levels corroborated by line code, rating and name | 788 | 101,000.061 | 805 | 101,694.424 |

The [16 June 2026 site catalog](https://odre.opendatasoft.com/explore/dataset/postes-electriques-rte/) defines the voltage field as the highest on site. Four September records refer to two sites that had only administrative approval in June. A later connection could be valid. The June catalog cannot establish when it entered service.

We checked 9,221 [overhead](https://odre.opendatasoft.com/explore/dataset/lignes-aeriennes-rte-nv/information/) and 3,825 [underground](https://odre.opendatasoft.com/explore/dataset/lignes-souterraines-rte-nv/information/) segments from the same date. The code checks operating single-circuit segments where a numeric voltage agrees with the sole voltage in the line name. It excludes conflicting ratings and requires both apparent ends to match different, unique operating site or tap codes. Segment repeats count once per line identifier at each site and voltage. The inferred identifier layout uses a five-character first field, L and two alphanumeric characters, then the second field. We also require the unique normalized site name as whole words in a qualifying line name. This interpretation of the identifiers remains an inference. It gives no evidence about the plant's specific bay or internal transformer.

Of the **58** September differences, 51 lower voltages have both line-code and name evidence (8,082.059 MW), one has code evidence alone (52 MW), and four lack a qualifying line (877.357 MW). Two connections exceed the published maximum (203.4 MW). Both have apparent line matches. The audit keeps both unresolved. The other 32 direct records outside the numeric comparison comprise 22 nonnumeric voltages and ten absent site codes.

## March inference

Of 862 distinct direct identifiers, 14 appear only in the earlier group and 33 only in the later group. The other 815 have identical declared sites and voltages. The screen excludes 13 without an operating site, 25 with changed identity, dates, technology or ratings, seven missing required fields and 28 without sufficient voltage evidence. Every candidate has a connection date, version start and unchanged installation identity, municipality, technology, operating evidence and reported ratings across the two observations. Commissioning dates can be missing at both ends.

A screen limited to the maximum voltage gives 692 candidates and 91,415.107 MW. The lower-voltage checks add 50 and 8,044.634 MW. The FR zone is assigned from mainland scope. FR00 is the [planning registry](../data/planning-market-2026.json) external graph assumption. Neither identifier selects a physical bus.

On 15 December 2026 the ODRÉ catalog exposed year-end vintages and a rolling export for 30 September 2026. A separate 31 March or 30 June 2026 snapshot was absent from the queried register family. The 16 June 2026 site export supplied no bus crosswalk or coordinates. The archived [renumbering notice](https://odre.opendatasoft.com/api/v2/catalog/datasets/registre-national-installation-production-stockage-electricite-agrege-311225/attachments/note_d_information_concernant_les_modifications_de_79_codes_eic_v2_pdf) shows why even the earlier extract can contain revised IDs. Neither the March continuity nor historical publication time is established. The latest retrieval time governs the combined evidence. Forecast eligibility is always false.

## Reproduction

Use the archived register manifest, CSVs, associated `*-metadata.json` files and notice transcription under `data/raw/pilot-unit-registry/rte`. The two line tables and their metadata are public RTE data under Licence Ouverte 2.0. The capture command requires a new directory and checks the dated source. Skip capture if the archived line directory already exists. The live URLs can roll over.

```powershell
python -m euroenergy.rte_lines --output data/raw/pilot-unit-registry/rte/lines-2026-06-16
```

```powershell
python -m euroenergy.rte_connections --root data/raw/pilot-unit-registry/rte --output outputs/data-foundation/generation-assets/rte-connections
python -m pytest -q --tb=short tests/test_rte_connections.py tests/test_rte_assets.py
```

The local `observations.csv` retains both snapshots, site states and evidence counts. `march-candidates.csv` includes every direct identifier with changes and exclusion reasons. Compare the summary source and output hashes for the same captured bytes. Two runs produced byte-identical files. A separate CSV comparison using the existing register audit and a second pass over the public line and site tables reproduced all 742 identifiers and the reported MW total.
