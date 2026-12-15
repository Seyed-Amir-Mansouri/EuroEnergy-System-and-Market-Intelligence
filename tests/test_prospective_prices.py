import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
import requests

from euroenergy import prospective_prices as live


DAY = "2026-12-15"
TOKEN = "fixture-secret-never-log"


def _feeds(day, price=74, version=2, state="Final"):
    times = live._window(live._day(day))
    created = (times[0] - pd.Timedelta(hours=10)).isoformat()
    raw = f"""<Publication_MarketDocument>
      <type>A44</type><createdDateTime>{created}</createdDateTime>
      <TimeSeries>
        <auction.type>A01</auction.type><businessType>A62</businessType>
        <in_Domain.mRID>{live.CODE}</in_Domain.mRID><out_Domain.mRID>{live.CODE}</out_Domain.mRID>
        <contract_MarketAgreement.type>A01</contract_MarketAgreement.type>
        <currency_Unit.name>EUR</currency_Unit.name><price_Measure_Unit.name>MWH</price_Measure_Unit.name>
        <classificationSequence_AttributeInstanceComponent.position>1</classificationSequence_AttributeInstanceComponent.position>
        <curveType>A03</curveType><Period><timeInterval>
        <start>{times[0].isoformat()}</start><end>{(times[-1]+live.STEP).isoformat()}</end></timeInterval>
        <resolution>PT15M</resolution><Point><position>1</position><price.amount>{price}</price.amount></Point>
        </Period></TimeSeries></Publication_MarketDocument>"""
    portal = {
        "market": "DayAhead", "currency": "EUR", "deliveryDateCET": day, "deliveryAreas": ["GER"],
        "version": version, "updatedAt": created, "areaStates": [{"areas": ["GER"], "state": state}],
        "multiAreaEntries": [{"deliveryStart": t.isoformat(), "deliveryEnd": (t+live.STEP).isoformat(),
                              "entryPerArea": {"GER": price}} for t in times],
    }
    return raw.encode(), portal


@pytest.fixture
def feed(monkeypatch):
    state = {"now": pd.Timestamp("2026-12-14T15:00Z"), "data": _feeds(DAY)}
    monkeypatch.setattr(live, "_now", lambda: state["now"])
    monkeypatch.setenv("ENTSOE_API_KEY", TOKEN)

    def get(url, params, timeout, allow_redirects):
        assert not allow_redirects
        if url == live.API_URL:
            assert params["securityToken"] == TOKEN
            if state.get("error"):
                raise requests.Timeout(f"this could include {TOKEN}")
            return SimpleNamespace(status_code=200, content=state["data"][0])
        assert url == live.ENDPOINTS["nordpool"] and "securityToken" not in params
        return SimpleNamespace(status_code=state.get("status", 200), content=json.dumps(state["data"][1]).encode())

    monkeypatch.setattr(live.requests, "get", get)
    return state


@pytest.mark.parametrize("day,quarters", [(DAY, 96), ("2027-03-28", 92), ("2027-10-31", 100)])
def test_berlin_delivery_windows_capture_and_recheck(day, quarters, tmp_path, feed):
    feed.update(now=pd.Timestamp(day, tz="UTC"), data=_feeds(day))
    archive = tmp_path / "source"
    result = live.capture_prices(archive, day)
    assert not result["issues"] and result["matching_quarters"] == quarters
    out = tmp_path / "audit"
    summary = live.audit_prices(archive, day, day, out)
    assert summary["matched_quarters"] == quarters and not summary["original_publication_verified"]
    assert not summary["complete_revision_history"] and not summary["actual_auction_closure_verified"]
    data = pd.read_csv(out / "observed-captures.csv")
    assert len(data) == quarters and data.available_at_utc.eq(str(feed["now"])).all()
    assert data.native_minutes.eq(15).all()
    assert all(TOKEN.encode() not in path.read_bytes() for path in tmp_path.rglob("*") if path.is_file())


@pytest.mark.parametrize("valid", [True, False])
def test_excluded_sequence_is_diagnostic_even_if_it_matches_final_portal_values(tmp_path, feed, valid):
    archive = tmp_path / "source"
    raw, portal = feed["data"]
    raw = raw.replace(b"Component.position>1<", b"Component.position>2<")
    if not valid:
        raw = raw.replace(b"PT15M", b"PT60M")
    feed["data"] = raw, portal
    result = live.capture_prices(archive, DAY)
    assert "entsoe" in result["issues"] and not result["paired_available_at_utc"]
    audit = live.audit_prices(archive, DAY, DAY, tmp_path / "verified", as_of_utc=feed["now"].isoformat())
    attempt = audit["days"][DAY]["attempts"][result["sha256"]]
    assert not audit["matched_quarters"] and audit["missing_final_paired_dates"] == [DAY]
    assert not (tmp_path / "verified/observed-captures.csv").exists()
    if valid:
        assert attempt["entsoe_excluded_curve"] == {
            "sequence": 2, "quarters": 96, "source_document_created_at_utc": "2026-12-14T13:00:00+00:00",
            "eligible_for_pairing": False,
        }
    else:
        assert "entsoe_excluded_curve" not in attempt
    legacy = live.audit_prices(archive, DAY, DAY, tmp_path / "legacy")
    assert "entsoe_excluded_curve" not in legacy["days"][DAY]["attempts"][result["sha256"]]


