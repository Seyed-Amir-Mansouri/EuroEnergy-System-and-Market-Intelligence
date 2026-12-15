"""Read the pinned A44 and A31 captures offline for the two independent historical weeks."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pandas as pd

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.entsoe_schedule import API_URL, STEP
from euroenergy.independent_prices import _periods, _requests
from euroenergy.italian_market import _bounds, internal_pairs
from euroenergy.sources import PRICE_ZONES
from euroenergy.validation_plan import PLAN_SHA256, read_plan


PLAN = Path("data/independent-replay-2026.json")
INVENTORY = Path("docs/benchmarks/independent-replay-entsoe-archives-2026.json")
INVENTORY_SHA = "f6fa8ba86ea9644021c5a6fa4a01abc24b59d51a227a7f81417530c64cae756b"
SOURCE_ID = "ENTSO-E Web API A44"
RIGHTS = "ENTSO-E Web API. Review provider terms before reuse."
FOLDERS = {"prices": "independent-prices-2026", "italian-capacity": "implicit-web-2026"}


def _inventory(path):
    raw = Path(path).read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != INVENTORY_SHA:
        raise ValueError("Unexpected independent archive inventory")
    return json.loads(raw)["independent_windows"]


def _select_window(plan, timeline, start):
    for name, window in plan["windows"].items():
        if window["role"] != "independent" or pd.Timestamp(window["start"]) != start:
            continue
        required = pd.date_range(window["calibration_start"], window["end_exclusive"], freq=STEP, inclusive="left")
        if timeline.equals(required):
            return name
    names = " or ".join(k.title() for k, w in plan["windows"].items() if w["role"] == "independent")
    raise ValueError(f"Independent inputs require the exact {names} calibration and replay weeks")


def _block(period, curve, field, *, minutes=15):
    start, end = [pd.Timestamp(period.findtext(f"{{*}}timeInterval/{{*}}{k}")) for k in ("start", "end")]
    step = pd.Timedelta(minutes=minutes)
    if (minutes not in (15, 30, 60) or curve not in ("A01", "A03")
            or period.findtext("{*}resolution") != f"PT{minutes}M"
            or start.tzinfo is None or end.tzinfo is None or start >= end or end-start > pd.Timedelta(days=16)
            or start.floor(step) != start or end.floor(step) != end):
        raise ValueError("Invalid curve or native delivery clock")
    index = pd.date_range(start, end, freq=step, inclusive="left").tz_convert("UTC")
    points = {}
    for point in period.findall("{*}Point"):
        if len(point.findall("{*}position")) != 1 or len(point.findall(f"{{*}}{field}")) != 1:
            raise ValueError("Missing or repeated native position or value")
        slot = int(point.findtext("{*}position")) - 1
        value = float(point.findtext(f"{{*}}{field}"))
        if slot in points or not 0 <= slot < len(index) or not np.isfinite(value):
            raise ValueError("Duplicate position, out-of-range slot or nonfinite observation")
        if field == "quantity" and value < 0:
            raise ValueError("Negative offered capacity")
        points[slot] = value
    if 0 not in points or (curve == "A01" and len(points) != len(index)):
        raise ValueError("Incomplete fixed block or missing initial variable block")
    # Variable blocks hold until the next point inside this period only.
    values = pd.Series(points).sort_index().reindex(range(len(index)), method="ffill" if curve == "A03" else None)
    return pd.Series(values.to_numpy(), index=index)


def _document(directory, window, key, query, expected, timeline, *, plan_sha256=PLAN_SHA256):
    path = directory / f"{window}-{key}.xml"
    raw, receipt_bytes = path.read_bytes(), path.with_suffix(".json").read_bytes()
    receipt = json.loads(receipt_bytes)
    if (hashlib.sha256(raw).hexdigest() != expected or receipt["sha256"] != expected
            or receipt["request"] != query or receipt["window"] != window or receipt["zone"] != key
            or receipt["http_status"] != 200 or "issue" in receipt or receipt["source"] != API_URL
            or receipt["plan_sha256"] != plan_sha256):
        raise ValueError(f"{window} {key} source, receipt or delivery request changed")
    meta = _periods(raw, key, query)
    retrieved = pd.Timestamp(receipt["retrieved_utc"])
    if (meta != receipt["metadata"] or retrieved.tzinfo is None or retrieved.utcoffset() != pd.Timedelta(0)
            or pd.Timestamp(meta["created_utc"]) > retrieved or meta["period_quarters"] != len(timeline)):
        raise ValueError(f"{window} {key} inconsistent metadata or capture time")
    field = "price.amount" if query["documentType"] == "A44" else "quantity"
    spans = []
    for series in ElementTree.fromstring(raw).findall("{*}TimeSeries"):
        sequence = series.findtext("{*}classificationSequence_AttributeInstanceComponent.position") or "unnumbered"
        if sequence != meta["sequence"]:
            continue
        for period in series.findall("{*}Period"):
            spans.append(_block(period, series.findtext("{*}curveType"), field))
    values = pd.concat(spans, verify_integrity=True).sort_index().reindex(timeline)
    if not np.isfinite(values).all():
        raise ValueError(f"{window} {key} incomplete quarter-hour data")
    return values, {
        **meta, "sha256": expected, "retrieved_utc": retrieved.isoformat(),
        "receipt_sha256": hashlib.sha256(receipt_bytes).hexdigest(),
        "in_domain": query["in_Domain"], "out_domain": query["out_Domain"],
    }


@dataclass(frozen=True)
class IndependentPanel:
    window: str
    start: pd.Timestamp
    prices: pd.DataFrame
    capacities: pd.DataFrame
    documents: dict
    inventory_sha256: str = INVENTORY_SHA
    plan_sha256: str = PLAN_SHA256

    def price_series(self, *, calibration):
        prices = self.prices.loc[self.prices.index < self.start] if calibration else self.prices
        return {zone: (prices[zone].copy(), 15, RIGHTS) for zone in prices}

    def limits(self, study, spec):
        if not study.equals(self.prices.index[self.prices.index >= self.start]):
            raise ValueError("Unmatched Italian delivery window")
        bounds = _bounds(self.capacities.loc[study], internal_pairs(spec))
        return bounds, {
            "source": "ENTSO-E Web API A31", "unit": "MW", "native_minutes": 15, "window": self.window,
            "inventory_sha256": self.inventory_sha256, "directions": self.documents["italian-capacity"],
            "commercial_legs": 8, "sacoi": "Minimum directional offer across IT-SACODC",
        }

    def observations(self, coverage):
        mapped = coverage.copy()
        represented = set()
        for i, row in mapped.iterrows():
            if row.market_status != "modelled":
                continue
            candidates = ("DE-LU",) if row.country == "LU" else PRICE_ZONES.get(row.country, (row.country,))
            if row.model_market_area in candidates:
                candidates = (row.model_market_area,)
            included = [z for z in candidates if z in self.prices]
            mapped.at[i, "price_series"] = "|".join(included)
            represented.update(included)
        if represented != set(self.prices):
            raise ValueError(f"Unrepresented independent zones {sorted(set(self.prices) - represented)}")
        clock = self.prices.index
        evidence = {
            "schema_version": 2, "source_id": SOURCE_ID, "source_sha256": self.inventory_sha256, "window": self.window,
            "plan_sha256": self.plan_sha256, "role": "retrospective_validation_only", "reuse": RIGHTS,
            "start_utc": clock[0].isoformat(), "end_exclusive_utc": (clock[-1]+STEP).isoformat(),
            "unit": "EUR/MWh", "first_publication_verified": False, "complete_revision_history": False, "zones": {},
        }
        frames = []
        for zone in self.prices:
            meta = self.documents["prices"][zone]
            code = BIDDING_ZONE_EIC[zone]
            frames.append(pd.DataFrame({
                "utc_start": clock, "utc_end": clock + STEP, "area": zone, "bidding_zone_eic": code,
                "native_minutes": 15, "unit": "EUR/MWh", "value": self.prices[zone].to_numpy(),
                "document_created_utc": meta["created_utc"], "source_instance_id": meta["document_id"],
                "revision": meta["revision"], "sequence": meta["sequence"], "source_sha256": meta["sha256"],
            }))
            evidence["zones"][zone] = {**meta, "eic": code, "native_minutes": 15, "native_intervals": len(clock)}
        return self.price_series(calibration=False), mapped, pd.concat(frames, ignore_index=True), evidence


def load_panel(root, timeline, start, *, plan_path=PLAN, inventory_path=INVENTORY):
    plan = read_plan(plan_path)
    name = _select_window(plan, timeline, start)
    inventory = _inventory(inventory_path)[name]
    matrices, documents = {}, {}
    for kind, subfolder in FOLDERS.items():
        directory = Path(root) / "raw/entsoe" / subfolder / "capture-01"
        pinned = inventory[kind]["original_document_sha256"]
        columns, documents[kind] = {}, {}
        for window, key, query in _requests(plan, kind):
            if window != name:
                continue
            values, meta = _document(directory, name, key, query, pinned[key], timeline)
            documents[kind][key] = meta
            columns[key if kind == "prices" else tuple(key.split("-to-"))] = values
        if set(documents[kind]) != set(pinned) or len(columns) != len(pinned):
            raise ValueError(f"Incomplete or duplicated {kind} inputs")
        matrices[kind] = pd.DataFrame(columns, index=timeline)
    return IndependentPanel(name, start, matrices["prices"], matrices["italian-capacity"], documents)


def select_panel(timeline, start):
    """Resolve a complete frozen timeline before opening any observation files."""
    from euroenergy.nordic_plan import read_nordic_plan

    nordic = read_nordic_plan()
    if any(pd.Timestamp(w["start"]) == start for w in nordic["windows"].values()):
        from euroenergy.nordic_panel import load_nordic_panel

        return _select_window(nordic, timeline, start), load_nordic_panel
    from euroenergy import routing_plan

    routing = routing_plan.read_routing_plan()
    if any(pd.Timestamp(w["start"]) == start for w in routing["windows"].values()):
        return _select_window(routing, timeline, start), routing_plan.load_routing_panel
    if start == pd.Timestamp("2026-05-18T00:00Z"):
        from euroenergy.italian_validation_plan import may_inputs

        plan, loader, _ = may_inputs()
        return _select_window(plan, timeline, start), loader
    if start in (pd.Timestamp("2026-01-19T00:00Z"), pd.Timestamp("2026-07-20T00:00Z")):
        from euroenergy.external_validation_plan import external_inputs

        plan, loader, _ = external_inputs()
        return _select_window(plan, timeline, start), loader
    return _select_window(read_plan(PLAN), timeline, start), load_panel


def recheck_panel(root, replay_dir, summary):
    """Rebuild the observation export from the original documents before using it as a benchmark."""
    first, start, end = [pd.Timestamp(summary[k]) for k in ("calibration_start", "start", "end_exclusive")]
    timeline = pd.date_range(first, end, freq=STEP, inclusive="left")
    _, loader = select_panel(timeline, start)
    panel = loader(root, timeline, start)
    if panel.window == "november":
        from euroenergy.danish_replay import november_denmark
        from euroenergy.sources import market_folder

        archive = market_folder(root, first.strftime("%Y-%m-%dT%H:%MZ"), end.strftime("%Y-%m-%dT%H:%MZ"))
        _, replacement = november_denmark(root, archive, timeline)
        if replacement != summary.get("danish_replacement"):
            raise ValueError("Danish load or generation archive changed since clearing")
    elif "danish_replacement" in summary:
        raise ValueError("Unexpected Danish replacement outside November")
    coverage = pd.read_csv(replay_dir / "coverage.csv")
    history, mapped, native, evidence = panel.observations(coverage)
    if not mapped.price_series.fillna("").equals(coverage.price_series.fillna("")):
        raise ValueError("Independent coverage mapping changed")
    exported = (replay_dir / "native_prices.csv").read_bytes()
    evidence["native_prices_sha256"] = hashlib.sha256(exported).hexdigest()
    if (evidence != summary["price_panel"] or
            native.to_csv(index=False, lineterminator="\n").encode() != exported.replace(b"\r\n", b"\n")):
        raise ValueError("Independent price panel differs from the original Web API capture")
    for split in [summary.get("zonal_reconstruction", {}), *summary.get("additional_zonal_reconstructions", [])]:
        if split.get("registry", {}).get("country") == "IT":
            (lo, hi), source = panel.limits(timeline[timeline >= start], split["registry"])
            if source != split["limits"]:
                raise ValueError("Independent capacity receipt mismatch")
            bounds = pd.read_csv(replay_dir / "border_exchanges.csv", parse_dates=["utc_start"])
            for col, expected in (("lower_mw", -lo), ("upper_mw", hi)):
                archive = bounds.pivot(index="utc_start", columns="border", values=col)
                if (not archive.index.equals(expected.index) or not set(expected).issubset(archive)
                        or not np.allclose(archive[expected.columns], expected, atol=1e-6, rtol=0)):
                    raise ValueError("Solved Italian trade bounds differ from the A31 capture")
    return history
