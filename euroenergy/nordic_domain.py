"""Nordic market coupling for prespecified UTC weeks. See docs/nordic-domain.md."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from euroenergy.flow_based import FlowBasedConstraints
from euroenergy.nordic_archive import CLOCK, read, study_clock


# Table 1 of the Nordic publication handbook. Positive real position = export.
# The terminal on the sending side draws from the real zone (negative position).
REAL = ("DK1", "DK2", "FI", "NO1", "NO2", "NO3", "NO4", "NO5", "SE1", "SE2", "SE3", "SE4")
SWL = "SE3_SWL--SE4_SWL"
TERMINALS = {
    "DK1--DK2": ("DK1_SB", "DK2_SB"),
    "DK1--NO2": ("DK1_SK", "NO2_SK"),
    "DK1--SE3": ("DK1_KS", "SE3_KS"),
    "FI--SE3": ("FI_FS", "SE3_FS"),
    SWL: ("SE3_SWL", "SE4_SWL"),
    "DK1--NL": ("DK1_CO", None),
    "DE-LU--DK1": (None, "DK1_DE"),
    "DE-LU--DK2": (None, "DK2_KO"),
    "DE-LU--NO2": (None, "NO2_NK"),
    "NL--NO2": (None, "NO2_ND"),
    "EE--FI": (None, "FI_EL"),
    "PL--SE4": (None, "SE4_SP"),
    "LT--SE4": (None, "SE4_NB"),
    "DE-LU--SE4": (None, "SE4_BC"),
}
VIRTUAL = tuple(v for link in TERMINALS.values() for v in link if v)
COORDS = REAL + VIRTUAL
OUTSIDE = {"GB--NO2": "NO2_NSL", "DK1--GB": "DK1_VL"}
AC = (
    "DK2--SE4", "FI--NO4", "FI--SE1", "NO1--NO2", "NO1--NO3", "NO1--NO5", "NO1--SE3",
    "NO2--NO5", "NO3--NO4", "NO3--NO5", "NO3--SE2", "NO4--SE1", "NO4--SE2",
    "SE1--SE2", "SE2--SE3", "SE3--SE4",
)
BORDERS = AC + tuple(v.split("_")[0] + "--" + v for v in (*VIRTUAL, *OUTSIDE.values()))
# A free spanning tree represents any balanced injection in the synchronous AC group.
# These ten accounting variables are never scored as bilateral transfers.
TREE = ("DK2--SE4", "FI--SE1", "NO1--NO2", "NO1--NO3", "NO1--NO5", "NO1--SE3",
        "NO3--NO4", "SE1--SE2", "SE2--SE3", "SE3--SE4")
GUARD = 100_000.0  # numerical bound, reject any solution that reaches it
TOLERANCE = 1e-4  # MW, accommodates 5-decimal rounding in the published net positions


class NordicRoutes:
    """Map the 47-market replay to the 31 JAO coordinates without using auction outcomes."""

    def __init__(self, corridors):
        active = corridors.loc[corridors.origin.isin(REAL) | corridors.destination.isin(REAL)]
        expected = set(AC).union(TERMINALS, OUTSIDE) - {SWL}
        if (set(active.index) != expected or not corridors.index.is_unique or SWL in corridors.index
                or any(name != f"{row.origin}--{row.destination}" or row.fixed_trade != (name in OUTSIDE)
                       for name, row in active.iterrows())):
            raise ValueError("Unrecognised Nordic border, orientation or fixed trade")
        self.corridors = corridors[["origin", "destination"]].copy()
        self.corridors.loc[SWL] = ["SE3", "SE4"]
        p = pd.DataFrame(0., index=list(COORDS), columns=self.corridors.index)
        for name in (*AC, *TERMINALS):
            a, b = self.corridors.loc[name]
            for zone, terminal, sign in zip((a, b), TERMINALS.get(name, (None, None)), (1, -1), strict=True):
                if zone in REAL:
                    p.loc[zone, name] = sign
                if terminal:
                    p.loc[terminal, name] = -sign
        self.positions = p
        self.ac = self.corridors.index.isin(AC)
        self.tree = self.corridors.index.isin(TREE)
        self.terminals = self.corridors.index.isin(TERMINALS)
        self.internal = self.corridors.index.isin([k for k, ends in TERMINALS.items() if all(ends)])
        if np.linalg.matrix_rank(p.loc[list(REAL), list(TREE)]) != len(REAL) - 2:
            raise ValueError("Disconnected Nordic AC representation")

    def bounds(self, lower, upper, *, retain_external):
        lo, hi = np.r_[lower, -GUARD], np.r_[upper, GUARD]
        lo[self.ac], hi[self.ac] = 0., 0.
        free = self.tree | (self.internal if retain_external else self.terminals)
        lo[free], hi[free] = -GUARD, GUARD
        return lo, hi


@dataclass(frozen=True)
class BorderProjection:
    ptdf: np.ndarray
    offset: np.ndarray
    ids: tuple

    @property
    def available(self):
        return np.isfinite(self.offset)

    def project(self, positions):
        return self.ptdf @ positions + self.offset


def _batches(folder, kind, evidence, window):
    evidence[kind] = {}
    allowed = ("OK", "Ok")
    if window != "march" and kind in ("monitor", "outcome"):
        allowed += ("OUT", "Out")
    for receipt, rows in read(folder, kind, window=window):
        evidence[kind][receipt["parameters"]["FromUtc"]] = receipt["sha256"]
        grouped = {}
        for record in rows:
            grouped.setdefault(record["dateTimeUtc"], []).append(record)
        for stamp in sorted(grouped):
            block = grouped[stamp]
            if (len({r["mrId"] for r in block}) != len(block)
                    or any(not r["mrId"] or r["cneStatus"] not in allowed
                           or r["nonRedundant"] is not (kind == "domain")
                           or ("flowFb" in r) != (kind in ("positions", "outcome")) for r in block)):
                raise ValueError("Invalid Nordic constraint identity, status or product")
            yield pd.Timestamp(stamp), block


def _matrix(rows):
    keys = ["ptdf_" + name for name in COORDS]
    if any(sum(k.startswith("ptdf_") for k in r) != len(keys) for r in rows):
        raise ValueError("Unexpected Nordic coordinates")
    values = np.array([[r[k] for k in keys] for r in rows], dtype=float)
    if not np.isfinite(values).all():
        raise ValueError("Missing or non-finite shift factors")
    return values


def _vector(rows, field):
    values = np.array([r[field] for r in rows], dtype=float)
    if not np.isfinite(values).all():
        raise ValueError(f"Missing or non-finite {field}")
    return values


def _monitor(rows):
    directed = {r["biddingZoneFrom"] + "--" + r["biddingZoneTo"]: r for r in rows}
    forward, reverse = [], []
    for name in BORDERS:
        a, b = name.split("--")
        for key, group in ((name, forward), (b + "--" + a, reverse)):
            r = directed.get(key)
            if (not r or r["cnecName"] != "Border_CNEC_" + key.replace("--", "-")
                    or r["contName"] != "BASECASE"):
                raise ValueError("Missing or inconsistent Nordic border monitor")
            group.append(r)
    if len(rows) != 2 * len(BORDERS):
        raise ValueError("Ambiguous Nordic border monitor or spanning backup")
    # JAO marks some border monitors OUT, with no transfer factors in either
    # direction. This is a missing projection, never a zero-flow observation.
    def available(row):
        if row.get("cneStatus") not in ("OUT", "Out"):
            return True
        factors = {k: v for k, v in row.items() if k.startswith("ptdf_")}
        if (factors != {f"ptdf_{name}": None for name in COORDS} or row.get("flowFb") is not None
                or row.get("fall") != 0 or row.get("ram") != 0):
            raise ValueError("Unexpected data on invalid Nordic border monitor")
        return False

    active = np.array([available(row) for row in forward])
    if not active.any() or not np.array_equal(active, [available(row) for row in reverse]):
        raise ValueError("Missing or asymmetric Nordic border monitor status")
    a = [r for r, valid in zip(forward, active, strict=True) if valid]
    b = [r for r, valid in zip(reverse, active, strict=True) if valid]
    p, f = np.full((len(BORDERS), len(COORDS)), np.nan), np.full(len(BORDERS), np.nan)
    p[active], f[active] = _matrix(a), _vector(a, "fall")
    if not np.array_equal(-p[active], _matrix(b)) or not np.array_equal(-f[active], _vector(b, "fall")):
        raise ValueError("Inconsistent reverse monitoring coefficients")
    return BorderProjection(p, f, tuple(r["mrId"] for r in forward + reverse)), forward, reverse


def load_domain(folder, evidence, *, window="march"):
    clock = CLOCK if window == "march" else study_clock(window)
    domain, monitors = {}, {}
    for stamp, rows in _batches(folder, "domain", evidence, window):
        ids = [r["mrId"] for r in rows]
        margin = _vector(rows, "ram")
        if (margin < 0).any():
            raise ValueError("Unexpected negative Nordic margin")
        domain[stamp] = FlowBasedConstraints(pd.DataFrame(_matrix(rows), index=ids, columns=list(COORDS)),
                                             pd.Series(margin, index=ids))
    for stamp, rows in _batches(folder, "monitor", evidence, window):
        monitors[stamp] = _monitor(rows)[0]
    if list(domain) != list(clock) or list(monitors) != list(clock):
        raise ValueError("Expected complete Nordic delivery coverage")
    return domain, monitors


def check_published(folder, domain, monitors, evidence, *, window="march"):
    """After dispatch, verify PTDF signs, identity and margins against JAO clearing results."""
    clock = study_clock(window)
    positions, flows = {}, {}
    residual, excess = 0., -np.inf
    for stamp, rows in _batches(folder, "positions", evidence, window):
        by_name = {r["cnecName"]: r for r in rows}
        if len(rows) != len(COORDS) or set(by_name) != {"NetPosition_" + z for z in COORDS}:
            raise ValueError("Missing or repeated Nordic net position")
        ordered = [by_name["NetPosition_" + z] for z in COORDS]
        if not np.array_equal(_matrix(ordered), np.eye(len(COORDS))) or np.any(_vector(ordered, "fall")):
            raise ValueError("Invalid Nordic net position basis")
        p = positions[stamp] = _vector(ordered, "flowFb")
        block = domain[stamp]
        excess = max(excess, float(np.max(block.ptdf.to_numpy() @ p - block.ram_mw.to_numpy())))
    checked = 0
    for stamp, rows in _batches(folder, "outcome", evidence, window):
        reported, forward, reverse = _monitor(rows)
        model = monitors[stamp]
        if (reported.ids != model.ids or not np.array_equal(reported.ptdf, model.ptdf, equal_nan=True)
                or not np.array_equal(reported.offset, model.offset, equal_nan=True)):
            raise ValueError("Post-clearing Nordic coefficients differ from market inputs")
        active = model.available
        fitted = model.project(positions[stamp])[active]
        flows[stamp] = np.full(len(BORDERS), np.nan)
        flows[stamp][active] = _vector([r for r, ok in zip(forward, active, strict=True) if ok], "flowFb")
        backward = _vector([r for r, ok in zip(reverse, active, strict=True) if ok], "flowFb")
        checked += 2 * len(fitted)
        residual = max(residual, float(np.max(abs(fitted - flows[stamp][active]))),
                       float(np.max(abs(fitted + backward))))
    if (list(positions) != list(clock) or list(flows) != list(clock)
            or excess > TOLERANCE or residual > TOLERANCE):
        raise ValueError("JAO flow or margin validation failed")
    return (pd.DataFrame.from_dict(positions, orient="index", columns=list(COORDS)),
            pd.DataFrame.from_dict(flows, orient="index", columns=list(BORDERS)),
            {"max_flow_residual_mw": residual, "max_margin_excess_mw": excess,
             "checked_constraints": sum(len(block.ptdf) for block in domain.values()),
             "checked_directional_flows": checked})
