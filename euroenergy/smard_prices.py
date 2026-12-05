"""Import published DE-LU prices for holdout scoring."""

import hashlib
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from euroenergy.day_ahead import DELIVERY
from euroenergy.forecast_benchmark import ACTUAL


START = "Start date"
END = "End date"
PRICE_PREFIX = "Germany/Luxembourg [€/MWh]"
LOCAL_TIME_FORMAT = "%b %d, %Y %I:%M %p"


def import_smard_prices(source, output):
    """Convert an English 15-minute SMARD export to UTC market outcomes."""
    source, output = map(Path, (source, output))
    if source.resolve() == output.resolve():
        raise ValueError("The scoring CSV must be separate from the original SMARD file")
    raw = source.read_bytes()
    rows = pd.read_csv(
        BytesIO(raw), sep=";", encoding="utf-8-sig", dtype="string", na_values=["-"],
        usecols=lambda name: name in {START, END} or name.startswith(PRICE_PREFIX),
    )
    prices = [name for name in rows if name.startswith(PRICE_PREFIX)]
    if not {START, END}.issubset(rows) or len(prices) != 1 or rows.empty:
        raise ValueError("Expected an English SMARD export with start, end and one Germany/Luxembourg EUR/MWh column")
    local_start = pd.to_datetime(rows[START], format=LOCAL_TIME_FORMAT)
    local_end = pd.to_datetime(rows[END], format=LOCAL_TIME_FORMAT)
    if not (local_end - local_start).eq(pd.Timedelta(minutes=15)).all():
        raise ValueError("Expected 15-minute delivery intervals in the SMARD export")
    delivery = local_start.dt.tz_localize("Europe/Berlin", ambiguous="infer").dt.tz_convert("UTC")
    if delivery.duplicated().any() or not delivery.is_monotonic_increasing or not delivery.eq(delivery.dt.floor("15min")).all():
        raise ValueError("SMARD delivery starts must be unique, sorted quarter-hours in UTC")
    observed = rows[prices[0]].dropna()
    values = pd.to_numeric(observed)
    if values.empty or not np.isfinite(values.to_numpy(dtype=float)).all():
        raise ValueError("The SMARD export requires finite prices for scoring")
    outcomes = pd.DataFrame({
        "area": "DE-LU", DELIVERY: delivery.loc[observed.index], ACTUAL: values,
        "source_ref": f"Bundesnetzagentur | SMARD.de / {source.name}",
    })
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        staged = Path(temp) / output.name
        outcomes.to_csv(staged, index=False)
        staged.replace(output)
    return {
        "study": "smard_price_outcomes", "area": "DE-LU", "native_intervals": len(rows),
        "observed_price_intervals": len(outcomes), "missing_price_intervals": len(rows) - len(outcomes),
        "first_utc": outcomes[DELIVERY].iat[0].isoformat(), "last_utc": outcomes[DELIVERY].iat[-1].isoformat(),
        "source_sha256": hashlib.sha256(raw).hexdigest(),
    }
