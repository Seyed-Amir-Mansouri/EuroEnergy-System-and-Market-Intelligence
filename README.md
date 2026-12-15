# EuroEnergy Intelligence

**European Electricity Market and Grid Modelling Engine**

EuroEnergy models how electricity prices form, how power flows across the transmission network, and where grid constraints affect generation and cross-border trade. It reconstructs historical markets, tests day-ahead forecasts using information available before the auction, and simulates **15-minute electricity market scenarios through 2050**.

## European coverage

The reference transmission network covers **36 countries and territories**, with **6,737 buses and 9,974 branches**.

Albania, Austria, Belgium, Bosnia and Herzegovina, Bulgaria, Croatia, Czechia, Denmark, Estonia, Finland, France, Germany, Greece, Hungary, Ireland, Italy, Kosovo, Latvia, Lithuania, Luxembourg, Moldova, Montenegro, the Netherlands, North Macedonia, Norway, Poland, Portugal, Romania, Serbia, Slovakia, Slovenia, Spain, Sweden, Switzerland, Ukraine, and the United Kingdom.

The [expanded market replay](docs/european-price-evidence.md) clears **47 market areas on 92 corridors**. It models Norway’s five bidding zones, Sweden’s four, Denmark’s two and Italy’s seven separately. Of the 50 area codes in the March 2026 ENTSO-E price catalogue, the [coverage report](docs/benchmarks/march-2026-verified-coverage.json) identifies 38 with direct quarter-hour comparisons, six with approximations and six without comparable prices.

Albania and Ukraine are part of the transmission network. An optional [historical replay](docs/external-trade.md) includes reported exchanges with Albania, Ukraine, Malta and Türkiye. The engine treats those exchanges as fixed inputs and does not calculate domestic prices for those four markets in this replay.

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
| **Power origination and contract structuring** | How do power purchase agreements (PPAs), route-to-market arrangements, flexibility purchase agreements (FPAs), and battery tolling agreements compare in terms of economic value, revenue potential, and contractual risk across market scenarios? |
| **Power derivatives and risk management** | How can fundamental electricity price scenarios support the valuation of forwards, futures, swaps, and options, the assessment of option premiums, and the evaluation of hedging strategies against price, volume, shape, and basis risk? |
| **Investment planning and business cases** | Where should a developer build solar, wind, or battery storage? How do local generation profiles, grid connection limits, and tariffs affect project revenues? |
| **Trading and asset operation** | Which intervals offer the best opportunities to generate, charge, discharge, or trade? |
| **Grid and market planning** | How would a new interconnector, grid reinforcement, or change in the generation mix affect prices, power flows, and congestion? |

The [site comparison tool](docs/site-comparison.md) evaluates solar and solar-plus-storage projects using generation profiles, grid connection limits and tariffs.

## Validation and benchmarks

*(EuroEnergy is under active development.)*

The [original 23–29 March 2026 replay](docs/italian-replay.md#matched-european-results) compared nine configurations over the same 672 quarter-hours. The table shows mean absolute error (MAE) across the original 37 price zones and 17 domestic price spreads. The [archive audit](docs/european-price-evidence.md) later expanded the comparison to 38 zones.

| Market configuration | Market areas | Price MAE (€/MWh) | Spread MAE (€/MWh) |
| --- | ---: | ---: | ---: |
| National reference | 33 | 49.10 | 18.09 |
| Separate bidding zones in Sweden and Italy | 42 | 43.17 | 17.71 |
| Separate bidding zones in Norway, Sweden, Denmark and Italy | 47 | 44.16 | 18.78 |

Across [five independent weeks](docs/european-evidence.md#independent-comparison), the 47-area model reduced price MAE from €73.29 to €71.56/MWh across 38 zones. Domestic spread MAE rose from €19.07 to €19.52/MWh. The [July and November comparisons](docs/independent-replay.md#metered-flows) and [August Nordic study](docs/nordic-independent.md) report performance against physical grid measurements.

These figures measure historical reconstruction. [Independent day-ahead forecast validation](docs/pilot-validation.md#germany-luxembourg-acceptance-period) for Germany–Luxembourg awaits verified auction and price publication records.

- **Grid flows.** In the [Norwegian replay](docs/norwegian-routes.md), Nordic flow-based market clearing reduced flow MAE from 610 to 309 MW across eight cross-border connections. The [Italian comparison](docs/italian-replay.md#meter-and-exchange-results) tested seven boundaries against 4,704 metered observations. The [Belgian study](docs/pilot-validation.md#belgian-border-meter-validation) compares modelled flows with commercial schedules and physical measurements.
- **Regional demand and generation.** The [French comparison](docs/france-independent.md) reduced regional demand error by 79% in February and 83% in June using national observations. The same allocation increased July cross-border flow error in seven grid snapshots, so the grid model retains its original weights.
- **Generator connections.** The [five-country registry](docs/physical-assignments.md#five-country-registry-and-transformer-groups) covers 2,825 generating units and plants across France, Germany, Italy, Norway and Switzerland. It distinguishes documented connections from 593 candidate assignments across 304 modelled grid buses. The [French unit comparison](docs/french-unit-check.md) checks output from 57 nuclear units against reported outages across 38,304 quarter-hour observations.
- **Price drivers.** [Fourteen controlled cases across 47 market areas](docs/joint-price-drivers.md) show how demand, renewable output, generation availability, fuel costs and cross-border transfer limits affect modeled prices.
- **Long-term scenarios.** [Two continuous simulations through 2050](docs/closed-loop-trajectory.md#full-comparison-through-2050) each passed balance and storage checks across 844,224 quarter-hours. Price and supply adequacy calibration continues. [Additional scenarios](docs/pilot-validation.md#coupled-electricity-and-hydrogen-dispatch) link electricity dispatch to hydrogen, synthetic fuels, hybrid heating and household demand.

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

The [source register](docs/data-sources.md) documents provenance, reuse terms and integration status. The [data coverage and validation guide](docs/data-foundation-readiness.md) summarises which studies each dataset supports and where assumptions remain. Run `python -m scripts.verify_foundation` from the repository root to [check the published results](docs/data-foundation-readiness.md#check-the-published-evidence) offline.

## Quick start

Use Python 3.11 or later and run these commands from the repository root. The example runs offline. [Historical replays](docs/replay.md) and long-term scenarios use the archives listed in the [source register](docs/data-sources.md).

```bash
python -m pip install -e ".[test,benchmark,metered,spatial]"
python -m euroenergy example
python -m pytest -q
```
