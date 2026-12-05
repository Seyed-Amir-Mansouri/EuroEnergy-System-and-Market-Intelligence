# EuroEnergy Intelligence

**European Electricity Market and Grid Modelling Engine**

EuroEnergy models how electricity prices form, how power flows across the transmission network, and where grid constraints affect generation and cross-border trade. Its development objective is to produce **15-minute electricity price series from the next delivery day through 2050**. For operational decisions, the engine will forecast day-ahead prices from information available before the auction. For longer-term decisions, it will simulate prices under different assumptions about demand, generation, storage, fuel costs, and the grid.

## Pilot status

**Research pilot for European electricity market and grid analysis.** The offline example runs without downloaded data. Historical replays and full scenarios use the source archives described in the project guides.

- **European scenarios.** Two continuous 15-minute runs passed verification through Berlin year-end 2050, covering 844,224 intervals each.
- **Historical grid and price drivers.** The German–Dutch grid comparison covered 672 metered quarter-hours. All 14 controlled price-driver comparisons reproduced.
- **Day-ahead forecasting.** The engine supports forecasts from timestamped pre-auction inputs. Germany–Luxembourg forecast accuracy validation is pending. [Forecast validation status](docs/pilot-validation.md#germany-luxembourg-acceptance-period)

See the [pilot validation log](docs/pilot-validation.md) and [historical replay guide](docs/replay.md) for run instructions and checks. A [site comparison prototype](docs/site-comparison.md) evaluates solar and solar-plus-storage dispatch with supplied generation profiles, connection limits, and tariffs.

## European coverage

The reference transmission network covers **36 countries and territories**, with **6,737 buses and 9,974 branches**.

Albania, Austria, Belgium, Bosnia and Herzegovina, Bulgaria, Croatia, Czechia, Denmark, Estonia, Finland, France, Germany, Greece, Hungary, Ireland, Italy, Kosovo, Latvia, Lithuania, Luxembourg, Moldova, Montenegro, the Netherlands, North Macedonia, Norway, Poland, Portugal, Romania, Serbia, Slovakia, Slovenia, Spain, Sweden, Switzerland, Ukraine, and the United Kingdom.

## What the engine produces

| Output | What it shows |
| --- | --- |
| **Electricity prices** | Wholesale prices by bidding zone and 15-minute interval. |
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
| **NESO and Elexon Insights** | Great Britain demand and generation by fuel. |
| **Swissgrid and the Swiss Federal Statistical Office** | Swiss grid validation using commercial schedules, metered flows, published redispatch dates, and canton boundaries. |
| **Gösgen plant operator, Swiss Federal Office of Energy, Swiss Federal Nuclear Safety Inspectorate, and EPEX SPOT** | Swiss nuclear availability and auction conventions used in benchmark studies. |
| **Greenlink Interconnector, EirGrid, and the Irish Government** | Interconnector capacity, grid connection points, and commissioning information. |

The source register documents provenance, reuse terms, and integration status for additional sources such as **ENTSO-E, JAO, OMIE, Red Eléctrica eSIOS, PVGIS, and Copernicus**. [Data source register](docs/data-sources.md)

## Quick start

From the repository root, use Python 3.11 or later.

```bash
python -m pip install -e ".[test]"
python -m euroenergy example
python -m pytest -q
```
