from collections import Counter
from types import SimpleNamespace

import pandas as pd
import pytest

from euroenergy import external_validation_inventory as study
from euroenergy.bidding_zones import BIDDING_ZONE_EIC as EIC
from euroenergy.source_contract import VERSION, summarize


def test_independent_panel_index_and_italian_corroboration(monkeypatch):
    docs = study.approved()
    assert Counter(k.split("/")[1] for k in docs) == {
        "A44": 76, "A31": 32, "A09": 100, "A11": 68, "A65": 17, "A75": 10}
    evidence = study.load_evidence("winter_trade")["zonal"]["terna_diagnostic"]
    monkeypatch.setattr(study.italian, "audit", lambda data, attempts: evidence)
    rows = [dict(row, schema=VERSION, plan_sha256=study.PIN, external_period="winter_trade")
            for row in study.italian_rows(None, evidence)]
    assert summarize(rows)["records"] == 7
    assert all(r["usage"] == "validation_only" and r["covered_quarters"] == 1344 for r in rows)
    assert all(not r["forecast_eligible"] for r in rows)
    row = rows[0]
    for change in ({"external_period": "summer_trade"}, {"plan_sha256": "b"*64}, {"sequence": "2"},
                   {"usage": "historical_reconstruction"}, {"forecast_eligible": True},
                   {"source_sha256": "d"*64}, {"document_revision": "3"}, {"receipt_sha256": "a"*64}):
        with pytest.raises(ValueError):
            summarize([row | change])
    with pytest.raises(ValueError):
        summarize([{k: v for k, v in row.items() if k not in ("external_period", "plan_sha256")}])
    with pytest.raises(ValueError, match="Repeated"):
        study.fingerprints(rows + [row])


def source():
    return dict(document_id="example", revision="1", native_resolutions=["PT15M"], sha256="d"*64,
                created_utc="2026-02-01T10:00Z", retrieved_utc="2026-02-01T10:02Z", receipt_sha256="b"*64)


def test_partial_maltese_meter_cannot_be_filled_reversed_or_used_as_a_schedule():
    clock = pd.date_range("2026-01-19T00:00Z", periods=672, freq="15min")
    query = dict(documentType="A11", out_Domain=EIC["MT"], in_Domain=EIC["IT-Sicily"],
                 periodStart="202601190000", periodEnd="202601260000")
    missing = [["2026-01-23T20:45:00+00:00", "2026-01-23T21:00:00+00:00"]]
    entry = dict(source(), request=query, missing_utc=missing, normalized_mw_sha256="c"*64,
                 native_minutes=15, native_intervals=671)
    key = "A11-MT-to-IT-Sicily"
    row = study.direction(key, entry, "terms", clock)
    assert row["gaps_utc"] == missing and row["covered_quarters"] == 671 and row["missing_quarters"] == 1
    assert row["usage"] == "validation_only"
    for change in ({"native_intervals": 672}, {"native_minutes": 60}, {"missing_utc": []},
                   {"missing_utc": missing*2}, {"request": query | {"periodStart": "202601120000"}}):
        with pytest.raises(ValueError):
            study.direction(key, entry | change, "terms", clock)
    with pytest.raises(ValueError):
        study.direction("A11-IT-Sicily-to-MT", entry, "terms", clock)
    with pytest.raises(ValueError, match="Incomplete"):
        study.direction("A09-MT-to-IT-Sicily", entry, "terms", clock)


def test_auction_evidence_requires_the_first_sequence_and_consistent_domains():
    clock = pd.date_range("2026-01-12T00:00Z", periods=1344, freq="15min")
    meta = dict(source(), resolution="PT15M", sequence="1", in_domain=EIC["DE-LU"], out_domain=EIC["DE-LU"])
    panel = SimpleNamespace(prices=pd.DataFrame({"DE-LU": -1.}, index=clock), inventory_sha256="a"*64,
                            documents={"prices": {"DE-LU": meta}, "italian-capacity": {}})
    row, = study.panel_rows(panel)
    assert row["sequence"] == "1" and row["unit"] == "EUR/MWh" and row["covered_quarters"] == 1344
    for change in ({"sequence": "2"}, {"in_domain": EIC["AT"]}, {"resolution": "PT60M"}):
        panel.documents["prices"]["DE-LU"] = meta | change
        with pytest.raises(ValueError):
            study.panel_rows(panel)
