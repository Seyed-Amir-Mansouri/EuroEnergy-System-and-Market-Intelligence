# Regional effects of the 2026 storage split

The [first 180 days](benchmarks/closed-loop-first-180-days.json) of the DE00 and LUV1 experiment cover 17,280 matched quarters from 3 December 2026 at 23:00 UTC to 1 June 2027 at 23:00 UTC exclusive. Across 120 areas, unserved energy fell from **2,557.27 to 2,547.77 GWh**. Nine areas improved by 14.93 GWh in total. Four worsened by 5.43 GWh. The net reduction was 9.50 GWh, or 0.37%. Neither case used artificial balancing.

This is an interim diagnostic selected during a running simulation. The cases use modeled weather and demand. The comparison cannot establish historical price accuracy or full-horizon adequacy. No parameter, transfer rating or reserve rule was selected using these results. The [opening week](eraa-closed-loop.md) and this longer comparison use the same split and unchanged planning assumptions.

## Where the shortfall increased

The report accounts for generation, net imports, net storage discharge and artificial supply at every area and quarter. A decrease in supply must reconcile with the increase in unserved load at constant demand within 0.00001 MW. The table shows the four areas with a net increase. Each hour listed starts on the hour in UTC and includes all four quarters.

| Planning node | Affected hours in 2027 | Additional unserved energy (MWh) | Change in supply |
| --- | --- | ---: | --- |
| NOS2 | 16 February at 06, 07 and 13 | 2,989.76 | Reservoir discharge fell by 2,989.76 MWh. |
| NOS1 | 16 and 17 February at 15 | 1,873.47 | Net imports on the NOS1–NOS2 link fell by 1,873.47 MWh. |
| SE02 | 16 March at 08 | 379.48 | Net imports from SE01 and SE03 fell by 264.73 and 114.75 MWh respectively. |
| LT00 | 22 February at 04 | 191.23 | Net imports on the LT00–SE04 link fell by 191.23 MWh. |

None of the changed flows in these rows hit the revised case's import limit during the affected quarters. For LT00 and SE02, the local price stayed the same even though the system shortfall increased. Neither higher prices nor saturation on those links explains the local increase.

The NOS2 reservoir began the 15 February 23:00 UTC solve at 3,917,974.63 MWh in the control and 3,902,726.84 MWh in the revised case. The latter had 15,247.78 MWh less stored energy. Both 48-hour solutions ended at the same effective lower bound of 3,911,061.06 MWh. The revised case still had at least 7,630 MW of unused turbine capacity during the 12 affected quarters. A test of intertemporal water constraints is therefore more informative here than a turbine uprating. These are storage and dispatch diagnostics. They do not prove a specific physical outage or transmission bottleneck.

The largest reductions were 5,784.26 MWh in NOM1 and 3,973.28 MWh in NOS3. Both also had quarters with higher shortages. The machine-readable report keeps increases and decreases separate within each area. It includes all 20 areas with any material shortage. Across all areas and quarters, the mean absolute difference between simulated prices was €3.79/MWh.

## Reproduction

A fresh 181-day control solve completed in 545.63 seconds. Its physical audit covered 17,376 quarters. The maximum market balance residual was below 5e-11 MW and the maximum storage residual below 5e-9 MWh. The first 180 daily window files, including all 48 hours of each solve, matched the original control byte for byte. The report retains the ordered digest of the 180 payload hashes.

Use the [paired inputs and full revised run](eraa-closed-loop.md#reproduction) and the original compact archive. The first 180 commitments require a further day of lookahead to reproduce the original 48-hour windows. The comparison checks the original archive against the [verified reference hashes](benchmarks/planning-bridge-2026-2050.json) and checks the revised checkpoint or final archive against the split input and planning registry. It compares only committed quarters, verifies storage continuity, and requires identical profiles for demand, available generation, transfer limits and inflows across both cases.

```powershell
$registry = 'data/planning-market-2026.json'
python -m euroenergy scenario --inputs "$work/control.json" --start 2026-12-03T23:00Z `
    --end 2027-06-02T23:00Z --lookahead-hours 48 --compact --no-cache `
    --planning-registry $registry --output "$work/control-181"
python -m euroenergy scenario-audit --inputs "$work/control.json" --scenario-dir "$work/control-181" `
    --planning-registry $registry --output "$work/control-181-audit.json"
python -m euroenergy.closed_loop_trajectory --control "$case/continuous-2026-2050-resumed" `
    --split "$work/continuous" --days 180 --rerun-control "$work/control-181" `
    --output "$work/first-180-comparison.json"
python -m pytest -q tests/test_closed_loop_trajectory.py
```

For the interim run, `--split` points to a separate recovered checkpoint covering 189 complete days. The source process continued writing to its own directory. The first 180 days can also be checked against any later verified checkpoint of the same experiment. After the complete run passes its physical audit, use the completed archive with `--days 8794` and omit the shorter `--rerun-control` option for the full comparison. A partial checkpoint never qualifies as a full run.
