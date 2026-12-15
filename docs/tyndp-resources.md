# Renewable and hydro input gaps in the planning case

The [source inventory](source-inventory.md) records 32,246.23 MW across unmatched 2050 rows. **That sum overstates what can be identified as distinct missing capacity.** It includes two solar thermal rows totaling 4,074 MW where the source also lists thermal capacity for the same node. The [dashboard comparison](benchmarks/tyndp-resource-coverage.json) groups them separately. The remaining 28,172.23 MW also requires interpretation because some nodes and technologies have no matching published output.

## What the dashboards show

The check covers 74 node and technology entries across the four published NT+ weather cases WS003 for 2030, WS032 for 2035, WS065 for 2040 and WS091 for 2050. It uses 37 country workbooks from `NT+_TimeSeriesDashboard.zip`. Each entry is compared against both the E-Market columns in Installed Capacity and the zone and category headers of hourly generation. A blank is distinct from a numerical zero. Rooftop, shared renewables and offshore nodes remain separate from electricity market generation.

| Dashboard evidence | Entries | Interpretation |
| --- | ---: | --- |
| The node is present and the product is absent | 54 | Neither a matching capacity value nor an hourly generation column can support a replacement profile. |
| The node is absent | 16 | FR15 lacks the exact market node in all four cases. FR00 data cannot establish its reservoir, run-of-river, solar or wind output. |
| The broader solar thermal category is present | 4 | Spain has a thermal series. No separate storage-equipped generation column establishes extra capacity. |

The five 2050 Norwegian utility solar inputs amount to 16,017 MW. All five zones have wind entries and no matching utility solar entry. Estonia's 4,000 MW of solar and Türkiye's 5,000 MW of radial offshore wind also lack matched profiles and dispatch columns. The published results are model outputs. A missing column cannot establish an actual zero or justify substitution of another zone's profile. The comparison leaves these gaps visible.

## Two interpretations of Spanish solar thermal power

The Spanish PEMMDB Solar sheet reports 4,805 MW of solar thermal generation, 3,534 MW under the storage-equipped heading and 29,838 MWh of storage. The country capacity sheet and the national KPI workbook both give 4,805 MW in all four planning years. Treating the storage-equipped figure as additional would produce 8,339 MW. That exceeds each reported rating by 3,534 MW.

We compared the two candidate ratings against the original ES00 hourly PECD series and all 35,040 hourly dispatch values. The reported generation totals reconcile with the national KPIs within 0.001 MWh per year. Curtailment can reduce production below availability, so a larger availability estimate alone cannot validate a larger plant rating.

| Year | Published output (GWh) | 4,805 MW times the original factors (GWh) | Hours above that profile | Maximum excess (MW) |
| --- | ---: | ---: | ---: | ---: |
| 2030 | 7,161.57 | 7,689.42 | 1,979 | 2.4005 |
| 2035 | 6,670.68 | 7,789.96 | 1,938 | 2.4017 |
| 2040 | 6,432.82 | 7,686.22 | 1,817 | 2.4022 |
| 2050 | 7,065.71 | 7,901.63 | 1,923 | 2.3999 |

A diagnostic rounded the factors to three decimals before multiplication. All 7,657 apparent exceedances disappeared within 0.0001 MW. Dispatch equaled the rounded profile within that tolerance for 32,382 hours. This is consistent with differences in precision. It does not establish the publisher's internal rounding or storage schedule. The dispatch case retains the original factors and the 4,805 MW rating.

Portugal's 2040 and 2050 input workbooks each list 540 MW under both headings and 3.78 MWh of storage after converting the reported GWh. The corresponding hourly market and national KPI tables have no solar thermal entry. The 540 MW thermal row stays unmatched. The second 540 MW stays separate as potentially overlapping. No value has been rescaled or transferred from Spain.

## Reproduction and limits

The workflow checks the archived scenario and its coverage file, the five raw sources and the selected normalized renewable profiles by SHA-256. It reconciles PECD member keys and checks exact inflow files for the reported missing stores. The report lists year, weather, node, technology, source gap, dashboard category, capacity and presence of an hourly column. The original source tables and individual profiles remain local. The inputs are from TYNDP 2026 Scenarios. See the [source register](data-sources.md) for attribution and reuse terms.

```powershell
$case = 'outputs/data-foundation/commodities/other-non-res'
python -m euroenergy.tyndp_resources --case $case `
    --output outputs/data-foundation/input-lineage/tyndp-resource-check.json
python -m pytest -q tests/test_tyndp_resources.py
```

New TYNDP scenario coverage files preserve all native entries in `unmatched_weather_capacity_mw`. The `weather_coverage` object gives the sum excluding storage-equipped solar thermal entries and lists those entries separately. The original dispatch profiles, offer costs, solver settings and forecast gates remain unchanged.
