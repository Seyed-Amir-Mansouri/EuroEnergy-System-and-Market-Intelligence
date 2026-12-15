"""Receipt-checked Terna Download Center data for retrospective 2026 replays."""

import hashlib
import json
import warnings
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import numpy as np
import pandas as pd
import requests

from euroenergy.sources import PRICE_ZONES

SITE = "https://dati.terna.it/en/download-center"
SOURCE = "https://dati.terna.it/api/sitecore/dati/downloadcenter/records"
ANNUAL = {
    "GenerationPlants": ("Tipo capacità", "Potenza efficiente (MW)"),
    "ElectricityBySource": ("Tipo produzione", "Produzione (GWh)"),
}
MONTHLY = {
    "TotalLoad": ("Date", "Total Load [MW]", "Forecast Total Load [MW]", "Bidding Zone"),
    "MarketLoad": ("Date", "Market Load [MW]", "Forecast Market Load [MW]", "Bidding Zone"),
    "SchedInternalExchg": ("Date", "Flow", "Scheduled Internal Exchange"),
    "PhysInternalFlow": ("Date", "Flow", "Physical Internal Flow"),
    "SchedForeignExchg": ("Date", "Country", "Import", "Export", "Scheduled Foreign Exchange"),
    "PhysForeignFlow": ("Date", "Country", "Import", "Export", "Physical Foreign Flow"),
    "ActualGeneration": ("Date", "Actual Generation", "Primary Source"),
}
FOREIGN = {"Austria": "AT", "France": "FR", "Greece": "GR", "Slovenia": "SI", "Switzerland": "CH",
           "Montenegro": "ME", "Malta": "MT", "Corsica": "Corsica"}


MONTH_FOLDERS = {1: "january-2026", 3: "march-2026", 5: "may-2026", 6: "june-2026", 7: "july-2026", 8: "august-2026",
                 9: "september-2026", 10: "october-2026", 11: "november-2026"}


def _request(root, name, month=3):
    params = {"f": "xlsx", "filterDataset": name, "db": "dati", "pageSize": "120000"}
    if name in ANNUAL:
        params.update(filterYear="2024", orderByColumn="Anno", orderByDir="desc")
        folder = Path(root) / "annual-2024"
    elif name in MONTHLY:
        if month not in MONTH_FOLDERS:
            raise ValueError("Unsupported Terna delivery month")
        params.update(filterYear="2026", filterMonth=str(month))
        folder = Path(root) / MONTH_FOLDERS[month]
    else:
        raise ValueError(f"Unknown Terna dataset {name}")
    return folder / f"{name}.xlsx", folder / f"{name}.receipt.json", params


def acquire(root, month=3, *, datasets=None):
    """Keep prior downloads intact. Any missing receipt or failed response blocks use."""
    hashes = {}
    for name in datasets or (*ANNUAL, *MONTHLY):
        path, receipt, params = _request(root, name, month)
        if not path.exists() and not receipt.exists():
            path.parent.mkdir(exist_ok=True, parents=True)
            response = requests.get(SOURCE, params=params, headers={"Referer": SITE}, timeout=(10, 90),
                                    allow_redirects=False)
            response.raise_for_status()
            raw = response.content
            if response.status_code != 200 or not raw.startswith(b"PK") or response.url.partition("?")[0] != SOURCE:
                raise ValueError(f"Expected a direct Terna workbook download for {name}")
            record = dict(source=SOURCE, parameters=params, url=response.url, status=response.status_code,
                          retrieved_utc=datetime.now(timezone.utc).isoformat(), length=len(raw),
                          sha256=hashlib.sha256(raw).hexdigest())
            with path.open("xb") as handle:
                handle.write(raw)
            with receipt.open("x", encoding="utf-8") as handle:
                json.dump(record, handle, indent=2)
        _, hashes[name] = _workbook(root, name, month)
    return hashes


