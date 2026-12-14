import hashlib
import json
from types import SimpleNamespace
from urllib.parse import urlencode
from zipfile import ZipFile

import numpy as np
import pandas as pd
import pytest

from euroenergy import terna
from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from euroenergy.grid import Grid, bus_weights
from euroenergy.italian_market import PRICE, SACOI, TRANSIT, ZONES, _bounds, internal_pairs, italian_prices
from euroenergy.italian_replay import CORSICA, MESSINA, _offers, _verify_transit
from euroenergy.italian_validation import _common_settings, _control_grid, _cut_scores, _model_exchanges
from euroenergy.zonal_inputs import read_registry

REGISTRY = "data/italy-market-march-2026.json"


def test_italian_registry_and_scope():
    spec, _ = read_registry(REGISTRY)
    assert spec["zones"] == list(ZONES)
    assert len(internal_pairs(spec)) == 7
    assert len(set().union(*spec["regions"].values())) == 20
    assert "Umbria" in spec["regions"]["IT-Centre-South"]
    assert spec["regions"]["IT-South"] == ["Molise", "Puglia", "Basilicata"]
    assert not set(ZONES).intersection([TRANSIT, "IT-SACOAC"])


def test_archive_requires_geographic_price_eics_native_quarters_and_euros(tmp_path):
    timeline = pd.date_range("2026-03-23", periods=2, freq="15min", tz="UTC")
    frame = pd.concat([pd.DataFrame({
        "DateTime(UTC)": timeline, "ContractType": "Day-ahead", "ResolutionCode": "PT15M",
        "Sequence": " ", "AreaTypeCode": "BZN", "AreaCode": BIDDING_ZONE_EIC[z],
        "Price[Currency/MWh]": [-20, 7], "Currency": "EUR", "UpdateTime(UTC)": "2026-03-23 03:00:00",
    }) for z in [*ZONES, TRANSIT]], ignore_index=True)
    path = tmp_path / "raw/entsoe" / PRICE
    path.parent.mkdir(parents=True)
    def check(rows):
        with ZipFile(path, "w") as archive:
            archive.writestr("price.csv", rows.to_csv(sep="\t", index=False))
        return italian_prices(tmp_path, timeline)
    series, receipt = check(frame)
    assert set(series) == set(ZONES)
    assert series["IT-Sicily"][0].tolist() == [-20, 7]
    assert receipt["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    for bad in (frame.iloc[1:], frame.assign(Currency="CHF"), frame.assign(ResolutionCode="PT60M"),
                frame.assign(Sequence="1"), pd.concat([frame, frame.iloc[:1]])):
        with pytest.raises(ValueError):
            check(bad)


def test_market_load_reads_actual_column_and_rejects_other_requests(monkeypatch):
    timeline = pd.date_range("2026-03-23", periods=2, freq="15min", tz="UTC")
    dates = pd.date_range("2026-03-01", "2026-04-01", freq="15min", tz="Europe/Rome",
                          inclusive="left").tz_localize(None)
    frame = pd.concat([pd.DataFrame({"Date": dates, "Market Load [MW]": 7 if z == "Italy" else 1,
                                     "Forecast Market Load [MW]": 99, "Bidding Zone": z})
                       for z in ["Italy", *(area[3:] for area in ZONES)]])
    monkeypatch.setattr(terna, "_workbook", lambda _, name: (frame, {"dataset": name}))
    market, receipt = terna.demand(None, timeline, "MarketLoad")
    assert receipt["dataset"] == "MarketLoad"
    assert market.sum(axis=1).tolist() == [7, 7]
    with pytest.raises(ValueError, match="market or total"):
        terna.demand(None, timeline, "ActualGeneration")


def test_native_march_clock_rejects_missing_duplicate_and_shifted_quarters():
    march = pd.date_range("2026-03-01", "2026-04-01", freq="15min", tz="Europe/Rome", inclusive="left")
    study = march.tz_convert("UTC")[-672:]
    frame = pd.DataFrame({"Date": march.tz_localize(None), "key": "North", "load": np.arange(len(march))})
    assert len(march) == 2972
    assert sum(frame.Date.dt.day.eq(29)) == 92
    def read(raw):
        return terna._quarters(raw.copy(), "key", "load", {"North"}, study)
    assert read(frame.iloc[::-1]).North.tolist() == list(range(2300, 2972))
    with pytest.raises(ValueError):
        read(frame.iloc[1:])
    with pytest.raises(ValueError):
        read(pd.concat([frame, frame.iloc[:1]]))
    with pytest.raises(ValueError):
        read(frame.assign(Date=frame.Date + pd.Timedelta(seconds=1)))
    with pytest.raises(ValueError):
        read(frame.assign(load=np.inf))
    with pytest.raises(ValueError):
        read(frame.assign(key="Italy"))


