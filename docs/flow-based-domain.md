# Flow-based market constraints

The market replay can add time-varying flow-based constraints to its bilateral transfer bounds. Each row limits a weighted sum of net positions to a remaining available margin (RAM). The default position is a zone's outgoing scheduled trades minus incoming scheduled trades. Positive net export is measured in MW. The power transfer distribution factors (PTDFs) are dimensionless.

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

Normalize a Core Final Computation CSV or its single-file ZIP with:

```powershell
python -m euroenergy jao-import --input 'data/raw/jao/finalComputation 2026-03-19 0000 - 2026-03-19 0100.zip' --output outputs/pilot/jao-core-sample
```

The command keeps the constraints marked `Presolved`, preserves Core clearing hub IDs and PTDF signs, and records the empty and transparency-only columns by period. It rejects a clearing hub with missing coefficients on only some active constraints. Each distinct `DateTimeUtc` becomes one exported delivery interval. The local sample contains one timestamp, 104 retained constraints and 14 clearing hubs. The published Swiss PTDF is an informational column since 11 March 2026. Nine other hub columns are empty in that sample. [JAO Core publication handbook](https://publicationtool.jao.eu/PublicationHandbook/Core_PublicationTool_Handbook_v2.2.pdf) · [Core and CE Consultative Group, 17 March 2026](https://eepublicdownloads.blob.core.windows.net/public-cdn-container/clean-documents/Network%20codes%20documents/Implementation/ccr/2026/20260317_Core_CE_CG_IN_STK_Forum_Final_Minutes_of_Meeting.pdf#page=5)

Use `--captured-at-utc` only when the exact snapshot time can be documented. This adds `available_at_utc` to the normalized CSV for selection by the forecast cutoff. Without a documented snapshot, `flow_based.csv` is available for historical analysis and `jao_import.json` records the source coverage and both checksums. Compare against Core net positions with the original hub convention before mapping the coefficients to the market model.

For a complete JAO Core Final Computation API export for one Berlin delivery day, `--publication-monitoring monitoring.json` also supplies an availability timestamp. Use the original Core monitoring response for that day. The import requires exactly one `Received` status for Final Computation and uses the later of its modification time and the domain response modification time. The import receipt records both timestamps and the monitoring checksum. Keep the actual auction cutoff check in preflight. [JAO API guide](https://publicationtool.jao.eu/ApiDocument/JAO_API_Documentation_PublicationTool_1.0.pdf#page=8)

For a documented 60-minute Core Final Computation export, add `--hourly-capacity` to use each native hour in its four quarter-hour replay periods. Each quarter keeps the same coefficients, MW margins and capture timestamp. The import verifies the native timestamps and preserves gaps between source hours. The replay applies the published flow-based matrix to each quarter. Historical SDAC clearing also used the extended long-term allocation domain, which this option leaves for a separate model. [Core Consultative Group on capacity resolution](https://www.entsoe.eu/documents/nc/Implementation/ccr/2025/20250311_Core_and_CE_CG_Minutes_of_Meeting_Fv.pdf#page=4) · [EUPHEMIA public description](https://www.epexspot.com/sites/default/files/2026-03/euphemia-public-description%20%281%29.pdf#page=85)

## Check net positions before replay

The audit accepts the normalized domain format above and a separate CSV with `utc_start,area,net_position_mw`. Use the same zone or hub labels in both files and positive MW for net export. Supply one observed position per period for every hub named by that period's domain. The audit can use the original hub labels before their representation in the market replay is decided.

```bash
python -m euroenergy flow-based-audit --domain data/raw/jao/march-domain.csv --positions data/raw/jao/march-positions.csv --start 2026-03-23T00:00Z --end 2026-03-30T00:00Z --output outputs/core-march-position-audit
```

The audit writes each weighted net position, margin and amount above the margin to `flow_based_position_audit.csv`. The JSON summarizes coverage, exceedances above the tolerance and both input checksums. The default comparison tolerance is 1 MW. Missing periods and named hub positions stop the audit. Review elevated excesses against the source's sign, nomination, hub and allocation conventions before comparing price accuracy.

## Replay with separate ALEGrO positions

The reference replay represents Belgium–Germany/Luxembourg as one commercial border. For a Core experiment, pass `--alegro-limits` with a CSV that sets independent hourly or subhourly source limits on the replay's quarter-hour clock. Supply one row per replay quarter-hour, in UTC, with all four limits in nonnegative MW. Forward means Belgium to Germany/Luxembourg. `other` covers the represented commercial transfer between these zones apart from ALEGrO.

```csv
utc_start,other_forward_mw,other_reverse_mw,alegro_forward_mw,alegro_reverse_mw
2026-03-23T12:00Z,200,200,1000,1000
```

In this mode, the position basis includes only commercial exchanges between Core zones. The optimizer assigns the ALEGrO route to virtual hubs `ALBE` and `ALDE` with equal and opposite signs. The physical bidding-zone positions exclude that route. Use `DE-LU` for the normalized Germany/Luxembourg model coordinate. `core_net_positions.csv` can be passed directly to the net-position audit. The border export retains a single combined `BE--DE-LU` row, and `alegro_transfers.csv` reports both routes. [JAO Core publication handbook](https://publicationtool.jao.eu/PublicationHandbook/Core_PublicationTool_Handbook_v2.2.pdf)

For an illustrative one-period check, save the route limits above as `outputs/illustrative-alegro-limits.csv` and the following normalized domain as `outputs/illustrative-alegro-domain.csv`. The numbers are illustrative assumptions.

```csv
utc_start,constraint,area,ptdf,ram_mw
2026-03-23T12:00Z,illustrative_dc_export,ALDE,1,150
```

```bash
python -m euroenergy replay --start 2026-03-23T12:00Z --end 2026-03-23T12:15Z --alegro-limits outputs/illustrative-alegro-limits.csv --flow-based-domain outputs/illustrative-alegro-domain.csv --output outputs/alegro-example
```

The route split applies to the market model. The replay still uses proxy limits for other borders, with the supplied flow-based constraints added to those limits. Historical validation and the full treatment of the Core allocation domains are pending.
