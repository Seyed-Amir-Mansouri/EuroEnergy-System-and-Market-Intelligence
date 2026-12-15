import json

import numpy as np
import pandas as pd
import pytest

from euroenergy.clearing import Market
from euroenergy.external_trade import BORDERS, national, perimeter
from euroenergy.external_trade_replay import CASES, allocate
from euroenergy.external_trade_sources import captures, commercial_requests, metadata, requests
from euroenergy.external_trade_verify import native_values, shortages
from euroenergy.nordic_archive import CLOCK


def market():
    offers = pd.DataFrame({"area": ["XK", "ME"], "price": [50., 70.]}, index=["x", "m"])
    borders = pd.DataFrame({"origin": ["XK"], "destination": ["ME"]}, index=["XK--ME"])
    return Market(["XK", "ME"], offers, borders)


def test_ingress_and_egress_change_neither_demand_nor_generation_limits():
    solver = market()
    args = ([100., 50.], [80., 70.], [0.], [0.])
    original = solver.clear(*args)
    assert original.areas.at["XK", "unserved_mw"] == 20.
    assert "external_net_import_mw" not in original.areas
    trade = pd.Series({"XK": 50., "ME": -40.})
    result = solver.clear(*args, external_net_import_mw=trade)
    assert result.dispatch.tolist() == [50., 70.]
    assert result.areas.demand_mw.tolist() == [100., 50.]
    assert result.areas.external_net_import_mw.equals(trade)
    assert result.areas.unserved_mw.tolist() == [0., 20.]
    assert result.areas.balance_residual_mw.abs().max() < 1e-6
    for invalid in [trade[::-1], trade.iloc[:1], trade*float("nan"), np.array([3., 1.])]:
        with pytest.raises(ValueError):
            solver.clear(*args, external_net_import_mw=invalid)


def test_excess_trade_explicitly_reports_assistance_and_preserves_shed_limit():
    result = market().clear([5., 10.], [2., 1.], [0.], [0.],
                            external_net_import_mw=pd.Series({"XK": 15., "ME": -6.}))
    assert result.areas.unserved_mw.tolist() == [0., 10.]
    assert result.areas.unmodelled_absorption_mw.tolist() == [10., 0.]
    assert result.areas.unmodelled_generation_mw.tolist() == [0., 5.]
    assert result.areas.balance_residual_mw.abs().max() < 1e-6


def test_keep_geography_and_check_every_crossing_even_between_reciprocal_reporters():
    areas = sorted({a for a, _ in BORDERS})
    demand = pd.DataFrame(1000., index=CLOCK, columns=areas)
    reporters = {national(pair): pd.Series(10., index=CLOCK) for pair in BORDERS}
    included = {a for a, _ in reporters}
    minutes = {a: 60 for a in included}
    reporters["UA", "MD"] = pd.Series(-10., index=CLOCK)
    trade, evidence = perimeter(reporters, included, minutes)
    assert evidence["MD--UA-IPS"]["reciprocal_reporter"] == "UA"
    assert allocate(trade, demand, ()) is None
    combined = allocate(trade, demand, CASES["all"])
    assert combined["GR"].eq(20.).all() and combined["IT-Sicily"].eq(10.).all()
    assert combined.sum(axis=1).eq(110.).all()
    assert allocate(trade, demand, CASES["network"]).sum(axis=1).eq(80.).all()
    with pytest.raises(ValueError):
        allocate(trade, demand.assign(AL=50.), CASES["all"])
    with pytest.raises(ValueError):
        allocate(trade.iloc[1:], demand, CASES["all"])
    reporters["UA", "MD"].iloc[1] = -9.
    with pytest.raises(ValueError, match="disagree"):
        perimeter(reporters, included, minutes)
    del reporters["XK", "AL"]
    with pytest.raises(ValueError, match="boundary"):
        perimeter(reporters, included, minutes)


def test_study_scope_and_retries_never_substitute_earlier_or_later_intervals(tmp_path):
    jobs = requests()
    assert len(jobs) == 32
    assert {q["periodStart"] for q in jobs.values()} == {"202603230000"}
    assert {q["periodEnd"] for q in jobs.values()} == {"202603300000"}
    assert {q["documentType"] for q in jobs.values()} == {"A11", "A09"}
    assert len(commercial_requests(tmp_path)) == 10
    files = {k: {"request": q} for k, q in jobs.items()}
    files["A11-MT-to-IT-Sicily"]["issue"] = "HTTP 599"
    for attempt in (1, 2):
        folder = tmp_path/f"capture-{attempt:02}"
        folder.mkdir()
        (folder/"source-receipt.json").write_text(json.dumps(dict(metadata(), files=files)))
    pending, docs, _ = captures(tmp_path, 1)
    assert list(pending) == ["A11-MT-to-IT-Sicily"] and len(docs) == 31
    with pytest.raises(ValueError, match="retry scope"):
        captures(tmp_path, 2)


def test_native_imports_require_complete_aligned_hours():
    times = [int(t.timestamp()) for t in CLOCK[::4]]
    row = {"name": "Albania", "data": [-.01, .02] * 84}
    source = {"unix_seconds": times, "countries": [row]}
    assert native_values(source, "AL", 60).tolist() == ([-10.]*4+[20.]*4)*84
    with pytest.raises(ValueError):
        native_values(source, "AL", 15)
    with pytest.raises(ValueError):
        native_values(source, "MT", 60)
    source["countries"].append(row)
    with pytest.raises(ValueError):
        native_values(source, "AL", 60)
    source["countries"].pop()
    row["data"][9] = None
    with pytest.raises(ValueError):
        native_values(source, "AL", 60)


def test_check_fixed_positions_independently_of_the_optimizer():
    demand = pd.DataFrame([[50., 30., 10.]], columns=["XK", "ME", "MD"], index=CLOCK[:1])
    offers = pd.DataFrame({"area": list(demand)}, index=list("abc"))
    borders = pd.DataFrame({"origin": ["XK", "MD"], "destination": ["ME", "RO"], "fixed_trade": True})
    lo = pd.DataFrame([[20., -10.]], index=demand.index)
    balance = pd.DataFrame({"area": list(demand), "utc_start": CLOCK[0], "unserved_mw": [50., 0., 0.],
                            "unmodelled_generation_mw": [10., 0., 0.], "unmodelled_absorption_mw": [0., 5., 0.]})
    external = pd.DataFrame([[0., 15., 0.]], columns=demand.columns, index=demand.index)
    model = (demand, offers, pd.DataFrame([[10., 20., 0.]], index=demand.index, columns=offers.index), borders)
    actual = shortages((*model, lo, lo), balance, external)
    assert actual["XK"]["deficit_mwh"] == 15.
    assert actual["ME"]["excess_mwh"] == 1.25
    with pytest.raises(ValueError, match="fixed commercial"):
        shortages((*model, lo, lo+1.), balance, external)
    with pytest.raises(ValueError, match="shortage"):
        shortages((*model, lo, lo), balance, -external)