def test_seven_zone_demand_independent_national_check(monkeypatch):
    labels = [z[3:] for z in ZONES]
    frame = pd.DataFrame([[1.] * 7 + [7.]], columns=[*labels, "Italy"])
    monkeypatch.setattr(terna, "_workbook", lambda *_: (None, {}))
    monkeypatch.setattr(terna, "_quarters", lambda *_: frame.copy())
    assert list(terna.demand(None, None)[0]) == list(ZONES)
    frame["Italy"] = 6.
    with pytest.raises(ValueError, match="reconcile"):
        terna.demand(None, None)


def test_terna_receipt_binds_query_bytes_and_date(tmp_path):
    path, receipt, params = terna._request(tmp_path, "TotalLoad")
    path.parent.mkdir()
    raw = b"not a workbook"
    path.write_bytes(raw)
    record = {"source": terna.SOURCE, "parameters": params, "url": terna.SOURCE + "?" + urlencode(params),
              "retrieved_utc": "2026-04-01T10:00Z", "status": 200, "length": len(raw),
              "sha256": hashlib.sha256(raw).hexdigest()}
    for invalid in [{"url": record["url"] + "&filterYear=2027"}, {"status": 500}, {"sha256": "0"*64},
                    {"retrieved_utc": "2026-04-01"}, {"parameters": {**params, "filterMonth": "4"}}]:
        receipt.write_text(json.dumps({**record, **invalid}))
        with pytest.raises(ValueError, match="Unverified"):
            terna._workbook(tmp_path, "TotalLoad")


def test_sacoi_bottleneck_is_directional_and_never_uses_an_absent_leg():
    a, b = sorted(SACOI)
    matrix = pd.DataFrame({(a, TRANSIT): [4, 5], (TRANSIT, b): [3, 10],
                           (b, TRANSIT): [1, 2], (TRANSIT, a): [5, 1]})
    reverse, forward = _bounds(matrix, [(b, a)])
    assert reverse.iloc[:, 0].tolist() == [1, 1]
    assert forward.iloc[:, 0].tolist() == [3, 5]
    with pytest.raises(ValueError, match="Missing"):
        _bounds(matrix.iloc[:, 1:], [(a, b)])
    for value in (np.nan, -1, np.inf):
        bad = matrix.astype(float)
        bad.iloc[0, 0] = value
        with pytest.raises(ValueError, match="capacity"):
            _bounds(bad, [(a, b)])


def test_technology_allocation_preserves_available_mw_and_price():
    index = pd.date_range("2026-03-23", periods=2, freq="15min", tz="UTC")
    history = SimpleNamespace(
        offers=pd.DataFrame({"area": ["IT", "AT"], "fuel": ["Solar", "Other"], "price": [4, 50]},
                            index=["IT/Solar", "AT/Other"]),
        available=pd.DataFrame({"IT/Solar": [50., 70.]}, index=index))
    shares = pd.DataFrame({"fotovoltaico": [.2, .8, 0, 0, 0, 0, 0]}, index=ZONES)
    offers, available = _offers(history, shares)
    assert offers.area.tolist() == list(ZONES[:2])
    assert offers.price.eq(4).all()
    assert available.sum(axis=1).tolist() == [50., 70.]
    assert available.iloc[0].tolist() == [10., 40.]
    for altered in [shares * .9, shares.iloc[:-1], pd.concat([shares, shares.iloc[-1:]])]:
        with pytest.raises(ValueError, match="allocation"):
            _offers(history, altered)


