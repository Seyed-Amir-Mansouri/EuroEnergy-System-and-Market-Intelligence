"""Evidence and input binding for the frozen 2026 Germany–Luxembourg price experiment."""

import json
from pathlib import Path

import pandas as pd

from euroenergy.day_ahead import AVAILABLE, DELIVERY, _utc
from euroenergy.sources import _sha256


AREA = "DE-LU"
ZONE = "Europe/Berlin"
PREFIX, TRAIN, SELECT, HOLDOUT, END = (
    pd.Timestamp(value, tz=ZONE).tz_convert("UTC")
    for value in ("2025-12-25", "2026-01-01", "2026-03-16", "2026-04-13", "2026-05-11")
)
CALENDAR = pd.date_range(TRAIN, END, freq="15min", inclusive="left")
PRICES = pd.date_range(PREFIX, END, freq="15min", inclusive="left")
WEATHER = ("ifs_shortwave_w_per_m2", "gfs_temperature_c", "gfs_wind_speed_cubed")
HOLIDAYS = {"2026-01-01", "2026-04-03", "2026-04-06", "2026-05-01"}


def protected(area, start, end):
    return area == AREA and start < END and end > HOLDOUT


def _check_documents(root, record):
    documents = record.get("documents")
    if not isinstance(documents, list) or not documents:
        raise ValueError("Provide the original operator evidence documents")
    for item in documents:
        if not all(isinstance(item.get(k), str) and item[k].strip() for k in ("issuer", "reference", "file")):
            raise ValueError("Each evidence document requires its issuer, reference and file")
        path = (root / item["file"]).resolve()
        if not path.is_relative_to(root) or not path.is_file() or not path.stat().st_size or _sha256(path) != item["sha256"]:
            raise ValueError("Missing or altered source evidence for " + item["reference"])


def verify_evidence(manifest, calendar_path, actual_path):
    """Check a reviewed evidence index. A digest alone cannot authenticate its issuer."""
    if manifest is None:
        raise ValueError("Missing operator evidence for actual DE-LU closures and original price revisions")
    path = Path(manifest)
    data = json.loads(path.read_bytes())
    if data.get("purpose") not in ("operator_reviewed", "synthetic_rehearsal"):
        raise ValueError("Identify reviewed operator evidence or a synthetic rehearsal")
    if (data["schema_version"] != 1 or data["area"] != AREA or data["market"] != "SDAC"
            or data["last_delivery"] != "2026-05-10"):
        raise ValueError("Operator evidence must cover the frozen DE-LU SDAC experiment")
    gates, prices = data["closures"], data["prices"]
    if (gates["first_delivery"] != "2026-01-01" or gates["basis"] not in
            ("actual_closure_log", "certified_noon_exceptions")):
        raise ValueError("Require actual closure events or a certified exception list for all 130 delivery days")
    if (prices["first_delivery"] != "2025-12-25" or prices["basis"] != "original_and_all_revisions"):
        raise ValueError("Require original publication and revision evidence for all 137 delivery days")
    for record in (gates, prices):
        _check_documents(path.parent.resolve(), record)
    if _sha256(calendar_path) != gates["calendar_sha256"] or _sha256(actual_path) != prices["revisions_sha256"]:
        raise ValueError("Calendar or price revisions changed since evidence review")
    return data, {"purpose": data["purpose"], "operator_evidence_sha256": _sha256(path),
                  "calendar_sha256": gates["calendar_sha256"],
                  "actual_revisions_sha256": prices["revisions_sha256"], "closure_basis": gates["basis"],
                  "price_basis": prices["basis"]}


def verify_clock(keys, evidence):
    rows = keys.sort_values(DELIVERY)
    if not pd.DatetimeIndex(rows[DELIVERY]).equals(CALENDAR):
        raise ValueError("The release calendar must cover all 12,476 quarters including the spring clock change")
    certified = evidence["closures"]["basis"] == "certified_noon_exceptions"
    exceptions = evidence["closures"].get("exceptions", {})
    if certified and (evidence["closures"].get("noon_confirmed_on_all_other_days") is not True
                      or "exceptions" not in evidence["closures"] or not isinstance(exceptions, dict)):
        raise ValueError("The operator must explicitly confirm noon on all remaining days")
    dates = rows[DELIVERY].dt.tz_convert(ZONE).dt.date
    count = 0
    for day, group in rows.groupby(dates):
        if group.auction_close_utc.nunique() != 1 or group.as_of_utc.nunique() != 1:
            raise ValueError(f"{day} needs a single verified closure and cutoff")
        trading = day - pd.Timedelta(days=1)
        noon = pd.Timestamp(f"{trading} 12:00", tz=ZONE).tz_convert("UTC")
        gate, cutoff = group.iloc[0][["auction_close_utc", "as_of_utc"]]
        if (gate.tz_convert(ZONE).date() != trading or cutoff > gate - pd.Timedelta(hours=1)
                or (gate == noon and cutoff != noon - pd.Timedelta(hours=1))):
            raise ValueError(f"{day} has an invalid trading day or forecast cutoff")
        if certified:
            expected = noon
            if day.isoformat() in exceptions:
                count += 1
                expected = _utc(pd.Series([exceptions[day.isoformat()]], dtype="string"), "Certified exception").iat[0]
            if gate != expected:
                raise ValueError(f"{day} closure disagrees with certified operator evidence")
    if certified and count != len(exceptions):
        raise ValueError("Certified exceptions outside the delivery period")