def acquire_independent(root, *, nordic=False):
    """Fetch each month independently and report access failures without erasing prior receipts."""
    records = {}
    months = (8, 10) if nordic else (6, 7, 11)
    for month in months:
        for name in MONTHLY:
            key = f"2026-{month:02d}/{name}"
            try:
                records[key] = acquire(root, month, datasets=[name])[name]
            except (requests.RequestException, OSError, ValueError) as error:
                status = getattr(getattr(error, "response", None), "status_code", None)
                records[key] = {"issue": f"HTTP {status}" if status else type(error).__name__}
    return records


def _workbook(root, name, month=3):
    path, receipt, params = _request(root, name, month)
    record = json.loads(receipt.read_bytes())
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    address = urlsplit(record["url"])
    retrieved = pd.Timestamp(record["retrieved_utc"])
    if (record["source"] != SOURCE or record["parameters"] != params or record["status"] != 200
            or record["length"] != len(raw) or record["sha256"] != digest or pd.isna(retrieved)
            or retrieved.tzinfo is None or retrieved.utcoffset().total_seconds() != 0
            or address._replace(query="").geturl() != SOURCE
            or sorted(parse_qsl(address.query, keep_blank_values=True)) != sorted(params.items())):
        raise ValueError(f"Unverified Terna workbook or receipt for {name}")
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Workbook contains no default style")
        frame = pd.read_excel(BytesIO(raw), sheet_name="Export", engine="openpyxl")
    if name in ANNUAL:
        kind, units = ANNUAL[name]
        expected = ("Anno", kind, "Regione", "Provincia", "Fonte", units)
    else:
        expected = MONTHLY[name]
    if (tuple(frame.columns) != expected or frame.empty
            or not str(frame.iloc[-1, 0]).startswith("Applied filters:") or frame.iloc[-1, 1:].notna().any()):
        raise ValueError(f"Unexpected Terna workbook layout for {name}")
    return frame.iloc[:-1].copy(), {"sha256": digest, "retrieved_utc": retrieved.isoformat(), "url": record["url"]}


def _months(timeline):
    if timeline.empty or timeline.tz is None or not timeline.equals(
            pd.date_range(timeline[0], timeline[-1], tz="UTC", freq="15min")):
        raise ValueError("Expected uninterrupted quarter-hour Terna study dates in UTC")
    local = timeline.tz_convert("Europe/Rome")
    months = list(local.month.unique())
    if set(local.year) != {2026} or not set(months).issubset(MONTH_FOLDERS):
        raise ValueError("Study falls outside the available 2026 Terna delivery months")
    return months


def _monthly_data(root, name, timeline):
    months = _months(timeline) if timeline is not None else [3]
    if months == [3]:
        return _workbook(root, name)
    frames, receipts = [], {}
    for month in months:
        frame, source = _workbook(root, name, month)
        dates = pd.to_datetime(frame.Date)
        if not (dates.dt.month.eq(month) & dates.dt.year.eq(2026)).all():
            raise ValueError(f"Terna {name} has dates outside the requested month")
        frames.append(frame)
        receipts[f"2026-{month:02d}"] = source
    return pd.concat(frames, ignore_index=True), {"monthly_sources": receipts}


def _quarters(frame, key, value, labels, timeline):
    local = pd.to_datetime(frame.Date)
    if local.dt.tz is None:
        aware = local.dt.tz_localize("Europe/Rome", ambiguous="NaT", nonexistent="raise")
        if aware.isna().any():
            raise ValueError(f"Unresolved Italian local delivery time for {value}. Require explicit UTC offsets.")
    else:
        aware = local
    frame["utc"] = aware.dt.tz_convert("UTC")
    wide = frame.pivot(index="utc", columns=key, values=value).sort_index()
    months = _months(timeline)
    expected = pd.date_range(f"2026-{months[0]:02d}-01", f"2026-{months[-1]+1:02d}-01",
                             tz="Europe/Rome", freq="15min", inclusive="left").tz_convert("UTC")
    if (not wide.index.equals(expected) or set(wide) != set(labels) or not np.isfinite(wide.to_numpy()).all()
            or timeline.empty or not timeline.isin(expected).all() or timeline.has_duplicates
            or not timeline.equals(pd.date_range(timeline[0], timeline[-1], freq="15min", tz="UTC"))):
        raise ValueError(f"Expected complete native Terna quarters and geography for {value}")
    return wide.loc[timeline].rename_axis(index=None, columns=None)


