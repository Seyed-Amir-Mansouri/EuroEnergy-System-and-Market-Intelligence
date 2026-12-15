# Regional effects of the 2026 storage split

The [two-year comparison](benchmarks/closed-loop-first-731-days.json) covers 70,176 quarters across 120 areas from 3 December 2026 at 23:00 UTC to 3 December 2028 at 23:00 UTC exclusive. The revised case increased unserved energy by **1.115 GWh** over that period. The original case stays the control while the full revised trajectory and its physical audit are outstanding.

| Simulation interval | Change in unserved energy, split minus control (GWh) | Quarters higher | Quarters lower |
| --- | ---: | ---: | ---: |
| First year, 365 days | −27.194 | 223 | 473 |
| Second year, 366 days | +28.308 | 1,089 | 1,067 |
| Two years | +1.115 | 1,312 | 1,540 |

The control recorded 9,620.497 GWh and the split 9,621.612 GWh. Neither used artificial balancing. Summing changes by area gives 53.225 GWh of increases across 12 areas and 52.110 GWh of reductions across ten. Summing by quarter across the system gives 403.450 GWh of increases and 402.335 GWh of reductions. Each method allows offsets along a different dimension. Values are rounded separately.

The largest net increases were NON1 (+15.785 GWh), NOS1 (+12.757 GWh) and FI00 (+11.849 GWh). NON1 experienced 16 fewer hours of shortage despite higher total unserved energy. On quarters when its shortfall increased, it had 54.972 GWh less net imports and 67.419 GWh less net storage supply. Many other quarters offset those changes. The largest net reduction was NOM1 (−24.445 GWh). Mean absolute price change across all areas and quarters was €1.88/MWh. This measures a difference between two simulations.

## Opening 180 days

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

The 180-day study used a recovered checkpoint of 189 complete days and the two-year study used a later checkpoint of 828 days. Both came from the same ongoing experiment. Use the corresponding checkpoint in place of `$work/continuous` until the full revised archive passes the physical audit. Any later verified checkpoint of the same experiment covering the requested interval is sufficient. The comparison writes a new file each time. For the complete horizon use `--days 8794` without `--rerun-control`.

```powershell
python -m euroenergy.closed_loop_trajectory --control "$case/continuous-2026-2050-resumed" `
    --split "$work/continuous" --days 731 --output "$work/first-731-comparison.json"
```

For an independent check, run this Python snippet on the same pair of archives. It reads only the 96 committed quarters from each daily window, checks both published periods area by area and partitions the system change into the two simulation years. The threshold for counting changed quarters is 0.00001 MWh.

```python
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np

base = Path("outputs/data-foundation/commodities/other-non-res/continuous-2026-2050-resumed")
split = Path("outputs/data-foundation/eraa-closed-loop/split-01/checkpoint-800")
areas = json.loads((base / "summary.json").read_bytes())["areas"]
totals = {}
for key, folder in (("control", base), ("split", split)):
    days = []
    with ZipFile(folder / "scenario_windows.zip") as archive:
        for i in range(1, 732):
            with np.load(BytesIO(archive.read(f"windows/{i}.npz")), allow_pickle=False) as data:
                days.append(data["unserved"][:96].astype(float) / 4)
    values = np.concatenate(days)
    assert values.shape == (70176, 120)
    for count in (180, 731):
        report = json.loads(Path(f"docs/benchmarks/closed-loop-first-{count}-days.json").read_bytes())
        rows = report["areas_with_unserved_energy"]
        expected = [rows.get(a, {}).get(f"{key}_mwh", 0) for a in areas]
        np.testing.assert_allclose(values[:count*96].sum(axis=0), expected, atol=0.0006, rtol=0)
    totals[key] = values.sum(axis=1)
delta = totals["split"] - totals["control"]
for block in (delta[:365*96], delta[365*96:], delta):
    print(block.sum()/1000, (block > 1e-5).sum(), (block < -1e-5).sum())
```
