"""Check published or modelled net positions against a supplied flow-based domain."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.flow_based import FlowBasedDomain, _read_period_csv
from euroenergy.replay import _quarter_hour


def run_flow_based_audit(domain_path, positions_path, output, start, end, *, tolerance_mw=1.0):
    first, last = map(_quarter_hour, (start, end))
    if first >= last:
        raise ValueError("The audit start must precede the exclusive end")
    if not np.isfinite(tolerance_mw) or tolerance_mw < 0:
        raise ValueError("The violation tolerance must be finite and nonnegative")
    timeline = pd.date_range(first, last, freq="15min", inclusive="left")
    columns = ["utc_start", "area", "net_position_mw"]
    rows, positions_hash = _read_period_csv(positions_path, timeline, columns, "Net position")
    if rows.area.isna().any():
        raise ValueError("Net position rows need a market area or hub")
    if rows.duplicated(["utc_start", "area"]).any():
        raise ValueError("Net positions contain duplicate period and area rows")
    net = pd.to_numeric(rows.net_position_mw).to_numpy(dtype=float)
    if not np.isfinite(net).all():
        raise ValueError("Net positions must be finite")
    positions = rows.assign(net_position_mw=net).pivot(index="utc_start", columns="area", values="net_position_mw")
    missing = timeline.difference(positions.index)
    if len(missing):
        raise ValueError(f"Net positions are missing {len(missing)} audit periods, starting {missing[0].isoformat()}")
    domain = FlowBasedDomain(domain_path, timeline, positions.columns)
    frames = []
    for period in timeline:
        constraints = domain.at(period)
        by_area = positions.loc[period].reindex(constraints.ptdf.columns)
        absent = by_area.index[by_area.isna()]
        if len(absent):
            raise ValueError(f"{period.isoformat()}: missing net positions for {', '.join(absent)}")
        used = constraints.ptdf @ by_area
        excess = used - constraints.ram_mw
        frames.append(pd.DataFrame({
            "utc_start": period, "ptdf_weighted_net_export_mw": used,
            "ram_mw": constraints.ram_mw, "excess_mw": excess.clip(lower=0.0),
            "exceeds_tolerance": excess.gt(tolerance_mw),
        }).reset_index())
    report = pd.concat(frames, ignore_index=True)
    violations = report.loc[report.exceeds_tolerance]
    summary = {
        "study": "flow_based_net_position_feasibility_check",
        "start": first.isoformat(), "end_exclusive": last.isoformat(),
        "audit_periods": len(timeline), "constraint_periods": len(report),
        "tolerance_mw": tolerance_mw, "constraints_over_tolerance": len(violations),
        "periods_over_tolerance": int(violations.utc_start.nunique()),
        "max_excess_mw": max(0.0, float(report.excess_mw.max())),
        "domain_sha256": domain.sha256, "net_positions_sha256": positions_hash,
    }
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    report.to_csv(output / "flow_based_position_audit.csv", index=False)
    (output / "flow_based_position_audit.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