def test_preliminary_changes_are_diagnostics_only_and_respect_capture_cutoff(tmp_path, feed):
    archive = tmp_path / "source"
    feed["data"] = _feeds(DAY, 74, 1, state="Preliminary")
    live.capture_prices(archive, DAY)
    feed["now"] += pd.Timedelta(minutes=2)
    feed["data"] = _feeds(DAY, 74, 3)
    feed["data"][1]["multiAreaEntries"][0]["entryPerArea"]["GER"] = 70
    live.capture_prices(archive, DAY)
    feed["now"] += pd.Timedelta(minutes=2)
    feed["data"] = _feeds(DAY, 74, 4)
    live.capture_prices(archive, DAY)
    early = live.audit_prices(archive, DAY, DAY, tmp_path/"early", as_of_utc="2026-12-14T15:01:00Z")
    assert early["matched_quarters"] == 0 and "nord_pool_version_comparisons" not in early["days"][DAY]
    later = live.audit_prices(archive, DAY, DAY, tmp_path/"later", as_of_utc="2026-12-14T15:04:00Z")
    day = later["days"][DAY]
    assert day["nord_pool_version_comparisons"] == [
        {"from_version": a, "to_version": b, "unobserved_intermediate_versions": b-a-1, "quarters": 96,
         "changed_quarters": 1, "maximum_difference_eur_per_mwh": 4.} for a, b in ((1, 3), (3, 4))]
    assert day["paired_captures"] == 1 and day["changed_quarters_across_updates"] == 0
    assert later["observed_revision_rows"] == 96


def test_changes_use_first_observation_of_each_curve_and_preserve_missing_days(tmp_path, feed):
    archive = tmp_path / "source"
    for price, version in [(74, 2), (74, 2), (-10, 4), (74, 5)]:
        feed["data"] = _feeds(DAY, price, version)
        live.capture_prices(archive, DAY)
        feed["now"] += pd.Timedelta(minutes=2)
    result = live.audit_prices(archive, DAY, "2026-12-16", tmp_path / "audit")
    assert result["missing_final_paired_dates"] == ["2026-12-16"]
    assert result["expected_quarters"] == 192 and result["observed_revision_rows"] == 288
    day = result["days"][DAY]
    assert day["observed_nord_pool_versions"] == [2, 4, 5] and day["paired_captures"] == 4
    assert day["changed_quarters_across_updates"] == 192 and day["observed_price_curves"] == 3
    assert day["first_paired_at_utc"] == "2026-12-14T15:00:00+00:00"
    with pytest.raises(ValueError, match="new output"):
        live.audit_prices(archive, DAY, DAY, tmp_path / "audit")


@pytest.mark.parametrize("issue", ["same-version", "tamper", "comparison", "clock"])
def test_changed_files_and_unexplained_revision_conflicts_fail(tmp_path, feed, issue):
    archive = tmp_path / "source"
    path = Path(live.capture_prices(archive, DAY)["receipt"])
    if issue == "same-version":
        feed["now"] += pd.Timedelta(minutes=2)
        feed["data"] = _feeds(DAY, price=75)
        live.capture_prices(archive, DAY)
    elif issue == "tamper":
        (path.parent / "entsoe.xml").write_bytes(b"edited")
    else:
        info = json.loads(path.read_bytes())
        if issue == "comparison":
            info["comparison"]["matching_quarters"] = 0
        else:
            info["sources"]["entsoe"]["received_at_utc"] = "2026-12-14T14:00:00Z"
        path.write_text(json.dumps(info))
    with pytest.raises(ValueError, match="version|fingerprint|comparison"):
        live.audit_prices(archive, DAY, DAY, tmp_path / "audit")


@pytest.mark.parametrize("bad", ["status", "early", "mismatch", "duplicate", "coarse", "invalid", "wrong-area"])
def test_invalid_or_nonfinal_responses_do_not_supply_prices(tmp_path, feed, bad):
    archive = tmp_path / "source"
    np = feed["data"][1]
    entries = np["multiAreaEntries"]
    if bad == "status":
        np["areaStates"][0]["state"] = "Preliminary"
    elif bad == "early":
        np["updatedAt"] = "2026-12-14T20:00:00Z"
    elif bad == "mismatch":
        entries[1]["entryPerArea"]["GER"] = 73
    elif bad == "duplicate":
        entries[2] = entries[1]
    elif bad == "coarse":
        entries[2]["deliveryEnd"] = entries[5]["deliveryEnd"]
    elif bad == "invalid":
        entries[0]["entryPerArea"]["GER"] = None
    else:
        np["deliveryAreas"] = ["AT"]
    result = live.capture_prices(archive, DAY)
    assert result["issues"] and result["paired_available_at_utc"] is None
    audit = live.audit_prices(archive, DAY, DAY, tmp_path / "audit")
    assert audit["matched_quarters"] == 0 and not (tmp_path / "audit/observed-captures.csv").exists()


