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

The March study window is `[2026-03-23T00:00Z, 2026-03-30T00:00Z)`. Save the original exports and check UTC timestamps for all 672 replay periods. Local delivery days 23–30 March cover that UTC window. The spring clock change occurs within the window, so use the timestamps in the exports when matching records. The Core Publication Tool offers CSV and XML exports. [JAO Core publication handbook](https://publicationtool.jao.eu/PublicationHandbook/Core_PublicationTool_Handbook_v2.2.pdf)

| Core publication | Use |
| --- | --- |
| Final Computation | Retrieve the final PTDFs and RAM after long-term nominations. Identify which constraints enter the coupling domain. Preserve each direction and distinct remedial-action row. |
| Net Position | Retrieve the post-coupling Core positions, in MW. Preserve the hub coordinates, including the ALEGrO virtual hubs. |
| Final Bilateral Exchange Restrictions, LTA, LTN and Allocation Constraints | Identify the other capacity inputs and their long-term nomination conventions. |
| Alpha Factor from MCP and Spanning/DFP | Identify periods that draw capacity from the LTA domain or use fallback parameters. |

Use the **Final Computation** domain and observed positions in the same hub and nomination convention. Start with periods where published alpha equals one and the publication indicates normal calculation. A point above a standalone flow-based margin can still be admissible in periods where the auction combines the flow-based and long-term allocation (LTA) domains. Examine those periods separately. MaxBex values are single-exchange limits with other positions held at zero. The full set of limits is a joint feasibility problem. [JAO Core publication handbook](https://publicationtool.jao.eu/PublicationHandbook/Core_PublicationTool_Handbook_v2.2.pdf) · [ENTSO-E Core day-ahead capacity methodology](https://eepublicdownloads.entsoe.eu/clean-documents/nc-tasks/Core%20DA%20CCM%203rd%20RfA%20-%20Clean%20version.pdf)

## Check net positions before replay

The audit accepts the normalized domain format above and a separate CSV with `utc_start,area,net_position_mw`. Use the same zone or hub labels in both files and positive MW for net export. Supply one observed position per period for every hub named by that period's domain. The audit can use the original hub labels before their representation in the market replay is decided.

```bash
python -m euroenergy flow-based-audit --domain data/raw/jao/march-domain.csv --positions data/raw/jao/march-positions.csv --start 2026-03-23T00:00Z --end 2026-03-30T00:00Z --output outputs/core-march-position-audit
```

The audit writes each weighted net position, margin and amount above the margin to `flow_based_position_audit.csv`. The JSON summarizes coverage, exceedances above the tolerance and both input checksums. The default comparison tolerance is 1 MW. Missing periods and named hub positions stop the audit. Review elevated excesses against the source's sign, nomination, hub and allocation conventions before comparing price accuracy.

The current replay combines supplied constraints with its bilateral proxy limits. Its `BE--DE-LU` commercial corridor aggregates cross-border capacity. A Core replay needs a separate representation of the ALEGrO transfer and its equal-and-opposite `ALBE` and `ALDE` positions, plus a matched definition of the physical bidding-zone positions. Historical validation is pending access to the March exports. [JAO Core publication handbook](https://publicationtool.jao.eu/PublicationHandbook/Core_PublicationTool_Handbook_v2.2.pdf)