def test_transit_node_never_receives_site_load_and_retains_country():
    buses = pd.DataFrame({"area": ["IT-Sicily", "IT-Sicily", "IT-Sardinia"], "country": ["IT", "IT", "FR"],
                          "is_ac": [True, True, False], "transit_only": [False, True, True],
                          "x": [1., 2., 3.], "y": [4., 5., 6.], "voltage": [380, 380, 200]},
                         index=["site", MESSINA, CORSICA])
    links = pd.DataFrame({"bus0": ["site"], "bus1": [MESSINA], "kind": ["lines"]})
    grid = Grid(buses, links, {})
    _verify_transit(grid, MESSINA, "lines", {"site": 1})
    with pytest.raises(ValueError, match="topology"):
        _verify_transit(grid, MESSINA, "lines", {"site": 2})
    assert bus_weights(grid).to_dict() == {"site": 1}
    control = _control_grid(grid)
    assert control.buses.at[CORSICA, "country"] == "FR"
    assert grid.buses.at[CORSICA, "area"] == "IT-Sardinia"
    assert bus_weights(control).to_dict() == {"site": 1}


def test_paired_model_exchanges_check_interval_limits_and_flow_orientation(tmp_path):
    study = pd.date_range("2026-03-23", periods=2, freq="15min", tz="UTC")
    a, b = "IT-Calabria", "IT-Sicily"
    key = f"{a}--{b}"
    reverse = pd.DataFrame({key: [2., 5.]}, index=study)
    forward = pd.DataFrame({key: [3., 1.]}, index=study)
    rows = []
    for i, t in enumerate(study):
        for remote in ["AT", "CH", "FR", "GR", "ME", "SI"]:
            rows.append([t, remote, "IT-North", remote + "--IT-North", 2, remote in {"CH", "ME"}, -9, 9])
        rows.append([t, a, b, key, [3, -5][i], False, -reverse.at[t, key], forward.at[t, key]])
    table = pd.DataFrame(rows, columns=["utc_start", "origin", "destination", "border", "simulated_exchange_mw",
                                        "fixed_trade", "lower_mw", "upper_mw"])
    def check():
        table.to_csv(tmp_path / "border_exchanges.csv", index=False)
        return _model_exchanges(tmp_path, study, [(b, a)], (reverse, forward), True)
    schedule, external = check()
    assert schedule[b, a].tolist() == [-3., 5.]
    assert external.FR.tolist() == [-2., -2.]
    assert _cut_scores(schedule, -schedule, [(b, a)])["mae_mw"] == 8
    table.loc[6, "simulated_exchange_mw"] = 4
    with pytest.raises(ValueError, match="Out-of-range"):
        check()
    table.loc[6, "upper_mw"] = 4
    with pytest.raises(ValueError, match="directional"):
        check()


def test_mismatched_cases_cannot_be_compared():
    case = {"market_input_manifest_sha256": "abc", "offer_case": "reference"}
    with pytest.raises(ValueError, match="offer_case"):
        _common_settings(case, {**case, "offer_case": "modified"})


def test_generation_scale_compares_power_and_energy_on_calibration_only():
    demand = pd.Series([25000., 29000.])
    exports = pd.Series([-5000., -4000.])
    generation = pd.Series([20., 25.])
    errors = terna._generation_scale(demand, exports, generation)
    assert errors["GW"] == 0 and errors["GWh_per_quarter"] == 67500
    with pytest.raises(ValueError, match="average GW"):
        terna._generation_scale(demand, exports, generation / 4)
    with pytest.raises(ValueError, match="aligned"):
        terna._generation_scale(demand, exports, generation.iloc[::-1])


def test_net_statistics_reject_duplicates_incomplete_regions_and_future_years():
    spec, _ = read_registry(REGISTRY)
    sample = pd.DataFrame([[2024, "Netta", "Lazio", "Roma", "Eolico", 5.],
                           [2024, "Lorda", "Lazio", "Roma", "Eolico", 6.]],
                          columns=["Anno", "Tipo capacità", "Regione", "Provincia", "Fonte", "Potenza efficiente (MW)"])
    for bad in [sample, pd.concat([sample, sample]), sample.assign(Anno=2026)]:
        with pytest.raises(ValueError):
            terna._annual_shares(bad, spec, "GenerationPlants")
    spec["regions"]["IT-Centre-North"].append("Umbria")
    with pytest.raises(ValueError, match="regions"):
        terna._annual_shares(sample, spec, "GenerationPlants")
