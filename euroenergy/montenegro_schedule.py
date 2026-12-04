"""Trace the Italy–Montenegro replay schedule and compare operator records."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from euroenergy.entsoe_schedule import API_URL, EIC, _download_direction, _read_direction
from euroenergy.history import _series_frame
from euroenergy.replay import _quarter_hour
from euroenergy.sources import MARKET_URL, _sha256


BORDER = "IT--ME"
TOLERANCE_MW = 1e-6


def _archived_exchange(root, receipts, timeline, country, neighbour, sign):
    matches = [item for item in receipts if item["url"] == f"{MARKET_URL}/cbet"
               and item["parameters"]["country"] == country.lower()]
    if len(matches) != 1 or matches[0]["status"] != "available":
        raise ValueError(f"Expected a single available Energy-Charts receipt for {country}")
    receipt = matches[0]
    path = root / "cbet" / f"{country}.json"
    if _sha256(path) != receipt["sha256"]:
        raise ValueError(f"Energy-Charts receipt does not match {path.name}")
    payload = json.loads(path.read_bytes())
    series = [item["data"] for item in payload["countries"] if item["name"] == neighbour]
    if len(series) != 1:
        raise ValueError(f"Expected one {neighbour} exchange series in {path.name}")
    frame, minutes = _series_frame(payload, {"exchange": series[0]}, timeline)
    if minutes not in (15, 30, 60) or np.isinf(frame["exchange"]).any():
        raise ValueError(f"Unsupported exchange data in {path.name}")
    return frame["exchange"] * (sign * 1000), {
        "url": receipt["url"], "parameters": receipt["parameters"],
        "sha256": receipt["sha256"], "local_file_time_utc": receipt.get("local_file_time_utc"),
        "native_minutes": minutes,
    }


def _official_schedule(cache, timeline, start, end, fetch):
    values, records = [], {}
    for origin, destination in (("IT-CSUD", "ME"), ("ME", "IT-CSUD")):
        name = f"{origin}-to-{destination}.xml"
        report = {"out_domain": EIC[origin], "in_domain": EIC[destination]}
        records[name] = report
        series = pd.Series(np.nan, index=timeline)
        if cache is not None:
            path = cache / f"{start:%Y%m%dT%H%MZ}_{end:%Y%m%dT%H%MZ}" / name
            report["path"] = str(path)
            if path.exists():
                series = _read_direction(path.read_bytes(), origin, destination)
                report["sha256"] = _sha256(path)
            elif fetch:
                try:
                    series, report["sha256"] = _download_direction(path, origin, destination, start, end)
                except ValueError as error:
                    report["unavailable"] = str(error)
            else:
                report["unavailable"] = "Missing cached response"
        series = series.reindex(timeline)
        if np.isinf(series).any() or series.lt(0).any():
            raise ValueError(f"Expected a non-negative directional ENTSO-E schedule in {name}")
        values.append(series)
        report["quarters"] = int(series.count())
    forward, reverse = values
    return forward, reverse, records


def _agreement(left, right):
    differences = (left - right).abs().dropna()
    return {
        "matched_quarters": len(differences),
        "different_quarters": int(differences.gt(TOLERANCE_MW).sum()),
        "mae_mw": float(differences.mean()) if len(differences) else None,
        "max_abs_difference_mw": float(differences.max()) if len(differences) else None,
    }


def _schedule_metrics(series):
    observed = series.dropna()
    return {
        "observed_quarters": len(observed),
        "montenegro_export_quarters": int(observed.lt(-TOLERANCE_MW).sum()),
        "montenegro_export_600mw_quarters": int(observed.add(600).abs().le(TOLERANCE_MW).sum()),
        "montenegro_export_peak_mw": max(0.0, -float(observed.min())) if len(observed) else None,
        "montenegro_to_italy_mwh": float(-0.25 * observed.clip(upper=0).sum()) if len(observed) else None,
        "italy_to_montenegro_mwh": float(0.25 * observed.clip(lower=0).sum()) if len(observed) else None,
    }


def run_montenegro_schedule_audit(replay_dir, market_data, output, *, official_cache=None, fetch=False):
    """Audit net commercial exchanges, positive from Italy to Montenegro."""
    replay_dir, market_data, output = map(Path, (replay_dir, market_data, output))
    if output.resolve() == replay_dir.resolve():
        raise ValueError("The schedule audit output must differ from the replay directory")
    if fetch and official_cache is None:
        raise ValueError("An ENTSO-E cache directory is required to fetch schedules")
    replay = json.loads((replay_dir / "summary.json").read_bytes())
    calibration, start, end = map(_quarter_hour, (replay["calibration_start"], replay["start"], replay["end_exclusive"]))
    if not calibration < start < end:
        raise ValueError("Expected a historical calibration period followed by the replay period")
    timeline = pd.date_range(calibration, end, freq="15min", inclusive="left", name="utc_start")
    replay_timeline = timeline[timeline >= start]
    manifest = market_data / "sources.json"
    manifest_sha256 = _sha256(manifest)
    if replay.get("market_input_manifest_sha256") != manifest_sha256:
        raise ValueError("The archived market data manifest does not match the replay")
    receipts = json.loads(manifest.read_bytes())
    italy, italy_source = _archived_exchange(market_data, receipts, timeline, "IT", "Montenegro", -1)
    montenegro, me_source = _archived_exchange(market_data, receipts, timeline, "ME", "Italy", 1)
    data = pd.DataFrame({"energy_charts_italy_mw": italy, "energy_charts_montenegro_mw": montenegro})

    replay_path = replay_dir / "border_exchanges.csv"
    columns = ["utc_start", "border", "fixed_trade_source", "simulated_exchange_mw", "observed_exchange_mw", "limit_mw"]
    rows = pd.read_csv(replay_path, usecols=columns, parse_dates=["utc_start"])
    rows = rows.loc[rows.border.eq(BORDER)].set_index("utc_start").sort_index()
    if not rows.index.equals(replay_timeline):
        raise ValueError("The replay must contain exactly one Italy–Montenegro row per quarter-hour")
    data = data.join(rows.drop(columns="border").add_prefix("replay_"))

    forward, reverse, official = _official_schedule(
        Path(official_cache) if official_cache is not None else None, replay_timeline, start, end, fetch,
    )
    data["entsoe_italy_to_montenegro_mw"] = forward
    data["entsoe_montenegro_to_italy_mw"] = reverse
    data["entsoe_net_dayahead_mw"] = forward - reverse
    result = {
        "border": BORDER, "positive_direction": "Italy to Montenegro",
        "calibration_start": calibration.isoformat(), "start": start.isoformat(), "end_exclusive": end.isoformat(),
        "replay_quarters": len(replay_timeline), "energy_charts_manifest_sha256": manifest_sha256,
        "replay_border_exchanges_sha256": _sha256(replay_path),
        "energy_charts_sources": {"IT": italy_source, "ME": me_source},
        "energy_charts_reporter_agreement": _agreement(italy, montenegro),
        "energy_charts_calibration": _schedule_metrics(italy.loc[italy.index < start]),
        "energy_charts_replay_period": _schedule_metrics(italy.reindex(replay_timeline)),
        "replay_observation_agreement": _agreement(data.replay_observed_exchange_mw, italy),
        "replay_schedule_agreement": _agreement(data.replay_simulated_exchange_mw, italy),
        "replay_schedule_sources": rows.fixed_trade_source.value_counts().to_dict(),
        "entsoe_endpoint": API_URL, "entsoe_document_type": "A09", "entsoe_contract_type": "A01",
        "entsoe_directions": official,
        "entsoe_agreement": _agreement(data.entsoe_net_dayahead_mw, italy),
    }
    output.mkdir(parents=True, exist_ok=True)
    data.to_csv(output / "schedule_quarters.csv")
    (output / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return result
