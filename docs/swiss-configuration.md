# Swiss generation assets and grid connections

The [dated register audit](benchmarks/march-2026-swiss-configuration.json) covers all 32 Swiss production resources in the ENTSO-E A95/B11 responses for 1 January, 23 March and 30 March 2026. All three returned the same resource and unit records. Historical implementation dates are distinct from the December retrieval dates. These responses cannot certify the information available to a forecaster in March.

[ENTSO-E's register description](https://transparencyplatform.zendesk.com/hc/en-us/articles/16967421232020-Production-and-Generation-Units) distinguishes a production facility from its individual generating units. The [configuration schema](https://eepublicdownloads.entsoe.eu/clean-documents/EDI/Library/cim_based/schema/Configuration_document_UML_model_and_schema_v1.1.pdf#page=14) defines the effective date. The reader preserves the resource, unit, provider, bidding zone and control area codes separately. The [planning correspondence](planning-bridge.md) treats CH00 as an external planning assumption.

## Coverage by evidence level

| Scope | Count | MW | Interpretation |
| --- | ---: | ---: | --- |
| Registered production resources | 32 | 15,527.7 | Facility-level total in this register |
| Listed generating units | 42 | 12,923.7 | Nested in 25 resources |
| Resources without listed units | 7 | 2,434 | Keep the missing unit relationships unresolved |
| Nuclear units linked by both EICs | 4 | 2,983 | Matched to the [A73 archive](source-inventory.md#swiss-nuclear-unit-generation) and three federal sites |
| Units with documented export voltage | 3 | 1,750 | Beznau 1 and 2, Gösgen |
| Unit-level geographic bus candidates | 4 | 2,983 | 9.5% of listed unit count and 23.1% of listed MW |
| Confirmed model injection buses | 0 | 0 | No source establishes the model bus identifier |

Of the 25 resources with listed units, three have unequal resource and unit totals. Resource capacity minus listed unit capacity is +80, −10 and +100 MW. These differences and the seven missing breakdowns explain the 2,604 MW gap. All MW denominators above come from A95. Parent and child inventories overlap and must never be added.

## Why voltage matters

The [Swiss Federal Office of Energy location layer](https://data.geo.admin.ch/api/stac/v0.9/collections/ch.bfe.kernkraftwerke) is dated 20 December 2019. It lists 365 MW net for each Beznau unit, 1,190 MW for Leibstadt and 1,010 MW for Gösgen. A95 gives 1,233 MW and 1,020 MW for the latter two. Preserve the differences between vintages. The four units carry different EICs, with both Beznau units sharing one production resource. Mühleberg has no operating unit in this population.

| Plant | A95 high voltage | Export voltage used in the candidate | Distance to model bus | Evidence |
| --- | ---: | ---: | ---: | --- |
| Beznau 1 and 2 | 380 kV | 220 kV | 518 m | [Plant report, page 16](https://ensi.admin.ch/de/wp-content/uploads/sites/2/2012/01/stresstest-kkb_geschw.pdf#page=16) and [ENSI review, page 200](https://ensi.admin.ch/de/wp-content/uploads/sites/2/2021/11/Sicherheitstechnische_Stellungnahme_web.pdf#page=200) describe the generator export connection. |
| Leibstadt | 380 kV | 380 kV | 281 m | Register voltage only. The operator publication could not be archived. |
| Gösgen | 380 kV | 380 kV | 504 m | The [operator description](https://www.kkg.ch/de/technik/unsere-anlage/dampfkraftanlage/turbosatz.html) confirms the export voltage. |

For the 23–29 March 2026 UTC study the rule requires exactly one connected Swiss AC bus at the selected voltage within 1 km. The distance is from the federal plant point. Voltage evidence cannot verify an individual connection point, the status of switching equipment in March, or the bus in the reduced network. No historical operating status is inferred from proximity.

Two attempts to archive the [Leibstadt technical description](https://www.kkl.ch/fileadmin/seiteninhalt/Dateien/01_Unternehmen/E_Publikationen/technische_beschreibung_kkl.pdf) failed TLS verification on 15 December 2026. The alternate [ENSI network review](https://ensi.admin.ch/de/wp-content/uploads/sites/2/2011/08/ensi_gutachten_ekkbpdf.pdf#page=89) returned HTTP 403 to the local download. The study keeps the registry-based candidate and does not count the 1,233 MW as operator confirmed.

The [quarter-hour grid comparison](swiss-grid-sequence.md) tests both voltage choices on the same commercial schedules. Both increased Swiss border flow errors. The evidence supports retaining these links as geographic candidates.

## Reproduction

Use the original grid, planning registry and four pinned directories under `data/raw/entsoe/swiss-configuration-2026`. The [capture script](../euroenergy/swiss_configuration_sources.py) uses `ENTSOE_API_KEY` for the register. To capture new evidence separately, run it with `--output` and an unused folder. Omit additional flags for the register and federal layer. Use `--connections`, `--retry-leibstadt` and `--review` with distinct folders for the other three receipts. New captures require independent review. The [ENTSO-E terms](https://www.entsoe.eu/data/transparency-platform/), [federal attribution terms](https://opendata.swiss/en/terms-of-use/#terms_by) and individual provider conditions apply. The original source documents stay local.

```powershell
python -m pip install -e '.[sequence]'
$work = 'outputs/data-foundation/swiss-units-2026'
python -m euroenergy.swiss_configuration --output "$work/configuration-01"
python -m euroenergy.swiss_configuration --output "$work/configuration-02"
Get-FileHash -LiteralPath "$work/configuration-01/verified.json", "$work/configuration-02/verified.json"
python -m pytest -q tests/test_swiss_configuration.py
```

The two builds reproduced all four files byte for byte. `resources.csv` lists production resources. `units.csv` lists their reported generating units and `assignments.csv` preserves both bus choices for the four nuclear assets. The compact report contains their digests, the underlying evidence and unmatched capacities.
