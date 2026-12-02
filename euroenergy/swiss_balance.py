"""Compare the archived Swiss power balance with Swissgrid energy statistics."""

import hashlib
import json
from pathlib import Path

import pandas as pd

from euroenergy.history import OFFER_PRICES, _read, _series_frame
from euroenergy.scarcity import TOLERANCE_MW, _net_exports, _shortfall
from euroenergy.sources import market_folder


SWISSGRID_LOAD = "Total energy consumption Swiss controlblock"
SWISSGRID_GENERATION = "Total energy production Swiss controlblock"
EXPORT_COLUMNS = [f"Cross Border Exchange CH->{area}" for area in ("AT", "DE", "FR", "IT")]
IMPORT_COLUMNS = [f"Cross Border Exchange {area}->CH" for area in ("AT", "DE", "FR", "IT")]


def _read_swissgrid_power(path, timeline, fields):
    try:
        from openpyxl import load_workbook
    except ImportError as error:
        raise ValueError("Install the metered extra to read the Swissgrid workbook") from error

    workbook = load_workbook(path, read_only=True, data_only=True)
    local_days = timeline.tz_convert("Europe/Zurich").tz_localize(None).normalize()
    start, end = local_days.min(), local_days.max() + pd.Timedelta(days=1)
    try:
        sheet = workbook["Zeitreihen0h15"]
        records = sheet.iter_rows(values_only=True)
        headers = [str(cell).split("\n")[-1] for cell in next(records)]
        units = next(records)
        positions = [headers.index(field) for field in fields]
        if any(units[pos] != "kWh" for pos in positions):
            raise ValueError("Expected Swissgrid quarter-hour energy in kWh")
        dates, quantities = [], []
        for row in records:
            stamp = row[0]
            if stamp is None or stamp < start:
                continue
            if stamp >= end:
                break
            dates.append(stamp)
            quantities.append([row[pos] for pos in positions])
    finally:
        workbook.close()

    clock = pd.DatetimeIndex(dates, name="utc_start").tz_localize("Europe/Zurich", ambiguous="infer").tz_convert("UTC")
    if not clock.is_unique or not clock.is_monotonic_increasing or not clock.equals(clock.floor("15min")):
        raise ValueError("Expected ordered, unique Swissgrid quarter-hours")
    energy = pd.DataFrame(quantities, index=clock, columns=fields, dtype=float)
    return energy.reindex(timeline) / 250  # quarter-hour kWh to mean MW


def _read_swissgrid_balance(path, timeline):
    fields = [SWISSGRID_LOAD, SWISSGRID_GENERATION, *EXPORT_COLUMNS, *IMPORT_COLUMNS]
    power = _read_swissgrid_power(path, timeline, fields)
    by_border = {
        f"physical_{area}_mw": power[exported] - power[imported]
        for area, exported, imported in zip(("AT", "DE", "FR", "IT"), EXPORT_COLUMNS, IMPORT_COLUMNS, strict=True)
    }
    return pd.DataFrame({
        "swissgrid_load_mw": power[SWISSGRID_LOAD],
        "swissgrid_generation_mw": power[SWISSGRID_GENERATION],
        "swissgrid_workbook_net_export_mw": (
            power[EXPORT_COLUMNS].sum(axis=1, min_count=len(EXPORT_COLUMNS))
            - power[IMPORT_COLUMNS].sum(axis=1, min_count=len(IMPORT_COLUMNS))
        ),
        **by_border,
    })


def _summarize_balance(rows):
    return {
        "intervals": len(rows),
        "archived_balance_mean_absolute_residual_mw": float(rows.archived_balance_residual_mw.abs().mean()),
        "swissgrid_balance_mean_absolute_residual_mw": float(rows.swissgrid_balance_residual_mw.abs().mean()),
        "swissgrid_balance_max_absolute_residual_mw": float(rows.swissgrid_balance_residual_mw.abs().max()),
        "swissgrid_minus_archived_generation_mean_mw": float((rows.swissgrid_generation_mw - rows.archived_generation_mw).mean()),
        "archived_minus_swissgrid_load_mean_mw": float((rows.archived_load_mw - rows.swissgrid_load_mw).mean()),
    }


