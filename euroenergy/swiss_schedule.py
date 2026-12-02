"""Reconcile archived Swiss border schedules with the Swissgrid CSV."""

import hashlib
import json
from pathlib import Path

import pandas as pd

from euroenergy.scarcity import TOLERANCE_MW, _shortfall


SWISSGRID_BORDER_COLUMNS = {
    "J:Kommerzielle Lastflüsse Österreich Netto (Total) [MW]": "AT--CH",
    "K:Kommerzielle Lastflüsse Deutschland Netto (Total) [MW]": "CH--DE-LU",
    "L:Kommerzielle Lastflüsse Frankreich Netto (Total) [MW]": "CH--FR",
    "M:Kommerzielle Lastflüsse Italien Netto (Total) [MW]": "CH--IT",
}
SWISSGRID_TOTAL = "N:Kommerzielle Lastflüsse Summe alle Grenzen Netto (Total) [MW]"
ARCHIVED = "archived_net_export_mw"
TIMESTAMP = "utc_start"


def _read_swissgrid_schedules(path):
    columns = ["Date Time", *SWISSGRID_BORDER_COLUMNS, SWISSGRID_TOTAL]
    raw = pd.read_csv(path, sep=";", encoding="utf-8-sig", usecols=columns)
    clock = pd.to_datetime(raw.pop("Date Time"), format="%d.%m.%Y %H:%M")
    clock = clock.dt.tz_localize("Europe/Zurich", ambiguous="infer").dt.tz_convert("UTC")
    if not clock.is_unique or not clock.is_monotonic_increasing or not clock.eq(clock.dt.floor("15min")).all():
        raise ValueError("Swissgrid timestamps must form ordered, unique UTC quarter-hour labels")
    return raw.set_index(pd.Index(clock, name=TIMESTAMP)).rename(columns=SWISSGRID_BORDER_COLUMNS)


def run_swiss_schedule_audit(swissgrid_path, replay_dir):
    swissgrid = _read_swissgrid_schedules(swissgrid_path)
    source = {"swissgrid_csv_sha256": hashlib.sha256(Path(swissgrid_path).read_bytes()).hexdigest()}
    return compare_swiss_schedules(swissgrid, replay_dir, "swissgrid", source, total_column=SWISSGRID_TOTAL)


def compare_swiss_schedules(published, replay_dir, label, provenance, *, total_column=None):
    replay_dir = Path(replay_dir)
    borders = list(SWISSGRID_BORDER_COLUMNS.values())
    schedule_column = f"{label}_net_export_mw"
    clearing = pd.read_csv(replay_dir / "zonal_clearing.csv", usecols=[
        "area", TIMESTAMP, "demand_mw", "unserved_mw", "diagnostic_interval",
    ], parse_dates=[TIMESTAMP])
    clearing = clearing.loc[clearing.area.eq("CH")].drop(columns="area").set_index(TIMESTAMP, verify_integrity=True)
    if clearing.empty:
        raise ValueError("The replay does not contain Swiss clearing results")
    exchange = pd.read_csv(replay_dir / "border_exchanges.csv", usecols=[
        "border", "origin", "destination", TIMESTAMP, "fixed_trade", "simulated_exchange_mw",
    ], parse_dates=[TIMESTAMP])
    exchange = exchange.loc[exchange.origin.eq("CH") | exchange.destination.eq("CH")].copy()
    if set(exchange.border) != set(borders) or not exchange.fixed_trade.all():
        raise ValueError("The replay must fix schedules on all four Swiss borders")
    exchange[ARCHIVED] = exchange.simulated_exchange_mw.where(exchange.origin.eq("CH"), -exchange.simulated_exchange_mw)
    archived = exchange.pivot(index=TIMESTAMP, columns="border", values=ARCHIVED).reindex(clearing.index)
    if archived[borders].isna().any().any():
        raise ValueError("The replay must cover every Swiss border and study interval")
    matched = published.reindex(clearing.index)
    published_total = matched[borders].sum(axis=1, min_count=len(borders))
    if total_column and (published_total - matched[total_column]).abs().gt(0.01).any():
        raise ValueError("Swissgrid's published net position differs from its four border schedules")

    border_summary = {}
    border_rows = []
    for border in borders:
        rows = pd.DataFrame({ARCHIVED: archived[border], schedule_column: matched[border]})
        difference = rows[schedule_column] - rows[ARCHIVED]
        rows[f"{label}_minus_archive_mw"] = difference
        error = difference.abs().dropna()
        border_summary[border] = {
            "matched_intervals": len(error),
            "mean_absolute_difference_mw": float(error.mean()) if len(error) else None,
            "maximum_absolute_difference_mw": float(error.max()) if len(error) else None,
            "intervals_with_difference_above_1_mw": int(error.gt(1).sum()),
        }
        border_rows.append(rows.assign(border=border))

    generation = pd.read_csv(replay_dir / "generation_dispatch.csv", usecols=[
        "area", TIMESTAMP, "available_mw",
    ], parse_dates=[TIMESTAMP])
    rows = clearing.assign(
        available_mw=generation.loc[generation.area.eq("CH")].groupby(TIMESTAMP).available_mw.sum(),
        **{ARCHIVED: archived[borders].sum(axis=1), schedule_column: published_total},
    )
    rows["archived_shortfall_mw"] = _shortfall(rows.demand_mw, rows.available_mw, rows[ARCHIVED])
    shortfall_column = f"{label}_shortfall_mw"
    rows[shortfall_column] = _shortfall(rows.demand_mw, rows.available_mw, rows[schedule_column])
    checked = rows.loc[~rows.diagnostic_interval]
    if checked.available_mw.isna().any() or (checked.archived_shortfall_mw - checked.unserved_mw).abs().gt(TOLERANCE_MW).any():
        raise ValueError("The Swiss generation and exchange inputs do not reproduce the replay shortfalls")
    comparable = checked.dropna(subset=[schedule_column])
    if comparable.empty:
        raise ValueError(f"There are no complete {label} schedules for this replay window")
    before = comparable.archived_shortfall_mw.gt(TOLERANCE_MW)
    after = comparable[shortfall_column].gt(TOLERANCE_MW)
    summary = {
        **provenance,
        "first_utc_interval": clearing.index.min().isoformat(),
        "last_utc_interval": clearing.index.max().isoformat(),
        "borders": border_summary,
        f"complete_{label}_intervals": int(rows[schedule_column].notna().sum()),
        "nondiagnostic_matched_intervals": len(comparable),
        "archived_shortfalls": int(before.sum()),
        f"{label}_shortfalls": int(after.sum()),
        "shortfalls_removed": int((before & ~after).sum()),
        "shortfalls_added": int((~before & after).sum()),
        "archived_shortfall_mwh": float(comparable.archived_shortfall_mw.sum() / 4),
        f"{label}_shortfall_mwh": float(comparable[shortfall_column].sum() / 4),
    }
    pd.concat(border_rows).to_csv(replay_dir / f"{label}_border_comparison.csv")
    rows.to_csv(replay_dir / f"{label}_shortfall_comparison.csv")
    (replay_dir / f"{label}_schedule_audit.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
