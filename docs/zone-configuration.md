# Dated generation registers for 18 bidding zones

The [five later studies](independent-configuration.md) extend the comparison to 14 additional dates. A separate Italian capacity scale check excludes the August and November registers from screened quantitative results, including otherwise consistent unit ratings. The March evidence below retains its original scope.

The [verified register inventory](benchmarks/source-inventory-zone-configuration-2026.json) links 478 facilities to 18 bidding zones and 18 planning areas on 23 March 2026. All 54 requested ENTSO-E A95/B11 responses are present after two retries. The opening register lists 652 distinct generating units. **306 of the 475 facilities with stable records** pass the additional unit capacity and technology checks. These 306 account for 580 generating units and 95,037.5 MW. This is a conservative set of internally consistent ratings. Operating status, outage-adjusted capacity, historical dispatch and injection points require independent evidence.

## Coverage by area

Opening counts and ratings refer to 23 March. The final three columns use the full-week checks. The register keeps Norway, Sweden, Denmark and Italy's bidding zones separate within the respective control areas `10YNO-0--------C`, `10YSE-1--------K`, `10Y1001A1001A796` and `10YIT-GRTN-----B`. Zero reconciled capacity means this sample supplies no facility that passes every check in that zone. A zero must never replace a missing offer.

| Zone | Planning node | Facilities | Units | Facility MW | No unit list | Stable facilities | Reconciled facilities | Reconciled MW |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| NO1 | NOS1 | 19 | 67 | 2,652.3 | 0 | 19 | 19 | 2,652.3 |
| NO2 | NOS2 | 44 | 113 | 10,186.6 | 0 | 43 | 43 | 10,065.6 |
| NO3 | NOM1 | 31 | 111 | 4,023.5 | 0 | 31 | 31 | 4,023.5 |
| NO4 | NON1 | 24 | 72 | 4,814.7 | 0 | 23 | 22 | 3,907.7 |
| NO5 | NOS3 | 28 | 69 | 6,702.1 | 0 | 28 | 28 | 6,702.1 |
| SE1 | SE01 | 26 | 21 | 7,142.0 | 15 | 26 | 3 | 635.0 |
| SE2 | SE02 | 54 | 5 | 9,291.0 | 52 | 54 | 0 | 0.0 |
| SE3 | SE03 | 27 | 17 | 10,474.2 | 17 | 27 | 3 | 2,864.0 |
| SE4 | SE04 | 12 | 6 | 2,598.0 | 9 | 12 | 1 | 450.0 |
| DK1 | DKW1 | 16 | 16 | 5,412.2 | 1 | 16 | 12 | 2,883.1 |
| DK2 | DKE1 | 9 | 13 | 3,956.2 | 0 | 9 | 6 | 2,652.2 |
| IT-North | ITN1 | 84 | 67 | 38,689.0 | 17 | 83 | 65 | 33,551.0 |
| IT-Centre-North | ITCN | 8 | 4 | 2,264.0 | 4 | 8 | 4 | 1,668.0 |
| IT-Centre-South | ITCS | 33 | 24 | 12,233.0 | 9 | 33 | 23 | 8,202.0 |
| IT-South | ITS1 | 16 | 11 | 6,787.0 | 5 | 16 | 11 | 3,917.0 |
| IT-Calabria | ITCA | 11 | 7 | 4,160.0 | 4 | 11 | 7 | 3,132.0 |
| IT-Sicily | ITSI | 21 | 18 | 6,402.0 | 3 | 21 | 18 | 5,538.0 |
| IT-Sardinia | ITSA | 15 | 11 | 2,907.0 | 4 | 15 | 10 | 2,194.0 |
| **Total** | | **478** | **652** | **140,694.8** | **140** | **475** | **306** | **95,037.5** |

## Effective dates and quality checks

- The parser excludes 529 future versions on 1 January, 463 on 23 March and 461 on 30 March. Both projections agree with the corresponding direct requests for every zone. Three facilities have an implementation date on or between the March boundaries. Tjørhom changes from 121 to 122 MW and Rana from 507 to 524.9 MW on 27 March. The Italian Pont Ventoux record takes effect on 23 March. None enters the stable subset.
- In IT-North the 150 MW machine `26WPONTVENTOUX1J` occurs twice under the same facility and effective date. Identical XML elements after canonicalization count once and remain flagged. Conflicting versions, repeated effective dates and multiple assignments of one unit stop the build.
- The stable population has 139,916.8 MW in parent ratings. The capacity filter excludes 169 facilities. Overlapping reasons include 140 absent unit lists, 28 mismatches between parent and summed unit MW, three missing or zero parent ratings, and four disagreements in production technology. The capacity check requires positive ratings and an absolute difference no greater than 0.000001 MW. A mismatch can reflect a different vintage or incomplete breakdown. Keep both source values.
- **IT-Centre-South requires particular care.** All three captures list 13,068,005 MW for generating unit `26WUUUUUUBUSSI19` under the 122 MW facility `26W-S13BSSUBUSSD`. The suspect value matches the digits of location `013068005`. The parser preserves the reported value as evidence and excludes the facility from reconciled capacity. The cause remains unverified. Never use `raw_unit_mw_unchecked` as a capacity estimate.
- SE2 has 54 facilities. Only two show individual units, and both have discrepancies. Preserve the existing zonal supply assumptions until a reconciled source is available.

## How to interpret the register

