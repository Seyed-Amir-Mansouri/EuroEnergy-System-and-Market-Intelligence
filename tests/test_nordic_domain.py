import gzip
import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from euroenergy import nordic_archive as archive
from euroenergy import nordic_domain as nd


def _corridors():
    rows = {k: [*k.split("--"), fixed] for keys, fixed in
            ((nd.AC, False), (nd.TERMINALS, False), (nd.OUTSIDE, True), (["BE--NL"], False))
            for k in keys if k != nd.SWL}
    return pd.DataFrame.from_dict(rows, orient="index", columns=["origin", "destination", "fixed_trade"])


def test_virtual_positions_and_synchronous_groups():
    routes = nd.NordicRoutes(_corridors())
    p = routes.positions
    assert p.shape == (31, 33)
    assert p.loc[["DK1", "NO2", "DK1_SK", "NO2_SK"], "DK1--NO2"].tolist() == [1, -1, -1, 1]
    assert p.loc[["DK1", "DK1_DE"], "DE-LU--DK1"].tolist() == [-1, 1]
    assert p.loc[["SE3", "SE3_SWL", "SE4_SWL", "SE4"], nd.SWL].tolist() == [1, -1, 1, -1]
    assert not p[["BE--NL", *nd.OUTSIDE]].to_numpy().any()
    assert not p.sum().any()
    assert not p.loc[p.index.str.startswith("DK1")].sum().any()
    for a, b in nd.TERMINALS.values():
        if a and b:
            assert not (p.loc[a] + p.loc[b]).any()


def test_bounds_keep_external_intersection_and_non_market_contracts():
    frame = _corridors()
    routes = nd.NordicRoutes(frame)
    for retain in (True, False):
        lower, upper = routes.bounds(np.full(len(frame), -11.), np.full(len(frame), 10.), retain_external=retain)
        bounds = pd.DataFrame({"lo": lower, "hi": upper}, index=routes.positions.columns)
        assert bounds.loc[["BE--NL", *nd.OUTSIDE]].values.tolist() == [[-11, 10]] * 3
        assert bounds.loc["DE-LU--DK1", "hi"] == (10 if retain else nd.GUARD)
        assert bounds.loc[nd.SWL, "lo"] == -nd.GUARD
        assert bounds.loc["DK1--NO2", "hi"] == nd.GUARD
        assert bounds.loc[list(nd.AC), "hi"].ne(0).sum() == 10
    for name in ("GB--NO2", "NO4--SE2", "DE-LU--DK2"):
        with pytest.raises(ValueError, match="border"):
            nd.NordicRoutes(frame.drop(name))
    frame.loc["DK1--NO2", "fixed_trade"] = True
    with pytest.raises(ValueError, match="fixed trade"):
        nd.NordicRoutes(frame)


def test_monitor_orientation_offsets_and_duplicates(monkeypatch):
    monkeypatch.setattr(nd, "BORDERS", ("SE1--SE2",))
    monkeypatch.setattr(nd, "COORDS", ("SE1", "SE2"))
    rows = [{"biddingZoneFrom": a, "biddingZoneTo": b, "contName": "BASECASE", "mrId": a,
             "cnecName": f"Border_CNEC_{a}-{b}", "ptdf_SE1": 0.6*s, "ptdf_SE2": -0.3*s, "fall": 7*s}
            for a, b, s in (("SE1", "SE2", 1), ("SE2", "SE1", -1))]
    model, _, _ = nd._monitor(rows[::-1])
    assert model.project([100, -100])[0] == pytest.approx(97)
    with pytest.raises(ValueError, match="Ambiguous"):
        nd._monitor(rows + rows)
    for key, value in (("ptdf_SE2", 0), ("fall", 7), ("ptdf_SE1", np.nan), ("ptdf_SE3", 0)):
        with pytest.raises(ValueError):
            nd._monitor([rows[0], {**rows[1], key: value}])


def test_archive_pins_filters_dates_versions_and_bytes(tmp_path):
    name, query = next(archive.batches("domain"))
    rows = [{"id": i, "dateTimeUtc": t.strftime("%Y-%m-%dT%H:%M:%SZ")} for i, t in enumerate(archive.CLOCK[:12])]
    obj = {"appliedFilter": {"nonRedundant": True}, "totalRows": 48, "totalRowsWithFilter": 12,
           "lastModifiedOn": "2026-03-22T13:00Z", "skip": 0, "data": rows, "rejected": False}
    for change in ({"appliedFilter": {}}, {"totalRowsWithFilter": 13}, {"data": rows[:-1] + [rows[1]]},
                   {"data": rows[:-1] + [dict(rows[1], id=12)]}, {"lastModifiedOn": "2026-03-22"}):
        with pytest.raises(ValueError):
            archive.validate(json.dumps({**obj, **change}), query)
    raw = json.dumps(obj).encode()
    path = tmp_path / "domain" / name
    path.parent.mkdir()
    receipt = {**query, "rows": len(rows), "sha256": hashlib.sha256(raw).hexdigest(),
               "last_modified_utc": obj["lastModifiedOn"], "retrieved_utc": "2026-12-01T00:00Z", "http_status": 200}
    path.with_suffix(".json").write_text(json.dumps(receipt))
    path.with_suffix(".json.gz").write_bytes(gzip.compress(raw))
    assert next(archive.read(tmp_path, "domain")) == (receipt, rows)
    path.with_suffix(".json.gz").write_bytes(gzip.compress(raw + b" "))
    with pytest.raises(ValueError, match="Unverified"):
        next(archive.read(tmp_path, "domain"))


