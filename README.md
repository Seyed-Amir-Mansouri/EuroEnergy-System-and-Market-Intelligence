# EuroEnergy Intelligence

**A European electricity market and grid modelling engine for investment, market analysis, and grid planning.**

EuroEnergy is designed to link **zonal day-ahead market clearing** with **nodal transmission modelling**. The market model estimates 15-minute wholesale prices and scheduled cross-border exchanges. The grid model uses substations and transmission lines to estimate physical flows, identify congestion, and assess redispatch where network data support that level of detail. Together, the two models can show how new generation, storage, and grid reinforcements affect prices and network constraints.

## Investment and site selection

Projects in the same bidding zone can face the same wholesale prices and earn different returns. **Site-specific solar irradiance** helps estimate when and how much a solar project can generate. For a battery, price spreads, charging costs, and permitted import and export capacity shape the value of dispatch. Local congestion, connection terms, and applicable grid tariffs affect how much energy either asset can trade and at what cost.

The investment application is designed to compare solar, standalone batteries, and co-located solar-plus-storage under the same scenarios. It will estimate delivered energy, solar capture prices, and project cash flows. It will also test whether a delayed reinforcement, tighter export limit, or change in network charges could change the preferred site or design.

## Development status

The reference implementation includes an offline example and a historical market replay with a nodal grid snapshot. A [site comparison prototype](docs/site-comparison.md) evaluates solar and solar-plus-storage dispatch with site-specific generation profiles, connection limits, and tariffs. See the [replay guide](docs/replay.md) for what the model covers and the [data source register](docs/data-sources.md) for provenance and terms of use.

## Quick start

Install Python 3.11 or later, then run these commands from the repository root.

```bash
python -m pip install -e ".[test]"
python -m euroenergy example
python -m pytest -q
```

The example shows how an interconnector limit separates zonal prices and how redispatch resolves an internal line overload. To run the historical case, use `python -m euroenergy download` followed by `python -m euroenergy replay`.
