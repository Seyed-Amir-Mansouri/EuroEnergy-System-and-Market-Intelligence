"""Archive original GFS forecast fields and extract pre-auction DE-LU weather features."""

import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

from euroenergy.day_ahead import DELIVERY
from euroenergy.replay import _quarter_hour
from euroenergy.sources import _session


GFS = "https://noaa-gfs-bdp-pds.s3.amazonaws.com"
BERLIN = ZoneInfo("Europe/Berlin")
POINTS = ((9, 54), (12, 54), (8, 52), (11, 52), (13, 52), (7, 50), (10, 50), (12, 48), (6, 50))
FIELDS = {
    ("TMP", "2 m above ground"): "temperature",
    ("UGRD", "100 m above ground"): "wind_u",
    ("VGRD", "100 m above ground"): "wind_v",
    ("DSWRF", "surface"): "solar",
}
UNITS = {"temperature": "[K]", "wind_u": "[m/s]", "wind_v": "[m/s]", "solar": "[W/(m^2)]"}


def _slice_archive(session, url, directory):
    receipt = directory / "receipt.json"
    if receipt.is_file():
        return json.loads(receipt.read_bytes())
    directory.mkdir(parents=True, exist_ok=True)
    index = session.get(f"{url}.idx", timeout=(10, 30))
    index.raise_for_status()
    rows = [line.split(":") for line in index.text.splitlines()]
    fields = {}
    for row, following in zip(rows, rows[1:]):
        field = FIELDS.get(tuple(row[3:5]))
        if field is None:
            continue
        if field in fields:
            raise ValueError(f"Multiple {field} records in a GFS lead-time object")
        start, stop = int(row[1]), int(following[1]) - 1
        response = session.get(url, headers={"Range": f"bytes={start}-{stop}"}, timeout=(10, 30))
        response.raise_for_status()
        if (response.status_code != 206 or not response.headers.get("Content-Range", "").startswith(f"bytes {start}-{stop}/")
                or len(response.content) != stop - start + 1):
            raise ValueError(f"Invalid byte range for {field} in the GFS archive")
        updated = pd.Timestamp(response.headers["Last-Modified"]).isoformat()
        digest = hashlib.sha256(response.content).hexdigest()
        source = directory / f"{field}-{digest}.grib2"
        if not source.is_file():
            source.write_bytes(response.content)
        fields[field] = {"file": source.name, "sha256": digest, "available_at_utc": updated,
                         "byte_range": [start, stop], "forecast_step": row[5], "etag": response.headers.get("ETag")}
    if set(fields) != set(FIELDS.values()) or len({field["etag"] for field in fields.values()}) != 1:
        raise ValueError("Missing field or inconsistent GFS object revisions")
    result = {"url": url, "index_sha256": hashlib.sha256(index.content).hexdigest(), "fields": fields}
    with NamedTemporaryFile(dir=directory, suffix=".json.part", delete=False) as temporary:
        temporary.write(json.dumps(result, indent=2).encode())
    Path(temporary.name).replace(receipt)
    return result