def test_never_request_reserved_dates_or_echo_token_in_errors(tmp_path, feed):
    archive = tmp_path / "source"
    for day in ("2026-04-13", "2026-07-12", "2026-11-09", "2026-12-16"):
        with pytest.raises(ValueError, match="prospective|tomorrow"):
            live.capture_prices(archive, day)
    assert not archive.exists()
    feed.update(error=True, status=401)
    result = live.capture_prices(archive, DAY)
    assert result["issues"] == {"entsoe": "Timeout", "nordpool": "HTTP 401"}
    assert TOKEN not in Path(result["receipt"]).read_text()
    assert not list(archive.rglob("*.xml"))


def test_cutoff_keeps_negative_observation_after_prices_arrive(tmp_path, feed):
    archive = tmp_path / "source"
    ack = b"""<Acknowledgement_MarketDocument><Reason><code>999</code><text>no results</text>
              </Reason></Acknowledgement_MarketDocument>"""
    feed.update(data=(ack, {}), status=204)
    live.capture_prices(archive, DAY)
    cutoff = feed["now"].isoformat()
    before = live.audit_prices(archive, DAY, DAY, tmp_path / "early", as_of_utc=cutoff)
    assert before["schema_version"] == 2 and before["missing_final_paired_dates"] == [DAY]
    attempt, = before["days"][DAY]["attempts"].values()
    assert attempt["entsoe_acknowledgements"] == ["999"]
    assert attempt["http_status"] == {"entsoe": 200, "nordpool": 204}
    assert attempt["completed_at_utc"] == cutoff and not before["observed_revision_rows"]
    feed.update(data=_feeds(DAY), status=200, now=feed["now"]+pd.Timedelta(minutes=2))
    live.capture_prices(archive, DAY)
    assert live.audit_prices(archive, DAY, DAY, tmp_path / "repeat", as_of_utc=cutoff) == before
    after = live.audit_prices(archive, DAY, DAY, tmp_path / "latest")
    assert after["schema_version"] == 1 and after["matched_quarters"] == 96
    assert len(after["days"][DAY]["attempts"]) == 2 and "as_of_utc" not in after
    assert not after["original_publication_verified"] and not after["complete_revision_history"]


def test_pair_requires_both_observations_by_cutoff(tmp_path, feed):
    archive = tmp_path / "source"
    path = Path(live.capture_prices(archive, DAY)["receipt"])
    cutoff = feed["now"].isoformat()
    feed["now"] += pd.Timedelta(seconds=1)
    receipt = json.loads(path.read_bytes())
    receipt["sources"]["nordpool"]["received_at_utc"] = feed["now"].isoformat()
    receipt["comparison"]["paired_available_at_utc"] = feed["now"].isoformat()
    path.write_text(json.dumps(receipt))
    early = live.audit_prices(archive, DAY, DAY, tmp_path / "early", as_of_utc=cutoff)
    assert not early["days"][DAY]["attempts"] and not early["matched_quarters"]
    final = live.audit_prices(archive, DAY, DAY, tmp_path / "later", as_of_utc=feed["now"].isoformat())
    assert final["matched_quarters"] == 96
    with pytest.raises(ValueError, match="future"):
        live.audit_prices(archive, DAY, DAY, tmp_path / "bad", as_of_utc="2026-12-15T00:00Z")
    with pytest.raises(ValueError, match="UTC"):
        live.audit_prices(archive, DAY, DAY, tmp_path / "bad", as_of_utc="2026-12-14T10:00")


@pytest.mark.parametrize("source,key,bad", [
    ("entsoe", "finished_at_utc", "2026-12-14T14:00Z"),
    ("nordpool", "received_at_utc", "2026-12-14T15:00:01Z"),
    ("nordpool", "status", 200),
    ("nordpool", "status", 404),
])
def test_failure_cannot_claim_a_different_time_or_http_status(tmp_path, feed, source, key, bad):
    feed.update(error=True, status=204)
    archive = tmp_path / "source"
    path = Path(live.capture_prices(archive, DAY)["receipt"])
    report = live.audit_prices(archive, DAY, DAY, tmp_path / "first", as_of_utc=feed["now"].isoformat())
    assert report["missing_final_paired_dates"] == [DAY]
    receipt = json.loads(path.read_bytes())
    receipt["sources"][source][key] = bad
    path.write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match="status|capture time"):
        live.audit_prices(archive, DAY, DAY, tmp_path / "changed")