def verify_publications(prices, keys):
    rows = prices.loc[prices[DELIVERY].ge(PREFIX) & prices[DELIVERY].lt(END)].copy()
    if not pd.DatetimeIndex(rows[DELIVERY].unique()).sort_values().equals(PRICES):
        raise ValueError("Missing native quarters in the price history including 25–31 December")
    required = {"published_at_utc", "revision_id", "source_ref", "native_minutes"}
    if not required.issubset(rows) or not pd.to_numeric(rows.native_minutes, errors="coerce").eq(15).all():
        raise ValueError("Release prices require source, publication, revision and native 15-minute evidence")
    if (("availability_basis" in rows and not rows.availability_basis.isin(
            ["verified_update_times", "operator_publication"]).all())
            or ("original_publication_verified" in rows and not rows.original_publication_verified.eq(True).all())):
        raise ValueError("Observed snapshots cannot establish the original release history")
    if "source_sequence" in rows and not pd.to_numeric(rows.source_sequence, errors="coerce").eq(1).all():
        raise ValueError("Expected the verified DE-LU day-ahead price sequence")
    if (any(rows[c].astype("string").str.strip().fillna("").eq("").any() for c in ("revision_id", "source_ref"))
            or rows.duplicated([DELIVERY, "revision_id"]).any()):
        raise ValueError("Missing or duplicated source revision identifiers")
    published = _utc(rows.published_at_utc.astype("string"), "Original price publication")
    gates = rows[DELIVERY].map(keys.set_index(DELIVERY).auction_close_utc)
    if published.gt(rows[AVAILABLE]).any() or published.lt(gates).any():
        raise ValueError("Invalid publication, availability or original price timing")
    rows["published"] = published
    if rows.sort_values(AVAILABLE).groupby(DELIVERY).published.diff().lt(pd.Timedelta(0)).any():
        raise ValueError("Price revisions arrived out of publication order")


def verify_forecasts(forecasts, inputs, binding):
    if forecasts is None:
        raise ValueError("Check the generated forecast archive before opening evaluation prices")
    table = Path(forecasts)
    archive = json.loads((table.parent / "forecast_archive.json").read_bytes())
    columns = ("start", "end_exclusive", "as_of_utc", "auction_close_utc", "source_sha256")
    generated = [{key: row[key] for key in columns} for row in archive["daily"] if AREA in row["market_areas"]]
    if (archive["study"] != "pre_auction_forecast_archive" or archive["calendar_sha256"] != binding["calendar_sha256"]
            or archive["output_sha256"]["forecasts.csv"] != _sha256(table) or generated != inputs):
        raise ValueError("The forecast archive differs from the checked calendar, input sources or generated prices")
    binding["forecasts_sha256"] = archive["output_sha256"]["forecasts.csv"]


def require_release(report, forecasts, revisions, features, evaluation, *, training, selection, start, end,
                    area, lead, zone, weather, analog, boosted, blend, holidays):
    """Refuse the protected benchmark before opening revisions or evaluation without passing preflight."""
    if report is None:
        raise ValueError("A passing evaluation preflight is required for the sealed DE-LU holdout")
    if ((training, selection, start, end) != (TRAIN, SELECT, HOLDOUT, END) or area != AREA
            or lead < 60 or zone != ZONE or weather != WEATHER or not analog or boosted or blend
            or {d.isoformat() for d in holidays} != HOLIDAYS):
        raise ValueError("The protected DE-LU benchmark must follow the frozen release settings")
    try:
        record = json.loads(Path(report).read_bytes())
        verified = record["release_evidence"]
        if (record["study"] != "forecast_archive_preflight" or record["ready"] is not True or record["issues"]
                or record["area"] != AREA or record["start_utc"] != TRAIN.isoformat()
                or record["end_exclusive_utc"] != END.isoformat() or record["minimum_lead_minutes"] != lead
                or any(record[k] != len(CALENDAR) for k in ("calendar_intervals", "observed_price_intervals",
                                                          "evaluation_price_intervals", "expected_intervals"))
                or record["pre_holdout_model_selection"]["selection_start_utc"] != SELECT.isoformat()
                or record["pre_holdout_model_selection"]["holdout_start_utc"] != HOLDOUT.isoformat()
                or verified["purpose"] not in ("operator_reviewed", "synthetic_rehearsal")
                or verified["closure_basis"] not in ("actual_closure_log", "certified_noon_exceptions")
                or verified["schema_version"] != 1 or verified["price_intervals_with_prefix"] != len(PRICES)
                or verified["price_basis"] != "original_and_all_revisions" or not verified["operator_evidence_sha256"]):
            raise ValueError("The release preflight does not certify the full DE-LU experiment")
        for key, path in (("forecasts", forecasts), ("features", features), ("actual_revisions", revisions),
                          ("evaluation", evaluation)):
            digest = verified[key + "_sha256"]
            if path is None or _sha256(Path(path)) != digest:
                raise ValueError(f"{key} differs from the checked DE-LU preflight")
        return verified["purpose"]
    except (KeyError, TypeError) as error:
        raise ValueError("Incomplete DE-LU release preflight") from error
