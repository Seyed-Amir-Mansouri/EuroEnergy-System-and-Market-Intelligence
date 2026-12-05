# EuroEnergy Intelligence

**A European electricity market and grid modelling engine for investment, market analysis, and grid planning.**

EuroEnergy is designed to link **zonal day-ahead market clearing** with **nodal transmission modelling**. The market model estimates 15-minute wholesale prices and scheduled cross-border exchanges. The grid model uses substations and transmission lines to estimate physical flows, identify congestion, and assess redispatch where network data support that level of detail. Together, the two models can show how new generation, storage, and grid reinforcements affect prices and network constraints.

## Pilot status

**Technical preview for demos, research, and scenario analysis.** The offline example runs without downloaded data. Historical replays and full scenarios use the source archives described in the project guides.

- **European scenarios.** Two continuous 15-minute runs passed verification through Berlin year-end 2050, covering 844,224 intervals each.
- **Historical grid and price drivers.** The German–Dutch grid comparison covered 672 metered quarter-hours. All 14 controlled price-driver comparisons reproduced.
- **Germany–Luxembourg day-ahead forecast.** The 13 April–10 May 2026 holdout is sealed pending verified auction closure logs and original price publication records. The forecast must reach a mean absolute error of €25/MWh or lower and beat both 24-hour and 168-hour persistence on all 2,688 quarters. [Day-ahead forecast guide](docs/day-ahead-forecast.md)

See the [pilot validation log](docs/pilot-validation.md) and [historical replay guide](docs/replay.md) for run instructions and checks. A [site comparison prototype](docs/site-comparison.md) evaluates solar and solar-plus-storage dispatch with supplied generation profiles, connection limits, and tariffs.

## European coverage

The base **transmission network covers 36 countries and territories**, with 6,737 buses and 9,974 branches.

Albania, Austria, Belgium, Bosnia and Herzegovina, Bulgaria, Croatia, Czechia, Denmark, Estonia, Finland, France, Germany, Greece, Hungary, Ireland, Italy, Kosovo, Latvia, Lithuania, Luxembourg, Moldova, Montenegro, the Netherlands, North Macedonia, Norway, Poland, Portugal, Romania, Serbia, Slovakia, Slovenia, Spain, Sweden, Switzerland, Ukraine, and the United Kingdom.

The historical **day-ahead market replay covers 33 model areas and 69 cross-border corridors**. Albania and Ukraine are represented in the physical grid only. Germany and Luxembourg share a market area, and Denmark, Italy, Norway, and Sweden use national aggregates in the reference run. The UK market inputs cover Great Britain. See the [replay guide](docs/replay.md) for coverage and benchmark results.

## Data sources

| Source | Use in EuroEnergy |
| --- | --- |
| [PyPSA-Eur and OpenStreetMap transmission network, v0.6](https://zenodo.org/records/14144752) | Base network topology, buses, lines, transformers, DC links and converters, with electrical parameters and ratings where available. |
| [Fraunhofer ISE Energy-Charts](https://api.energy-charts.info/) | Historical load, generation by technology, commercial cross-border exchange, and observed bidding-zone prices for benchmarking. |
| [NESO Historic Demand Data](https://www.neso.energy/data-portal/historic-demand-data/historic_demand_data_2026) and [Elexon Insights FUELHH](https://bmrs.elexon.co.uk/api-documentation/endpoint/generation/outturn/current) | Half-hourly demand and generation by fuel for the Great Britain fallback. |
| [Swissgrid cross-border schedules](https://www.swissgrid.ch/en/home/operation/grid-data/cross-border-load-flows.html), [energy statistics](https://www.swissgrid.ch/en/home/customers/topics/energy-data-ch.html), and [international redispatch measures](https://www.swissgrid.ch/en/home/customers/topics/redispatch.html) | Commercial schedules, metered physical flows, production and demand by canton, and published redispatch dates used in the Swiss studies. |
| [Swiss Federal Statistical Office canton boundaries](https://github.com/samkhavandi/Swiss_Geography_Look_Ups/blob/13003f4d6a15079092cf9ba60d50a756f0031d3c/geometries/canton.geojson) | A derived 2025 boundary file assigns substations to cantons for the Swiss allocation experiment. |
| [Gösgen plant operator](https://www.kkg.ch/de/uns/medienmitteilungen/betriebsverlauf-maerz-756.html), [Swiss Federal Office of Energy](https://api3.geo.admin.ch/rest/services/api/MapServer/ch.bfe.kernkraftwerke/2/extendedHtmlPopup?lang=en), and [Swiss Federal Nuclear Safety Inspectorate](https://ensi.admin.ch/de/2026/03/23/ensi-erteilt-dem-kkw-goesgen-die-freigabe-zum-wiederanfahren/) | Restart timing, reported production and unit rating for the Swiss nuclear availability sensitivity. |
| [EPEX SPOT trading brochure](https://www.epexspot.com/sites/default/files/2024-02/Trading%20brochure%202024.pdf) and [Swiss auction product notice](https://www.epexspot.com/sites/default/files/download_center_files/2026-11-05_EPEXSPOT_Press%20Release_Swiss%2015MTU_final_1.pdf) | Auction cutoff and delivery-period conventions for the Swiss chronological benchmark. |
| [Greenlink Interconnector](https://greenlink.ie/greenlink-interconnector/), [EirGrid](https://cms.eirgrid.ie/sites/default/files/publications/SOEF-Advisory-Council-Meeting-9-Presentation-24-September-2024.pdf#page=94), and the [Irish Government](https://www.gov.ie/en/department-of-climate-energy-and-the-environment/press-releases/minister-obrien-welcomes-new-electricity-interconnector-as-it-begins-powering-irelands-and-the-uks-energy-grids/) | Rated capacity, terminal mapping, and commercial-operation confirmation for the optional Greenlink extension. |

The [data source register](docs/data-sources.md) records provenance, reuse terms, and the status of additional sources such as ENTSO-E, JAO, OMIE, Red Eléctrica eSIOS, PVGIS, and Copernicus.

## Investment and site selection

Projects in the same bidding zone can face the same wholesale prices and earn different returns. **Site-specific solar irradiance** helps estimate when and how much a solar project can generate. For a battery, price spreads, charging costs, and permitted import and export capacity shape the value of dispatch. Local congestion, connection terms, and applicable grid tariffs affect how much energy either asset can trade and at what cost.

The investment application is designed to compare solar, standalone batteries, and co-located solar-plus-storage under the same scenarios. It will estimate delivered energy, solar capture prices, and project cash flows. It will also test whether a delayed reinforcement, tighter export limit, or change in network charges could change the preferred site or design.

## Quick start

Install Python 3.11 or later, then run these commands from the repository root.

```bash
python -m pip install -e ".[test]"
python -m euroenergy example
python -m pytest -q
```

The example shows how an interconnector limit separates zonal prices and how redispatch resolves an internal line overload. To run the historical case, use `python -m euroenergy download` followed by `python -m euroenergy replay`.