def test_preclearing_loader_rejects_outcome_rows(monkeypatch):
    def read(folder, kind, *, window):
        assert window == "march"
        yield ({"parameters": {"FromUtc": "2026-03-23T00:00Z"}, "sha256": "abc"},
               [{"dateTimeUtc": "2026-03-23T00:00Z", "cneStatus": "OK", "mrId": "id",
                 "nonRedundant": True, "flowFb": 42.}])
    monkeypatch.setattr(nd, "read", read)
    with pytest.raises(ValueError, match="product"):
        nd.load_domain(None, {})


@pytest.mark.parametrize("window", ["august", "october"])
def test_frozen_archive_has_only_scored_quarters_and_separates_products(window):
    clock = archive.study_clock(window)
    assert len(clock) == 672
    for kind, count in (("domain", 56), ("monitor", 28), ("outcome", 28), ("positions", 14)):
        requests = list(archive.batches(kind, window=window))
        assert len(requests) == count
        covered = []
        for name, query in requests:
            assert query["window"] == window and query["plan_sha256"] == archive.NORDIC_SHA256
            assert (query["usage"] == "validation_only") == (kind in ("positions", "outcome"))
            params = query["parameters"]
            times = pd.date_range(params["FromUtc"], params["ToUtc"], freq="15min", inclusive="left")
            assert name == times[0].strftime("%Y%m%dT%H%MZ")
            covered.extend(times)
        assert pd.DatetimeIndex(covered).equals(clock)
    with pytest.raises(ValueError, match="Unknown frozen"):
        list(archive.batches("domain", window="april"))


@pytest.mark.parametrize("status", ["OK", "Ok", "unavailable", None, ""])
def test_jao_constraint_status_variants_are_explicit(monkeypatch, status):
    def read(folder, kind, *, window):
        assert window == "august"
        yield ({"parameters": {"FromUtc": "2026-08-24T00:00Z"}, "sha256": "abc"},
               [{"dateTimeUtc": "2026-08-24T00:00Z", "cneStatus": status, "mrId": "id",
                 "nonRedundant": True}])
    monkeypatch.setattr(nd, "read", read)
    iterator = nd._batches(None, "domain", {}, "august")
    if status in ("OK", "Ok"):
        assert next(iterator)[0] == pd.Timestamp("2026-08-24T00:00Z")
    else:
        with pytest.raises(ValueError, match="status"):
            next(iterator)


def test_invalid_border_is_unavailable_without_changing_other_projections(monkeypatch):
    from euroenergy import nordic_domain_audit as inventory

    monkeypatch.setattr(nd, "BORDERS", ("NO1--NO2", "NO2--NO5"))
    monkeypatch.setattr(inventory, "BORDERS", nd.BORDERS)
    monkeypatch.setattr(nd, "COORDS", ("NO1", "NO2", "NO5"))
    rows = []
    for pair in nd.BORDERS:
        for sign in (1, -1):
            a, b = pair.split("--")[::sign]
            row = {"biddingZoneFrom": a, "biddingZoneTo": b, "contName": "BASECASE", "mrId": f"{a}-{b}",
                   "cnecName": f"Border_CNEC_{a}-{b}", "cneStatus": "Ok", "ptdf_NO1": sign,
                   "ptdf_NO2": -sign, "ptdf_NO5": 0, "fall": 7*sign, "ram": 100}
            if "NO5" in pair:
                row.update(cneStatus="Out", ptdf_NO1=None, ptdf_NO2=None, ptdf_NO5=None, ram=0, fall=0)
            rows.append(row)
    monitor, _, _ = nd._monitor(rows)
    assert monitor.available.tolist() == [True, False]
    flows = monitor.project([10, -10, 0])
    assert flows[0] == 27 and np.isnan(flows[1])
    times = pd.date_range("2026-10-19T07:00Z", periods=4, freq="15min")
    gaps = inventory.unavailable_intervals({t: monitor for t in times.delete(2)})
    assert [g["quarters"] for g in gaps] == [2, 1]
    assert gaps[0]["border"] == "NO2--NO5" and gaps[1]["end_exclusive"] == "2026-10-19T08:00:00+00:00"
    for change in (dict(cneStatus="Ok"), dict(ptdf_NO5=0), dict(fall=1), dict(flowFb=0)):
        with pytest.raises(ValueError, match="monitor"):
            nd._monitor(rows[:-1] + [{**rows[-1], **change}])
