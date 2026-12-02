# Replay data sources

## Sources used in the reference replay

| Source | Inputs and geography | Resolution, delivery time and revisions | Attribution and reuse |
| --- | --- | --- | --- |
| [Fraunhofer ISE Energy-Charts API](https://api.energy-charts.info/) | Observed load and generation by technology in MW, commercial cross-border exchange in GW and day-ahead prices in €/MWh. Load and generation are country-level where available. Prices are published by bidding zone. | Source timestamps are Unix seconds in UTC. The importer infers cadence from timestamps and records native load and price resolution. It does not reconstruct the provider's original issue times or revision history. | Energy-Charts.info specifies CC BY 4.0 unless an endpoint or response indicates otherwise. Preserve source-specific attribution and check the response's terms before reuse. |
| [PyPSA-Eur OpenStreetMap transmission network, v0.6](https://doi.org/10.5281/zenodo.14144752) | Buses, lines, transformers, converters and controllable links in 36 countries. Bus location and nominal voltage accompany the branch topology. The model uses nameplate limits as rating proxies. | Versioned network snapshot published 13 November 2024. The downloader checks the five publisher-supplied MD5 values and records SHA-256 digests. The replay uses the same topology across all intervals. | ODbL 1.0. Attribute the authors and OpenStreetMap contributors. Check the licence terms before distributing the database or modifications. |
| [NESO Historic Demand Data 2026](https://www.neso.energy/data-portal/historic-demand-data/historic_demand_data_2026) and [Elexon Insights FUELHH](https://bmrs.elexon.co.uk/api-documentation/endpoint/generation/outturn/current) | Great Britain fallback from national demand and generation by fuel in MW. | Half-hourly. Demand uses local settlement date and period in Europe/London. For generation, the importer selects the latest issue per delivery time and fuel. | Review each provider's terms before redistribution. |

The downloader keeps source files under `data/grid/` and `data/market/`. Each archive's `sources.json` records request URLs, parameters, availability, and SHA-256 digests where available. The analysis exports stay local with the source files. A manifest checksum in `summary.json` identifies the archived inputs used for a run.

## Sources used in validation and sensitivity studies

The [README source index](../README.md#data-sources) lists the providers. The [Swiss grid validation](swiss-grid-validation.md) documents the Swissgrid commercial and metered inputs, the canton boundaries, and the Greenlink extension. The [Swiss scarcity audit](scarcity-audit.md) documents the Gösgen operating records, unit rating, and EPEX SPOT auction conventions. The Swiss price benchmark uses the Energy-Charts archive.

## Additional sources and integration status

| Input | Candidate source | Use and current status |
| --- | --- | --- |
| Published capacity, auction prices and scheduled exchange | [ENTSO-E Transparency Platform](https://transparency.entsoe.eu/) and [OMIE](https://www.omie.es/en/file-access-list) | The Swiss schedule audit supports ENTSO-E XML. Its historical comparison awaits official API responses. OMIE supply and demand curves are candidates for the Iberian offer calibration. Check reuse terms and publication times before integration. |
| Core day-ahead flow-based domain | [JAO Core Publication Tool](https://publicationtool.jao.eu/core/) | The [flow-based replay input](flow-based-domain.md) accepts normalized PTDF and margin CSVs and has been tested with illustrative inputs. Historical validation with the final computation data is pending. |
| Congestion and redispatch observations | [Red Eléctrica eSIOS](https://www.esios.ree.es/en/market-and-prices) and other system operators | Required to validate whether estimated redispatch aligns with operator observations. Compare at the published time and location resolution. |
| Site-specific weather and solar irradiance | [European Commission PVGIS](https://joint-research-centre.ec.europa.eu/photovoltaic-geographical-information-system-pvgis_en) and [Copernicus Climate Data Store](https://cds.climate.copernicus.eu/) | Needed for site-specific yield. Record product, spatial grid, temporal cadence, version, units and licence before use. |
| Plant attributes and future build-out | [ENTSO-E Ten-Year Network Development Plan](https://www.entsoe.eu/outlooks/tyndp/) and operator or project records | The baseline uses technology-level capacity proxies. Plant-level availability, network changes and future system scenarios require separate inputs. |
