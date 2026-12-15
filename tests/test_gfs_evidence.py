import hashlib
import json
from contextlib import nullcontext
from types import SimpleNamespace

import pandas as pd
import pytest

from euroenergy.gfs_archive import GFS, _slice_archive, _validate_receipt, _weather_step


RUN = pd.Timestamp("2026-03-22T00:00Z")
URL = f"{GFS}/gfs.20260322/00/atmos/gfs.t00z.pgrb2.1p00.f021"


def receipt():
    fields = {}
    for i, name in enumerate(("wind_u", "wind_v", "temperature", "solar")):
        digest = hashlib.sha256(name.encode()).hexdigest()
        fields[name] = {
            "file": f"{name}-{digest}.grib2", "sha256": digest, "byte_range": [50*i, 50*i + len(name) - 1],
            "available_at_utc": "2026-03-22T04:31Z", "etag": "same",
            "forecast_step": "18-21 hour ave fcst" if name == "solar" else "21 hour fcst",
        }
    return {"url": URL, "index_sha256": "a" * 64, "fields": fields}


def test_offline_step_checks_the_requested_object_and_never_fetches(tmp_path):
    with pytest.raises(FileNotFoundError, match="Missing archived"):
        _slice_archive(None, URL, tmp_path, RUN, 21)
    (tmp_path / "receipt.json").write_text(json.dumps(receipt()))
    assert _slice_archive(None, URL, tmp_path, RUN, 21) == (receipt(), 18)
    with pytest.raises(ValueError, match="source"):
        _slice_archive(None, URL.replace("f021", "f024"), tmp_path, RUN, 24)


@pytest.mark.parametrize("change", [
    {"etag": None}, {"etag": "other"}, {"file": "../other.grib2"}, {"byte_range": [49, 51]},
    {"available_at_utc": "2026-03-21T23:59Z"}, {"available_at_utc": "2026-03-22T05:30Z"},
    {"forecast_step": "24 hour fcst"}, {"available_at_utc": "2026-03-22T04:31"},
])
def test_invalid_cached_slice(change):
    obj = receipt()
    obj["fields"]["wind_u"].update(change)
    with pytest.raises(ValueError):
        _validate_receipt(obj, URL, RUN, 21)


@pytest.mark.parametrize("change", [
    {"GRIB_ELEMENT": "VGRD"}, {"GRIB_SHORT_NAME": "10-HTGL"}, {"GRIB_FORECAST_SECONDS": "72000"},
])
def test_correct_digest_and_units_do_not_prove_wind_identity(tmp_path, change):
    folder = tmp_path / "20260322/f021"
    folder.mkdir(parents=True)
    obj = receipt()
    (folder / "receipt.json").write_text(json.dumps(obj))
    (folder / obj["fields"]["wind_u"]["file"]).write_bytes(b"wind_u")
    tags = {"GRIB_REF_TIME": RUN.timestamp(), "GRIB_VALID_TIME": RUN.timestamp() + 21 * 3600,
            "GRIB_UNIT": "[m/s]", "GRIB_ELEMENT": "UGRD", "GRIB_SHORT_NAME": "100-HTGL",
            "GRIB_FORECAST_SECONDS": "75600", **change}
    dataset = SimpleNamespace(tags=lambda i: tags, count=1, shape=(181, 360), res=(1.0, 1.0))
    reader = SimpleNamespace(open=lambda: nullcontext(dataset))
    rasterio = SimpleNamespace(io=SimpleNamespace(MemoryFile=lambda raw: nullcontext(reader)))
    with pytest.raises(ValueError, match="Wrong GRIB field"):
        _weather_step(None, tmp_path, RUN, 21, rasterio)
