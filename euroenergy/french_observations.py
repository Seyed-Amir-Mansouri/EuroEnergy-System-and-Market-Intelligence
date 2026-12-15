"""Preserve native RTE half-hours and separate historical calibration from evaluation."""

import json

import numpy as np
import pandas as pd

from euroenergy.french_archive import SERIES, verify
from euroenergy.french_geography import REGIONS
from euroenergy.source_contract import RTE_FIELDS, source, summarize
from euroenergy.sources import _sha256


BEGIN = pd.Timestamp("2026-03-16T00:00Z")
START = pd.Timestamp("2026-03-23T00:00Z")
END = pd.Timestamp("2026-03-30T00:00Z")
CLOCK = pd.date_range(BEGIN, END, freq="30min", inclusive="left")
CHANGE = pd.date_range("2026-03-29T01:00Z", periods=2, freq="30min")
BALANCE = "ech_physiques"
LOAD = "consommation"
BATTERY = ["stockage_batterie", "destockage_batterie"]


def _clock(rows):
    # Check the two independent local fields against the offset-aware timestamp.
    if not rows.date_heure.str.endswith("+00:00").all() or set(rows.code_insee_region) != set(REGIONS):
        raise ValueError("Unexpected time zone or RTE geography")
    dates = pd.to_datetime(rows.date_heure, utc=True)
    time = dates.dt.tz_convert("Europe/Paris")
    local = rows.date + " " + rows.heure
    valid = local.eq(time.dt.strftime("%Y-%m-%d %H:%M"))
    if (not dates.isin(CLOCK).all() or not rows.nature.eq("Données consolidées").all()
            or rows.groupby("code_insee_region").libelle_region.nunique().ne(1).any()):
        raise ValueError("Unexpected RTE dates, revision class or names")
    frame = rows.assign(utc=dates).set_index(["utc", "code_insee_region"])
    good, rejected = frame.loc[valid.to_numpy()].sort_index(), frame.loc[~valid.to_numpy()].sort_index()
    expected = pd.MultiIndex.from_product([CLOCK, REGIONS])
    if not good.index.is_unique or not good.index.equals(expected):
        raise ValueError("Incomplete or duplicated native RTE panel")
    if len(rejected):
        # Compare as wall time. Subtracting elapsed time in Paris would skip the missing hour.
        wall = rejected.index.get_level_values("utc").tz_localize(None) + pd.Timedelta(hours=1)
        if (not rejected.index.is_unique or not rejected.index.isin(pd.MultiIndex.from_product([CHANGE, REGIONS])).all()
                or not (rejected.date + " " + rejected.heure).eq(wall.strftime("%Y-%m-%d %H:%M")).all()):
            raise ValueError("Unexplained RTE clock disagreement")
    return good, rejected


def _values(frame):
    values = frame[[*RTE_FIELDS, *BATTERY]].apply(pd.to_numeric, errors="raise")
    generation = set(RTE_FIELDS) - {LOAD, BALANCE, "pompage"}
    if (not np.isfinite(values.values).all() or values[LOAD].le(0).any()
            or values[sorted(generation)].lt(0).any().any() or values.pompage.gt(0).any()
            or values[BATTERY].ne(0).any().any()):
        raise ValueError("Check regional sign, unit, missing values or storage treatment")
    return values[list(RTE_FIELDS)]


def read(folder):
    archive = verify(folder)
    path = folder / "regional.csv"
    raw = pd.read_csv(path, sep=";", encoding="utf-8-sig", dtype=str, keep_default_na=False)
    valid, excluded = _clock(raw)
    values, other = _values(valid), _values(excluded)
    error = values.drop(columns=LOAD).sum(axis=1) - values[LOAD]
    # Consolidated regional figures include modeled components. Never silently force closure.
    differences = (values.loc[other.index] - other).abs()
    stats = {
        "raw_rows": len(raw), "verified_rows": len(values), "excluded_nonexistent_local_times": len(other),
        "disagreeing_region_times": int(differences.gt(0).any(axis=1).sum()),
        "excluded_utc": [t.isoformat() for t in other.index.get_level_values(0).unique()],
        "max_load_delta_mw": float(differences[LOAD].max()) if len(other) else 0.,
        "max_national_load_delta_mw": (float((values.loc[other.index] - other)[LOAD].groupby(level=0).sum().abs().max())
                                       if len(other) else 0.),
        "balance_abs_max_mw": float(error.abs().max()), "balance_mae_mw": float(error.abs().mean()),
        "balance_abs_gt_5mw": int(error.abs().gt(5).sum()),
    }
    meta = json.loads((folder / "rte.json").read_bytes())["metas"]["default"]
    receipt = _sha256(folder / "receipt.json")
    records = []
    for first, last in ((BEGIN, START), (START, END)):
        for region in REGIONS:
            for field in RTE_FIELDS:
                usage = "validation_only" if first == START or field == BALANCE else "historical_reconstruction"
                records.append(source(
                    "rte_" + field, SERIES, usage, ["FR"], archive[path.name]["sha256"], meta["license"],
                    insee_region=region, series_id=region + "/" + field, receipt_sha256=receipt,
                    native_minutes=30, delivery_start_utc=first.isoformat(), delivery_end_exclusive_utc=last.isoformat(),
                    available_at_utc=archive[path.name]["retrieved_utc"], availability_basis="retrospective_capture",
                    provider_processed_utc=meta["data_processed"], provider_modified_utc=meta["modified"],
                    source_url=archive[path.name]["url"], revision_status="consolidated",
                ))
    return values, records, {**stats, **summarize(records)}