The [ENTSO-E product description](https://transparencyplatform.zendesk.com/hc/en-us/articles/16967421232020-Production-and-Generation-Units) distinguishes a facility from the individual generating machines it contains. The stated scope includes existing and planned facilities or units at or above 100 MW. These extracts also contain smaller facilities. Use the records returned for each zone as the denominator. They cannot establish total operating capacity or an exhaustive asset inventory.

The [configuration schema, page 14](https://eepublicdownloads.entsoe.eu/clean-documents/EDI/Library/cim_based/schema/Configuration_document_UML_model_and_schema_v1.1.pdf#page=14) identifies the implementation date as the date the information takes effect. Each response can include several dated versions of one resource. The reader selects the latest version effective on or before the requested day. It retains the dated resource and unit EICs, technology, names, locations, capacities, facility voltage, control area and provider. It associates each zone with the separate [planning crosswalk](planning-bridge.md). That crosswalk cannot verify a plant's physical connection.

Three queries per bidding zone cover 1 January, 23 March and 30 March 2026. Projecting the January register to 23 March and the 23 March register to 30 March checks consistency across snapshots. The weekly subset excludes inconsistent projections and changes dated 23–30 March inclusive. This conservative rule avoids assigning a quarter-hour boundary to a date-only change. The raw captures and dated snapshots remain available for review. The date at which information became available for historical forecasting is unknown.

The source contract retains request, document creation and retrieval timestamps, checksum, query date, control codes, counts, units, terms and effective selection digest for each response. These records have date precision and no native trading interval. They are ineligible for forecasting. No market bids, generation schedules or physical flows are altered by this inventory.

## Norwegian site candidates

The comparison uses stable registered hydro facilities in categories B10, B11 and B12 against the [end-2024 Norwegian inventory and station evidence](norwegian-spatial.md). It requires unique plant names across each population after Unicode normalization, case folding and whitespace normalization. It checks bidding zone, EIC and planning area before carrying a candidate forward. Names are clues to identity. A shared spelling alone cannot establish that two registries describe the same plant.

Of 115 stable hydro facilities covering 23,481.6 MW and 296 machines, 73 facilities covering 14,619.2 MW had a unique same-zone name candidate. The register identifies Holen in NO2 at 415 MW. The single matching NVE name is in NO5 at 8.2 MW. That link is excluded. No abbreviations, translations or approximate spellings were substituted.

| Evidence within the stable hydro population | Facilities | Machines | Registered MW |
| --- | ---: | ---: | ---: |
| Geographic bus candidate | 36 | 91 | 9,483.0 |
| Station evidence with inferred model voltage | 1 | 2 | 256.0 |
| Unresolved model bus | 78 | 203 | 13,742.6 |
| Operator-confirmed model bus | 0 | 0 | 0 |

Among the 73 name candidates, 17 also have matching capacity. Ten of those have a bus proxy. Five facilities with 12 machines and 982 MW agree both on capacity and on the register and model voltages. These are overlapping checks. The NVE plant identifiers are distinct from the ENTSO-E EICs. The [Mauranger evidence](mauranger-limit.md) supports a station connection, while the registered 256 MW differs from 250 MW in NVE. The model's 300 kV injection remains inferred.

The [outage comparison](zone-outage-audit.md) checks reported available power against the reconciled subset and compares three ways of handling monthly notice revisions.

## Acquisition and reproduction

ENTSO-E's Web API returned HTTP 599 on 15 December 2026 for IT-South with implementation date 1 January 2026 and IT-Calabria with implementation date 23 March 2026. Both identical requests succeeded in a separate retry. No neighboring zone or date was substituted. The report retains the failures. The new source records point to the receipts for the successful requests. No dates are missing from the requested set.

Use the [preceding Swiss inventory](source-inventory.md#swiss-nuclear-unit-generation), [Norwegian spatial outputs](norwegian-spatial.md) and original receipts under `data/raw/entsoe/priority-configuration-2026`. The verified pair of builds used separate copies of the previous inventory and independently reproduced station files. All ten files agreed byte for byte. The example uses the existing local paths and fresh output directories.

```powershell
$lineage = 'outputs/data-foundation/input-lineage'
$norway = 'outputs/data-foundation/market-geography/no-march-2026'
$first = "$lineage/zone-register-first"
$second = "$lineage/zone-register-second"
python -m euroenergy.zone_configuration --original "$lineage/verified-swiss-units-01" `
    --sites "$norway/spatial/hydro_plants.csv" --output $first
if ($LASTEXITCODE -ne 0) { throw 'First register build failed' }
python -m euroenergy.zone_configuration --original "$lineage/verified-swiss-units-02" `
    --sites "$norway/spatial-recheck/hydro_plants.csv" --output $second
if ($LASTEXITCODE -ne 0) { throw 'Second register build failed' }
foreach ($file in Get-ChildItem -File -LiteralPath $first) {
    $other = Join-Path $second $file.Name
    if ((Get-FileHash $file.FullName).Hash -ne (Get-FileHash $other).Hash) { throw $file.Name }
}
python -m pytest -q tests/test_zone_configuration.py
```

The local `snapshots.json` contains selected dated records. The `stable.json` file retains unchanged identities, including any unresolved capacity discrepancies. Use `reconciled.json` for the positive capacity subset and `exclusions.json` for every rejection reason within the stable set. The file `norwegian-candidates.json` preserves candidate names, NVE identifiers and evidence classes. Checksums bind these outputs to the [inventory](benchmarks/source-inventory-zone-configuration-2026.json).

For a fresh acquisition set `ENTSOE_API_KEY` and use a new directory. Run the second command only if the first receipt has failures after all 54 requests. Keep new receipts separate for review because retrieval timestamps, identifiers and hashes will change. Review [ENTSO-E terms](https://www.entsoe.eu/data/transparency-platform/) and provider conditions before reuse. Raw source and derived unit files stay local.

```powershell
$raw = 'data/raw/entsoe/priority-configuration-2026'
python -m euroenergy.zone_configuration_sources --output "$raw/capture-02"
python -m euroenergy.zone_configuration_sources --retry-from "$raw/capture-02" --output "$raw/retry-02"
```