def run_swiss_balance_audit(root, replay_dir, source_start, source_end, swissgrid_path):
    replay_dir = Path(replay_dir)
    archive = market_folder(root, source_start, source_end)
    replay = _read(replay_dir / "summary.json")
    if (pd.Timestamp(source_start) != pd.Timestamp(replay["calibration_start"])
            or pd.Timestamp(source_end) != pd.Timestamp(replay["input_archive_end_exclusive"])):
        raise ValueError("The archived source window must match the replay")
    clearing = pd.read_csv(replay_dir / "zonal_clearing.csv", parse_dates=["utc_start"])
    swiss = clearing.loc[clearing.area.eq("CH")].set_index("utc_start", verify_integrity=True).sort_index()
    if swiss.empty:
        raise ValueError("The replay does not contain Swiss clearing results")
    metered = _read_swissgrid_balance(swissgrid_path, swiss.index)
    source_path = archive / "public_power" / "CH.json"
    source = _read(source_path)
    payload = {item["name"]: item["data"] for item in source.get("production_types", [])}
    fuels = sorted(OFFER_PRICES.keys() & payload.keys())
    if not fuels or "Load" not in payload:
        raise ValueError("The archive must contain Swiss load and generation by fuel")
    frame, native = _series_frame(source, {key: payload[key] for key in ["Load", *fuels]}, swiss.index)
    if (frame.Load - swiss.demand_mw).abs().gt(TOLERANCE_MW).any():
        raise ValueError("Archived Swiss load differs from the load used in the replay")

    exchange = pd.read_csv(replay_dir / "border_exchanges.csv", parse_dates=["utc_start"])
    exports = _net_exports(exchange, "simulated_exchange_mw").xs("CH", level="area")
    rows = metered.assign(
        archived_load_mw=frame.Load,
        archived_generation_mw=frame[fuels].sum(axis=1, min_count=len(fuels)),
        archived_scheduled_net_export_mw=exports,
        replay_shortfall_mw=swiss.unserved_mw,
        diagnostic_interval=swiss.diagnostic_interval,
    )
    rows["archived_balance_residual_mw"] = rows.archived_load_mw + rows.archived_scheduled_net_export_mw - rows.archived_generation_mw
    rows["swissgrid_balance_residual_mw"] = rows.swissgrid_load_mw + rows.swissgrid_workbook_net_export_mw - rows.swissgrid_generation_mw
    matched = rows.dropna(subset=["archived_balance_residual_mw", "swissgrid_balance_residual_mw"])
    if matched.empty:
        raise ValueError("There are no complete quarter-hour balances in the two sources")
    shortfall = matched.loc[~matched.diagnostic_interval & matched.replay_shortfall_mw.gt(TOLERANCE_MW)]
    summary = {
        "swissgrid_workbook_sha256": hashlib.sha256(Path(swissgrid_path).read_bytes()).hexdigest(),
        "archived_swiss_power_sha256": hashlib.sha256(source_path.read_bytes()).hexdigest(),
        "archive_native_minutes": native,
        "archived_generation_fuels": fuels,
        "replay_intervals": len(swiss),
        "matched": _summarize_balance(matched),
        "matched_nondiagnostic_shortfall_intervals": _summarize_balance(shortfall) if len(shortfall) else {"intervals": 0},
    }
    rows.to_csv(replay_dir / "swissgrid_balance_comparison.csv")
    (replay_dir / "swissgrid_balance_audit.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def run_swiss_input_sensitivity(replay_dir):
    replay_dir = Path(replay_dir)
    balance_path = replay_dir / "swissgrid_balance_comparison.csv"
    schedule_path = replay_dir / "swissgrid_shortfall_comparison.csv"
    balance = pd.read_csv(balance_path, parse_dates=["utc_start"]).set_index("utc_start", verify_integrity=True).sort_index()
    schedule = pd.read_csv(schedule_path, parse_dates=["utc_start"]).set_index("utc_start", verify_integrity=True).sort_index()
    pairs = {
        "archived_load_mw": "demand_mw",
        "archived_scheduled_net_export_mw": "archived_net_export_mw",
        "replay_shortfall_mw": "unserved_mw",
    }
    if not balance.index.equals(schedule.index) or not balance.diagnostic_interval.equals(schedule.diagnostic_interval):
        raise ValueError("The balance and schedule audits must come from the same Swiss replay")
    for left, right in pairs.items():
        if not (balance[left] - schedule[right]).abs().le(TOLERANCE_MW).all():
            raise ValueError(f"The balance and schedule audits disagree on {left}")

    measured = ["swissgrid_load_mw", "swissgrid_generation_mw", "swissgrid_net_export_mw"]
    rows = balance[[*pairs, "swissgrid_load_mw", "swissgrid_generation_mw", "diagnostic_interval"]].join(
        schedule[["available_mw", "swissgrid_net_export_mw"]],
    )
    eligible = rows.loc[~rows.diagnostic_interval]
    matched = eligible.dropna(subset=["available_mw", *measured]).copy()
    if matched.empty:
        raise ValueError("There are no complete non-diagnostic Swiss intervals for the sensitivity")
    available = matched.available_mw
    archived_shortfall = _shortfall(matched.archived_load_mw, available, matched.archived_scheduled_net_export_mw)
    if not (archived_shortfall - matched.replay_shortfall_mw).abs().le(TOLERANCE_MW).all():
        raise ValueError("Archived load, capacity and schedules do not reproduce the replay shortfalls")
    metered_floor = matched.swissgrid_generation_mw.clip(lower=available)
    matched["metered_generation_floor_mw"] = metered_floor
    input_cases = {
        "replay_inputs": (matched.archived_load_mw, available),
        "metered_load": (matched.swissgrid_load_mw, available),
        "metered_generation_floor": (matched.archived_load_mw, metered_floor),
        "both_metered_inputs": (matched.swissgrid_load_mw, metered_floor),
    }
    schedules = {
        "archived_schedule": matched.archived_scheduled_net_export_mw,
        "swissgrid_intraday_schedule": matched.swissgrid_net_export_mw,
    }
    results = {}
    original = matched.replay_shortfall_mw.gt(TOLERANCE_MW)
    for schedule_name, exports in schedules.items():
        baseline = _shortfall(matched.archived_load_mw, available, exports).gt(TOLERANCE_MW)
        cases = {}
        for case_name, (load, supply) in input_cases.items():
            deficit = _shortfall(load, supply, exports)
            is_shortfall = deficit.gt(TOLERANCE_MW)
            matched[f"{schedule_name}_{case_name}_shortfall_mw"] = deficit
            cases[case_name] = {
                "shortfall_intervals": int(is_shortfall.sum()),
                "shortfall_mwh": float(deficit.sum() / 4),
                "shortfalls_removed": int((baseline & ~is_shortfall).sum()),
                "shortfalls_added": int((~baseline & is_shortfall).sum()),
            }
        results[schedule_name] = cases

    summary = {
        "inputs_sha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in (balance_path, schedule_path)},
        "replay_intervals": len(rows),
        "diagnostic_intervals": len(rows) - len(eligible),
        "missing_input_intervals": len(eligible) - len(matched),
        "matched_nondiagnostic_intervals": len(matched),
        "original_shortfall_intervals": int(original.sum()),
        "metered_generation_above_capacity_intervals": int((metered_floor - available).gt(TOLERANCE_MW).sum()),
        "cases_by_schedule": results,
    }
    matched.to_csv(replay_dir / "swiss_input_sensitivity.csv")
    (replay_dir / "swiss_input_sensitivity.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
