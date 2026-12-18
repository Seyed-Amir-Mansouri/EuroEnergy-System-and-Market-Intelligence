"""Simultaneous import bounds for native G04 quarters with shortages."""

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import maximum_flow

from scripts.hydro_ledger import STEP, TOL, check, require


def transport_gap(injection, edges, lower, upper):
    """Minimum optimistic unmet MW with and without directed corridor capacities.

    The nearest point to zero in each signed corridor interval is compulsory.
    Remaining arcs allow deviations in each direction. Give surplus areas a
    source and deficit areas a sink. Rounding enlarges the feasible set.
    """
    n = len(injection)
    a, b = edges
    require(len(a) == len(b) == len(lower) == len(upper) and (lower <= upper).all()
            and np.isfinite(injection).all() and np.isfinite(lower).all() and np.isfinite(upper).all(),
            "Invalid transfer bounds")
    forced = np.clip(np.zeros(len(a)), lower, upper)
    net = injection + np.bincount(b, forced, n) - np.bincount(a, forced, n)
    source, sink = n, n+1
    spare = np.flatnonzero(net > 0)
    need = np.flatnonzero(net < 0)
    deficit = np.floor(-net[need]*1000).astype(np.int64)
    supply = np.ceil(net[spare]*1000).astype(np.int64)
    free = max(0, int(deficit.sum())-int(supply.sum()))
    if not deficit.size or not spare.size:
        return free/1000., free/1000.
    rows = np.r_[a, b, np.full(len(spare), source), need]
    cols = np.r_[b, a, spare, np.full(len(need), sink)]
    capacities = np.r_[np.ceil(1000*(upper-forced)), np.ceil(1000*(forced-lower)), supply, deficit]
    graph = csr_matrix((capacities.astype(np.int64), (rows, cols)), shape=(n+2, n+2))
    require(graph.data.min() >= 0 and graph.data.max() <= np.iinfo(np.int32).max
            and min(supply.sum(), deficit.sum()) <= np.iinfo(np.int32).max, "Flow capacity overflow")
    delivered = int(maximum_flow(graph, source, sink).flow_value)
    require(0 <= delivered <= min(deficit.sum(), supply.sum()), "Invalid transport solution")
    return free/1000., (int(deficit.sum())-delivered)/1000.


def simultaneous(book, q):
    """Relax hourly coupling and offer budgets. Neither bound identifies actual missing capacity."""
    lost = q["unserved"].sum(axis=1)
    needed = np.flatnonzero(lost > TOL)
    result = np.zeros((len(lost), 4))
    if not len(needed):
        return result
    power = q["discharge_limit_mw"]
    opening = np.vstack((q["initial_mwh"], q["energy"][:-1]))
    usable = np.minimum(power, np.maximum(0., opening + STEP*q["inflow_mw"] - q["minimum_energy_mwh"])
                        * book.discharge_efficiency/STEP)
    base = (book.offers @ q["available"].T).T - q["demand"]
    edges = (book.sending.tocsc().indices, book.receiving.tocsc().indices)
    for position, discharge in ((0, power), (2, usable)):
        margin = base + (book.sites @ discharge.T).T
        for i in needed:
            result[i, position:position+2] = transport_gap(margin[i], edges, q["lower"][i], q["upper"][i])
    check("simultaneous shortage bound", result[:, 3]-lost, result[:, 1]-result[:, 3],
          result[:, 0]-result[:, 2], result[:, 2]-result[:, 3])
    return result
