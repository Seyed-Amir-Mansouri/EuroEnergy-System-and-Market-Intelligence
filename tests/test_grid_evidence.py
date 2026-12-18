"""G03 access boundaries and model-vs-operator identity checks."""

from types import SimpleNamespace

import pandas as pd
import pytest

from scripts.grid_evidence import check_receipt, connections, history


@pytest.mark.parametrize("week,country", [("april", "NO"), ("july", "IT"), ("2027", "SE"), ("../july", "DK")])
def test_unregistered_source_rejected_before_io(week, country):
    with pytest.raises(ValueError, match="Unregistered"):
        history(week, country)


def test_native_meter_scope():
    start, stop = pd.to_datetime(["2026-07-06", "2026-07-13"], utc=True)
    receipt = dict(usage="validation_only", start_utc=start, end_exclusive_utc=stop)
    check_receipt(receipt, start, stop, False)
    for field in (dict(usage="forecast"), dict(start_utc="2026-04-15T00:00Z"), dict(end_exclusive_utc=start)):
        with pytest.raises(ValueError, match="ineligible"):
            check_receipt(receipt | field, start, stop, False)
    url = "https://example.test/?start=2026-07-06T00:00&end=2026-07-13T00:00&timezone=UTC&limit=500"
    dk = dict(url=url, status=200, records=336)
    check_receipt(dk, start, stop, True)
    with pytest.raises(ValueError, match="Danish"):
        check_receipt(dk | {"url": url+"&start=2026-01-01"}, start, stop, True)


def test_incident_branch_is_not_operator_connection():
    market = SimpleNamespace(
        buses=pd.DataFrame(dict(area=["NO2"]*3, voltage=[300, 420, 420]), index=list("abc")),
        branches=pd.DataFrame(dict(bus0=["a", "c"], bus1=["b", "b"], kind=["transformers", "lines"]),
                              index=["T", "L"]))
    demand = pd.DataFrame(dict(bus_id=["b"], zone=["NO2"]))
    plants = pd.DataFrame(dict(candidate_bus=["b", None], zone=["NO2"]*2, candidate_kv=[420, None]))
    rows = connections(plants, demand, market)
    assert rows.operator_terminal.eq("unresolved").all()
    assert rows.transformer_component[0] == "a"
    assert rows.model_branch_ends.tolist() == ["L:bus1|T:bus1", ""]
    with pytest.raises(ValueError, match="Stale"):
        connections(plants.assign(zone="NO5"), demand, market)
