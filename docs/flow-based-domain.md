# Flow-based market constraints

The market replay can add time-varying flow-based constraints to its bilateral transfer bounds. Each row limits a weighted sum of zonal net exports to a remaining available margin (RAM). For each zone the replay calculates net exports as outgoing scheduled trades minus incoming scheduled trades. Positive net export is measured in MW. The power transfer distribution factors (PTDFs) are dimensionless.

## Input

Pass `--flow-based-domain` with a normalized CSV and an explicit `--output` directory. The CSV has one coefficient per delivery interval, constraint and market area.

| Column | Interpretation |
| --- | --- |
| `utc_start` | Explicit UTC start of the 15-minute delivery interval |
| `constraint` | Identifier for one inequality in the given direction |
| `area` | Exact market area ID used by the replay |
| `ptdf` | Coefficient applied to that area's net export |
| `ram_mw` | Right-hand-side limit in MW, identical across rows of the same constraint and interval |

Omitted area coefficients are zero. Include at least one constraint for each replay interval. To constrain both directions of an element, use two identifiers with the corresponding signed coefficients and margins. Missing periods, unknown areas, duplicate coefficients and conflicting margins stop the run.

## Illustrative check

Use the [historical archive](replay.md) and save this example as `outputs/illustrative-flow-based.csv`. The chosen coefficient and margin are illustrative.

```csv
utc_start,constraint,area,ptdf,ram_mw
2026-03-23T12:00Z,illustrative_net_export,FR,1,18000
```

```bash
python -m euroenergy replay --start 2026-03-23T12:00Z --end 2026-03-23T12:15Z --flow-based-domain outputs/illustrative-flow-based.csv --output outputs/flow-based-example
```

The replay writes weighted net export, margin, slack and marginal value per constraint and period to `flow_based_constraints.csv`. The run summary records the CSV checksum and maximum violation. The offline solver test applies a shared constraint to an exporting area with two neighbours. It verifies the redistribution of generation and the change in zonal prices when their combined imports reach the constraint.

## Published Core data

For a historical Core validation, obtain the final day-ahead capacity calculation data from the Core Publication Tool. The publication handbook describes CSV and XML exports. The Core methodology defines the PTDFs and remaining margins and treats long-term nominations explicitly. Normalization must match the publication's direction, market time unit, net-position definition, hubs and treatment of long-term nominations to the replay. The current replay applies its bilateral proxy limits alongside the supplied constraints. Historical validation with a published domain is pending. [JAO Core publication handbook](https://www.jao.eu/sites/default/files/2022-06/CORE%20-%20Publication%20Tool%20for%20DA%20CCM%20Publication%20Handbook%201.7_0.pdf) · [ENTSO-E Core day-ahead capacity methodology](https://eepublicdownloads.entsoe.eu/clean-documents/nc-tasks/Core%20DA%20CCM%203rd%20RfA%20-%20Clean%20version.pdf)