def demand(root, timeline, name="TotalLoad"):
    if name not in ("MarketLoad", "TotalLoad"):
        raise ValueError("Expected Terna market or total load")
    frame, source = _monthly_data(root, name, timeline)
    zones = {z.removeprefix("IT-"): z for z in PRICE_ZONES["IT"]}
    loads = _quarters(frame, "Bidding Zone", MONTHLY[name][1], {*zones, "Italy"}, timeline)
    total = loads.pop("Italy")
    if (loads.lt(0).any().any() or total.le(0).any()
            or not np.allclose(loads.sum(axis=1), total, rtol=0, atol=0.01)):
        raise ValueError("Terna zonal demand does not reconcile to national demand")
    return loads.rename(columns=zones), source


def _annual_shares(frame, spec, name):
    kind, units = ANNUAL[name]
    regions = {region: zone for zone, group in spec["regions"].items() for region in group}
    if (sum(map(len, spec["regions"].values())) != 20 or len(regions) != 20
            or set(regions.values()) != set(PRICE_ZONES["IT"])):
        raise ValueError("Expected 20 distinct regions across seven Italian market zones")
    data = frame.rename(columns={kind: "basis", units: "value"}).copy()
    data["Regione"] = data.Regione.replace({"Valle d'Aosta": "Valle D'Aosta"})
    data["Fonte"] = data.Fonte.str.lower()
    if (not data.Anno.eq(2024).all() or data.isna().any().any() or data.duplicated().any()
            or not np.isfinite(data.value).all() or data.value.lt(0).any()
            or set(data.basis) != {"Netta", "Lorda"}):
        raise ValueError("Invalid Terna 2024 statistics")
    keys = ["Regione", "Provincia", "Fonte"]
    net = data.loc[data.basis.eq("Netta")]
    counts = net.groupby(keys).size()
    expected = {"accumulo stand alone": 24, "eolico": 93, "fotovoltaico": 107,
                "geotermoelettrico": 3, "idrico": 101, "termoelettrico": 122}
    # The portal has two distinct thermal components in 15 provinces in both tables.
    # Preserve both, but reject repeated values and unexpected key multiplicities.
    if (not counts.equals(data.loc[data.basis.eq("Lorda")].groupby(keys).size())
            or net.groupby("Fonte").size().to_dict() != expected or set(net.Regione) != set(regions)
            or net.Provincia.nunique() != 107 or net.groupby("Provincia").Regione.nunique().max() != 1
            or len(counts[counts.gt(1)]) != 15 or counts.max() != 2
            or set(counts[counts.gt(1)].index.get_level_values("Fonte")) != {"termoelettrico"}):
        raise ValueError("Incomplete or unexpected Terna province and technology inventory")
    table = net.groupby([net.Regione.map(regions), "Fonte"]).value.sum().unstack(fill_value=0)
    if table.sum().le(0).any():
        raise ValueError("Empty Terna source category")
    return table.div(table.sum()), table


def allocation(root, spec, name):
    frame, source = _workbook(root, name)
    shares, totals = _annual_shares(frame, spec, name)
    return shares, {**source, "net_unit": ANNUAL[name][1], "net_by_zone": totals.to_dict(),
                    "multiple_thermal_rows_provinces": 15}