def _weather_step(session, directory, run, hours, rasterio):
    stem = f"gfs.t00z.pgrb2.1p00.f{hours:03d}"
    url = f"{GFS}/gfs.{run:%Y%m%d}/00/atmos/{stem}"
    directory = directory / f"{run:%Y%m%d}" / f"f{hours:03d}"
    receipt = _slice_archive(session, url, directory)
    values, available = {}, []
    for name, field in receipt["fields"].items():
        raw = (directory / field["file"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != field["sha256"]:
            raise ValueError(f"Archived GRIB field fails its hash: {field['file']}")
        with rasterio.io.MemoryFile(BytesIO(raw)) as file, file.open() as dataset:
            tags = dataset.tags(1)
            valid = run + pd.Timedelta(hours=hours)
            if (int(tags["GRIB_REF_TIME"]) != int(run.timestamp()) or int(tags["GRIB_VALID_TIME"]) != int(valid.timestamp())):
                raise ValueError(f"GFS GRIB run or valid time does not match {stem}")
            if tags["GRIB_UNIT"] != UNITS[name]:
                raise ValueError(f"Unexpected GFS unit for {name} in {stem}: {tags['GRIB_UNIT']}")
            values[name] = np.asarray(list(dataset.sample(POINTS)))[:, 0]
        available.append(pd.Timestamp(field["available_at_utc"]))
    solar_step = re.fullmatch(r"(\d+)-(\d+) hour ave fcst", receipt["fields"]["solar"]["forecast_step"])
    if solar_step is None or int(solar_step[2]) != hours or not np.isfinite(list(values.values())).all():
        raise ValueError(f"Unexpected GFS solar averaging period or missing values: {stem}")
    return values, max(available), int(solar_step[1])


def _weather_day(day, root, rasterio):
    local = day.tz_convert(BERLIN)
    previous = local.tz_localize(None) - pd.Timedelta(days=1)
    run = previous.tz_localize("UTC")
    cutoff = (previous + pd.Timedelta(hours=11)).tz_localize(BERLIN).tz_convert("UTC")
    stop = (local.tz_localize(None) + pd.Timedelta(days=1)).tz_localize(BERLIN).tz_convert("UTC")
    timeline = pd.date_range(day, stop, freq="15min", inclusive="left")
    delivery_hours = (timeline - run) / pd.Timedelta(hours=1)
    offsets = range(int(delivery_hours.min() // 3) * 3, int(np.ceil(delivery_hours.max() / 3)) * 3 + 1, 3)
    temperatures, winds, solar, times = [], [], [], []
    with _session() as session, rasterio.Env(GRIB_NORMALIZE_UNITS="NO"):
        for hours in offsets:
            values, updated, solar_start = _weather_step(session, root, run, hours, rasterio)
            times.append(updated)
            temperatures.append(values["temperature"].mean() - 273.15)
            wind = np.hypot(values["wind_u"], values["wind_v"])
            winds.append(np.minimum(wind, 12).astype(float) ** 3)
            solar.append((solar_start, hours, float(values["solar"].mean())))
    available = max(times)
    if available > cutoff:
        raise ValueError(f"Latest original GFS field is available at {available.isoformat()}, after the forecast cutoff")

    irradiance = []
    for (prior_start, prior_stop, prior_average), (start, end, average) in zip(solar, solar[1:]):
        if start == prior_start and prior_stop - start == 3 and end - start == 6:
            average = 2 * average - prior_average
        elif start != end - 3:
            raise ValueError(f"Cannot derive adjacent three-hour radiation from GFS lead {end}")
        irradiance.append(max(0.0, average))
    winds = np.mean(winds, axis=1)
    return pd.DataFrame({
        DELIVERY: timeline, "gfs_temperature_c": np.interp(delivery_hours, offsets, temperatures),
        "gfs_wind_speed_cubed": np.interp(delivery_hours, offsets, winds),
        "gfs_shortwave_w_per_m2": np.asarray(irradiance)[np.floor((delivery_hours - offsets.start) / 3).astype(int)],
        "area": "DE-LU", "published_at_utc": available, "available_at_utc": available, "native_minutes": 180,
        "source_ref": f"{GFS}/gfs.{run:%Y%m%d}/00/atmos/", "revision_id": f"gfs-1p00-{run:%Y%m%d}00-{available.isoformat()}",
    })


def archive_gfs_weather(root, output, start, end, *, workers=4):
    """Export GFS weather features only when the exact underlying objects were eligible."""
    try:
        import rasterio
    except ImportError:
        raise ValueError('Install the GFS reader with pip install -e ".[weather]"') from None
    start, end = map(_quarter_hour, (start, end))
    if start >= end or workers < 1:
        raise ValueError("Provide a nonempty weather delivery range and at least one worker")
    local_days = pd.date_range(start.tz_convert(BERLIN).normalize(), end.tz_convert(BERLIN).normalize(), freq="D")
    days = local_days.tz_convert("UTC")
    days = days[days < end]
    root, output = Path(root), Path(output)
    frames, issues = [], []

    def fetch(day):
        try:
            return _weather_day(day, root, rasterio), None
        except (OSError, ValueError, KeyError, requests.RequestException) as error:
            return None, {"delivery_day": day.tz_convert(BERLIN).date().isoformat(), "issue": str(error)}

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for frame, issue in pool.map(fetch, days):
            if frame is not None:
                frames.append(frame)
            else:
                issues.append(issue)
    output.mkdir(parents=True, exist_ok=True)
    covered = 0
    if frames:
        weather = pd.concat(frames, ignore_index=True)
        weather = weather.loc[weather[DELIVERY].ge(start) & weather[DELIVERY].lt(end)]
        covered = len(weather)
        labels = [column for column in weather.columns if column.startswith("gfs_")]
        weather.melt(id_vars=[column for column in weather if column not in labels], value_vars=labels,
                     var_name="feature").to_csv(output / "features.csv", index=False)
    report = {"area": "DE-LU", "start": start.isoformat(), "end_exclusive": end.isoformat(),
              "covered_quarters": covered, "expected_quarters": int((end - start) // pd.Timedelta(minutes=15)),
              "sample_points_lon_lat": POINTS, "issues": issues}
    (output / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return report
