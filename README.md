# EuroEnergy Intelligence

**European Electricity Market and Grid Modelling Engine**

EuroEnergy models how electricity prices form, how power flows across the transmission network, and where grid constraints affect generation and cross-border trade. It reconstructs historical markets, tests day-ahead forecasts using information available before the auction, and simulates **15-minute electricity market scenarios through 2050**.

## Pilot status

**Research pilot for European electricity market and grid analysis.** The [offline example](#quick-start) runs without downloaded data. Historical replays and long-term scenarios use the source archives described in the project guides.

- **Historical replay.** The [23–29 March 2026 replay](docs/replay.md#reference-run-results) simulated prices and dispatch in 33 market areas and exchanges on 69 corridors for 672 quarter-hours. The [14 price-driver cases](docs/pilot-validation.md#controlled-price-driver-results) show how demand, renewable output, fuel costs and generation availability affect prices.
- **Bidding zones.** A [47-area replay](docs/italian-replay.md) separates Norway, Sweden, Denmark and Italy into 18 bidding zones. Across the same 37 observed price zones, mean absolute price error fell from €49.10 to €44.16/MWh. Error on 17 domestic price spreads rose from €18.09 to €18.78/MWh. These are historical reconstruction results.
- **Grid validation.** The German–Dutch comparison covers 672 metered quarter-hours. The [Belgian border study](docs/pilot-validation.md#belgian-border-meter-validation) compares modelled flows and commercial schedules with 3,360 physical observations. The [Norwegian study](docs/pilot-validation.md#maurangerblåfalli-metered-flow-check) tests how assigning substations to bidding zones changes modelled flows.
- **European scenarios.** The [continuous run through 2050](docs/pilot-validation.md#revised-continuous-scenario-through-2050) passed balance and storage checks across 844,224 quarter-hours. Price and supply adequacy calibration continues. Separate [2050 experiments](docs/pilot-validation.md#coupled-electricity-and-hydrogen-dispatch) link electricity dispatch to hydrogen, synthetic fuels, hybrid heating and household demand.
- **Day-ahead forecasting.** The engine compares statistical, market-clearing and hybrid forecasts against daily and weekly persistence. [Independent Germany–Luxembourg validation](docs/pilot-validation.md#germany-luxembourg-acceptance-period) awaits verified auction and price publication records.

See the [pilot validation log](docs/pilot-validation.md) and [historical replay guide](docs/replay.md) for run instructions and checks. A [site comparison prototype](docs/site-comparison.md) evaluates solar and solar-plus-storage dispatch with supplied generation profiles, connection limits, and tariffs.

## European coverage

The reference transmission network covers **36 countries and territories**, with **6,737 buses and 9,974 branches**.

Albania, Austria, Belgium, Bosnia and Herzegovina, Bulgaria, Croatia, Czechia, Denmark, Estonia, Finland, France, Germany, Greece, Hungary, Ireland, Italy, Kosovo, Latvia, Lithuania, Luxembourg, Moldova, Montenegro, the Netherlands, North Macedonia, Norway, Poland, Portugal, Romania, Serbia, Slovakia, Slovenia, Spain, Sweden, Switzerland, Ukraine, and the United Kingdom.

Market coverage varies by study. The [reference replay](docs/replay.md#bidding-zone-benchmark) uses one price per country for Denmark, Italy, Norway and Sweden. The [expanded replay](docs/italian-replay.md) clears 47 areas on 92 corridors. Of 50 area codes in the March 2026 ENTSO-E archive, the [coverage report](docs/benchmarks/march-2026-coverage.json) identifies 37 with direct quarter-hour price comparisons, four with approximations and nine without comparable prices. Albania and Ukraine appear only in the grid model.

## What the engine produces

| Output | What it shows |
| --- | --- |
| **Electricity prices** | Wholesale prices by modelled market area and 15-minute interval. The historical replay flags coarser observations repeated across quarters. |
| **Generation and demand** | How different technologies meet demand, which plants run where unit-level data support it, and how storage charges or discharges. |
| **Power flows and grid constraints** | Scheduled cross-border exchanges, physical flows on lines and interconnectors, and where those flows reach network limits. |
| **Congestion and redispatch** | Where generation may need to increase or decrease to respect grid limits, and how much renewable output may be curtailed. |

The market model calculates zonal prices and scheduled exchanges. The nodal grid model uses substations, lines, transformers, and interconnectors to calculate the resulting physical flows and test the effect of transmission limits.

## Applications

| Application | What it helps answer |
| --- | --- |
| **Power origination and contract structuring** | How do power purchase agreements (PPAs), route-to-market arrangements, and flexibility purchase agreements (FPAs), including battery tolling, compare on revenue and risk across market scenarios? |
| **Investment planning and business cases** | Where should a developer build solar, wind, or battery storage? How do local generation profiles, grid connection limits, and tariffs affect project revenues? |
| **Trading and asset operation** | Which intervals offer the best opportunities to generate, charge, discharge, or trade? |
| **Grid and market planning** | How would a new interconnector, grid reinforcement, or change in the generation mix affect prices, power flows, and congestion? |

## Data sources

| Source | Use in EuroEnergy |
| --- | --- |
| **PyPSA-Eur and OpenStreetMap** | European transmission topology and electrical parameters. |
| **Fraunhofer ISE Energy-Charts** | Historical demand, generation, commercial exchanges, and observed day-ahead prices. |
| **ENTSO-E and JAO** | Market area identifiers, demand, generation, cross-border flows and flow-based capacity constraints. |
| **ENTSO-E and ENTSOG TYNDP** | Long-term demand, supply, storage, weather scenarios and reference results for 2030, 2035, 2040 and 2050. |
| **Bundesnetzagentur, RTE and NVE** | [German generation connections](docs/data-sources.md#german-generation-units-and-candidate-transmission-sites), French asset identifiers and Norwegian hydropower locations. |
| **Elia and Energinet** | Belgian border measurements, commercial schedules and Danish settlement exchanges. |
| **eSett, Svenska kraftnät and Terna** | [Nordic settlement and metered flows](docs/nordic-replay.md), [Italian zonal demand, generation statistics and internal exchanges](docs/italian-replay.md). |
| **NESO and Elexon Insights** | Great Britain demand and generation by fuel. |
| **Swissgrid and the Swiss Federal Statistical Office** | Swiss grid validation using commercial schedules, metered flows, published redispatch dates, and canton boundaries. |
| **Gösgen plant operator, Swiss Federal Office of Energy, Swiss Federal Nuclear Safety Inspectorate, and EPEX SPOT** | Swiss nuclear availability and auction conventions used in benchmark studies. |
| **Greenlink Interconnector, EirGrid, and the Irish Government** | Interconnector capacity, grid connection points, and commissioning information. |

The [source register](docs/data-sources.md) documents provenance, reuse terms and integration status, including OMIE, Red Eléctrica eSIOS, PVGIS and Copernicus.

## Quick start

From the repository root, use Python 3.11 or later.

```bash
python -m pip install -e ".[test,benchmark,metered,spatial]"
python -m euroenergy example
python -m pytest -q
```