def _foreign(frame, name, timeline):
    signed = MONTHLY[name][-1]
    if (frame[["Import", "Export"]].lt(0).any().any()
            or not np.allclose(frame.Import - frame.Export, frame[signed], rtol=0, atol=0.01)):
        raise ValueError("Terna import/export sign mismatch")
    return -_quarters(frame, "Country", signed, FOREIGN, timeline).rename(columns=FOREIGN)


def _production(frame, timeline):
    fuels = {"Hydro", "Geothermal", "Photovoltaic", "Wind", "Thermal", "Self-consumption"}
    return _quarters(frame, "Primary Source", "Actual Generation", fuels, timeline)


def _generation_scale(load, net_exports, generation):
    if not load.index.equals(net_exports.index) or not load.index.equals(generation.index):
        raise ValueError("Generation scale requires aligned calibration data")
    required = load + net_exports
    errors = {label: float((generation * factor - required).abs().mean())
              for label, factor in (("MW", 1), ("GW", 1000), ("GWh_per_quarter", 4000))}
    if (not np.isfinite(list(errors.values())).all() or required.mean() <= 0
            or errors["GW"] >= min(errors["MW"], errors["GWh_per_quarter"], 0.1 * required.mean())):
        raise ValueError("The March calibration balance does not support average GW for Terna generation")
    return errors


def generation_check(root):
    """Test unit alternatives only in the calibration week. No internal cuts are read."""
    timeline = pd.date_range("2026-03-16", "2026-03-23", freq="15min", inclusive="left", tz="UTC")
    load, load_receipt = demand(root, timeline)
    frame, export_receipt = _workbook(root, "PhysForeignFlow")
    # Physical components and net flow can differ. Independently test both
    # interpretations, reporting discrepancies instead of editing the source.
    reported = _quarters(frame, "Country", "Physical Foreign Flow", FOREIGN, timeline)
    imports = _quarters(frame, "Country", "Import", FOREIGN, timeline)
    exports = _quarters(frame, "Country", "Export", FOREIGN, timeline)
    if imports.lt(0).any().any() or exports.lt(0).any().any():
        raise ValueError("Negative Terna physical import or export magnitude")
    discrepancy = (reported - (imports - exports)).abs()
    frame, generation_receipt = _workbook(root, "ActualGeneration")
    output = _production(frame, timeline)
    return {
        "schema_version": 1, "start": timeline[0].isoformat(), "quarters": len(timeline),
        "mean_absolute_balance_error_mw": _generation_scale(load.sum(axis=1), -reported.sum(axis=1), output.sum(axis=1)),
        "using_import_export_components_mw": _generation_scale(
            load.sum(axis=1), (exports - imports).sum(axis=1), output.sum(axis=1)),
        "inconsistent_foreign_flow_rows": int(discrepancy.gt(0.01).to_numpy().sum()),
        "maximum_component_disagreement_mw": float(discrepancy.max().max()),
        "generation_unit": "GW inferred, validation only",
        "input_sha256": {"TotalLoad": load_receipt["sha256"], "PhysForeignFlow": export_receipt["sha256"],
                         "ActualGeneration": generation_receipt["sha256"]},
    }


def comparison_data(root, pairs, timeline):
    """These series are only required for scoring after market clearing."""
    sources, tables = {}, {}
    labels = {a[3:] + " -> " + b[3:]: (a, b) for a, b in pairs}
    for name in ("SchedInternalExchg", "PhysInternalFlow", "SchedForeignExchg", "ActualGeneration"):
        frame, sources[name] = _monthly_data(root, name, timeline)
        if name == "ActualGeneration":
            generation = _production(frame, timeline)
            # The March export omits the unit. Treat values as average GW based on
            # the preceding week's load and import balance, not GWh per quarter.
            tables[name] = generation * 1000
        elif name == "SchedForeignExchg":
            tables[name] = _foreign(frame, name, timeline)
        else:
            tables[name] = _quarters(frame, "Flow", MONTHLY[name][-1], labels, timeline).rename(columns=labels)
    return tables, sources
