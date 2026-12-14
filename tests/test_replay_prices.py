import hashlib
import json
from types import SimpleNamespace

import pandas as pd
import pytest
import requests

from euroenergy import replay_prices as prices
from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.replay import run_replay
from euroenergy.replay_coverage import _validate_panel
from euroenergy.sources import _sha256


TIMES = pd.date_range("2026-03-29T00:00Z", periods=8, freq="15min")


def _records(zone="AT", minutes=15):
    periods = TIMES[::minutes//15]
    return pd.DataFrame({
        "Sequence": "1" if zone in ("DE-LU", "AT") else "", "AreaTypeCode": "BZN",
        "AreaCode": BIDDING_ZONE_EIC[zone], "InstanceCode": "test", "ContractType": "Day-ahead",
        "Currency": "EUR", "ResolutionCode": f"PT{minutes}M", "utc_start": periods,
        "source_updated_at_utc": periods + pd.Timedelta(hours=1), prices.VALUE: range(len(periods)),
    })


def _danish_payload(times):
    records = [{"TimeUTC": t.strftime("%Y-%m-%dT%H:%M:%S"),
                "TimeDK": t.tz_convert("Europe/Copenhagen").strftime("%Y-%m-%dT%H:%M:%S"),
                "PriceArea": area, "DayAheadPriceEUR": -1.2}
               for t in times for area in ("DK1", "DK2")]
    return {"dataset": "DayAheadPrices", "total": len(records), "records": records,
            "filters": prices.DK_REQUEST["filter"]}


@pytest.mark.parametrize("start", ["2026-03-29T00:00Z", "2026-10-25T00:00Z"])
def test_danish_source_resolves_summer_time_by_utc(start):
    times = pd.date_range(start, periods=8, freq="15min")
    payload = _danish_payload(times)
    assert prices._danish(json.dumps(payload), times).shape == (8, 2)
    payload["records"][0]["TimeDK"] = "2026-04-04T00:00:00"
    with pytest.raises(ValueError, match="disagree"):
        prices._danish(json.dumps(payload), times)
    payload["records"].pop(0)
    with pytest.raises(ValueError, match="Incomplete"):
        prices._danish(json.dumps(payload), times)


def test_pinned_acquisition_rejects_revisions_and_reuses_original(tmp_path, monkeypatch):
    monkeypatch.setattr(prices, "TIMES", TIMES)
    url = requests.Request("GET", prices.ENERGINET, params=prices.DK_REQUEST).prepare().url
    raw = json.dumps(_danish_payload(TIMES)).encode()
    response = SimpleNamespace(content=raw, url=url, status_code=429, headers={})
    monkeypatch.setattr(prices.requests, "get", lambda *args, **kwargs: response)
    with pytest.raises(ValueError, match="HTTP 429"):
        prices.acquire_danish(tmp_path)
    response.status_code = 200
    with pytest.raises(ValueError, match="vintage"):
        prices.acquire_danish(tmp_path)
    monkeypatch.setattr(prices, "DANISH_SHA", hashlib.sha256(raw).hexdigest())
    first = prices.acquire_danish(tmp_path)
    response.status_code = 500
    assert prices.acquire_danish(tmp_path) == first
    (tmp_path / "raw/energinet/march-2026-prices/DayAheadPrices.json").write_bytes(raw+b" ")
    with pytest.raises(ValueError, match="Unverified"):
        prices.acquire_danish(tmp_path)


def test_explicit_sequence_and_native_clock():
    rows = _records()
    values, _, _ = prices._select_zone(pd.concat([rows, rows.assign(Sequence="2")]), "AT", TIMES)
    assert values.tolist() == list(range(8))
    with pytest.raises(ValueError):
        prices._select_zone(pd.concat([rows, rows]), "AT", TIMES)
    with pytest.raises(ValueError, match="complete native"):
        prices._select_zone(rows.iloc[:-1], "AT", TIMES)
    for field, value in (("InstanceCode", ""), ("Currency", "NOK"), ("AreaTypeCode", "CTA"),
                         ("Sequence", ""), ("ResolutionCode", "PT10M"), ("source_updated_at_utc", pd.NaT)):
        with pytest.raises(ValueError):
            prices._select_zone(rows.assign(**{field: value}), "AT", TIMES)


def test_price_comparison_requires_matching_clock_and_sub_cent_agreement():
    values = pd.Series(0., index=TIMES)
    assert prices._overlap("GR", values, values+0.001)["quarters_differing_above_1e_6"] == 8
    for other in (values + .005, values.shift(), values.iloc[:-1]):
        with pytest.raises(ValueError):
            prices._overlap("GR", values, other)
    with pytest.raises(ValueError, match="16–29 March"):
        prices.historical_panel(None, {}, None, TIMES)


def test_price_panel_preserves_existing_values_and_skips_grid_only_areas(tmp_path, monkeypatch):
    monkeypatch.setattr(prices, "TIMES", TIMES)
    data = pd.concat([_records("ME", 60), _records("GR"), _records("AL", 60)]).rename(columns={
        "utc_start": "DateTime(UTC)", "source_updated_at_utc": "UpdateTime(UTC)",
    })
    path = tmp_path / "raw/entsoe" / prices.PRICE
    path.parent.mkdir(parents=True)
    path.write_bytes(data.to_csv(sep="\t", index=False).encode())
    monkeypatch.setattr(prices, "MONTH_SHA", _sha256(path))
    monkeypatch.setattr(prices, "_archive_csv", lambda path, raw: raw)
    monkeypatch.setattr(prices, "_check_danish", lambda folder: ({}, {}))
    coverage = pd.DataFrame({"country": ["ME", "GR", "AL"], "model_market_area": ["ME", "GR", "AL"],
                             "market_status": ["modelled", "modelled", "grid_only"], "price_series": ["ME", "", ""]})
    old = pd.Series([.001]*4+[1.]*4, index=TIMES)
    previous = {"ME": (old, 15, "Example")}
    current, mapped, native, meta = prices.historical_panel(tmp_path, previous, coverage, TIMES)
    assert current["ME"][0].equals(old) and current["ME"][1] == 60
    assert mapped.price_series.tolist() == ["ME", "GR", ""] and len(native) == 10
    assert coverage.price_series.tolist() == ["ME", "", ""]
    assert meta["zones"]["ME"]["previous_native_minutes"] == 15
    with pytest.raises(ValueError, match="lose"):
        prices.historical_panel(tmp_path, {"AL": (old, 60, "Example")}, coverage, TIMES)
    path.write_bytes(b"revised")
    with pytest.raises(ValueError, match="vintage"):
        prices.historical_panel(tmp_path, previous, coverage, TIMES)


def test_price_replay_preserves_existing_output(tmp_path):
    marker = tmp_path / "existing.txt"
    marker.write_text("before")
    with pytest.raises(ValueError, match="empty output"):
        run_replay(tmp_path, tmp_path, "2026-03-16T00:00Z", "2026-03-30T00:00Z",
                   "2026-03-23T00:00Z", "2026-03-30T00:00Z", validate_prices=True)
    assert marker.read_text() == "before"


def test_native_clock_is_audited_against_export_and_never_auction_eligible(tmp_path):
    values, native, meta = prices._select_zone(_records("ME", 60), "ME", TIMES)
    assert meta["updates_after_delivery_start"] == 2 and values.tolist() == [0]*4 + [1]*4
    path = tmp_path / "native_prices.csv"
    native.to_csv(path, index=False)
    first, last = TIMES[0], TIMES[-1] + pd.Timedelta(minutes=15)
    panel = dict(schema_version=1, source_sha256=prices.MONTH_SHA, native_prices_sha256=_sha256(path),
                 start_utc=first.isoformat(), end_exclusive_utc=last.isoformat(), unit="EUR/MWh",
                 first_publication_verified=False, complete_revision_history=False, zones={"ME": meta},
                 role="retrospective_validation_only")
    groups = {"ME": pd.DataFrame({"utc_start": TIMES, "observed_price_eur_per_mwh": values.to_numpy()})}
    _validate_panel(tmp_path, panel, groups, first, last, None)
    with pytest.raises(ValueError, match="Historical"):
        _validate_panel(tmp_path, dict(panel, first_publication_verified=True), groups, first, last, None)
    groups["ME"].loc[0, "observed_price_eur_per_mwh"] += 1
    with pytest.raises(ValueError, match="disagree"):
        _validate_panel(tmp_path, panel, groups, first, last, None)
    native.utc_end = native.utc_start
    native.to_csv(path, index=False)
    with pytest.raises(ValueError, match="Historical"):
        _validate_panel(tmp_path, panel, groups, first, last, None)
    panel.update(native_prices_sha256=_sha256(path))
    with pytest.raises(ValueError, match="interval"):
        _validate_panel(tmp_path, panel, groups, first, last, None)
