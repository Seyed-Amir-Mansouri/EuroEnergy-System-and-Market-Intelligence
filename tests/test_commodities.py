import hashlib
import json
from io import BytesIO
from zipfile import ZipFile

import numpy as np
import pandas as pd
import pytest

from euroenergy import tyndp_hydrogen, tyndp_kpi, tyndp_reference, tyndp_supply
from euroenergy.the_gas import import_the_gas_prices
from euroenergy.tyndp_costs import (
    BLEND_COMPONENTS, CARBON, MODEL_FUELS, REFERENCE_FUELS, SOURCE_FILES, read_tyndp_cost_inputs,
)
from euroenergy.tyndp_reference import YEARS


def test_source_prosumer_and_ev_load_uses_zonal_fleet_and_grid_efficiencies(monkeypatch):
    rows = {
        "EV_ETM_DATA": [("DK", "Passenger", 2040, "NT", 1, 1, 1), ("GB", "Passenger", 2040, "NT", 1, 1, 0.1)],
        "EV_MARKET_ZONE_SHARES": [("Passenger EVs", "DK", "DKW1", 2040, 0.25),
                                  ("Passenger EVs", "DK", "DKE1", 2040, 0.75)],
        "EV_MISC_PARAMETERS": [(2040, 100, 50, 70, 30)],
        "EV_CHARGING STATIONS": [("All", 2040, "Prosumer", 7.4, 7.4, 80),
                                  ("All", 2040, "Street", 16, 16, 50)],
        "EV_FLEX_SHARE": [("DKW1", 2040, "All", 20), ("DKE1", 2040, "All", 40)],
        "DRIVING_PROFILES": [(hour, 1, 2) for hour in range(1, 25)],
    }
    monkeypatch.setattr(tyndp_reference, "_ev_source_table",
                        lambda path, name, columns: pd.DataFrame(rows[name], columns=columns))
    nodes = {"DKW1": "onshore", "DKE1": "onshore", "UK00": "onshore"}
    native = {"DKW1": np.ones(8760), "DKE1": np.full(8760, 2.0)}
    market = {"DKW1": np.full(8760, 50_000 / 8760), "DKE1": np.full(8760, 100_000 / 8760)}
    home = {"DKW1": np.full(8760, 100_000 / 8760), "DKE1": np.full(8760, 300_000 / 8760)}
    residential = {}
    load, receipt = tyndp_reference._source_prosumer_and_ev_load(
        "electric-vehicle.zip", 2040, nodes, native, market, home, residential_profiles=residential,
    )
    assert set(load) == {"DKW1", "DKE1"}
    assert receipt["unallocated_fleet_battery_mwh"] == {"GB": 100_000}
    for zone, flexible in (("DKW1", 50_000), ("DKE1", 300_000)):
        fixed_load = native[zone] + market[zone] / 0.5 + home[zone] / 0.8
        charge = load[zone] - fixed_load
        assert charge.sum() == pytest.approx(flexible * (0.7 / 0.8 + 0.3 / 0.5))
        residential_ev = residential[zone] - native[zone] - home[zone] / 0.8
        assert residential_ev.sum() == pytest.approx(flexible * 0.7 / 0.8)
        assert (load[zone] - residential[zone]).sum() == pytest.approx(market[zone].sum() / 0.5 + flexible * 0.3 / 0.5)
        assert receipt["nodes"][zone]["flexible_ev_battery_mwh"] == flexible
        assert receipt["nodes"][zone]["fixed_ev_battery_mwh_minus_fleet_expectation"] == pytest.approx(-50_000)
        assert len(charge) == 8760
        assert charge[0] == pytest.approx(2 * charge[24])
        assert charge[(31 + 28 + 2) * 24] == pytest.approx(2 * charge[(31 + 28 + 1) * 24])


def test_tyndp_electrolyzer_links_keep_the_ratings_and_hydrogen_destinations(tmp_path):
    workbook = pytest.importorskip("openpyxl").Workbook()
    workbook.active.title = "TEMPLATE"
    workbook.active.append(("YEAR", "SCENARIO", "NODE_FROM", "NODE_TO", "LINE_NAME", "MAX_FLOW [MW]",
                            "LOSS_INCREMENT", "WHEELING_CHARGE [€/MWh]"))
    workbook.active.append((2040, "All", "DE00", "DEh2", "early", 700, 0.29, 0.33))
    workbook.active.append((2050, "All", "DE00", "DEh2", "north", 600, 0.26, 0.33))
    workbook.active.append((2050, "All", "DE00", "DEh2S", "south", 900, 0.26, 0.33))
    source = tmp_path / "P2G.zip"
    payload = BytesIO()
    workbook.save(payload)
    with ZipFile(source, "w") as archive:
        archive.writestr("P2G/P2G_emarket_template.xlsx", payload.getvalue())

    links = tyndp_reference._electrolyzer_links(source, 2050)
    assert links.node.tolist() == ["DE00", "DE00"]
    assert links.hydrogen_node.tolist() == ["DEh2", "DEh2S"]
    assert (links.capacity_mw * (1 - links.loss_fraction)).sum() == pytest.approx(1110)
    assert links.wheeling_charge_eur_per_mwh.tolist() == [0.33, 0.33]


def test_shared_renewables_supply_hydrogen_using_input_mw_and_conversion_losses(tmp_path, monkeypatch):
    source = tmp_path / "SRES.zip"
    inside = "SRES/2050/SRES_DEh2_2050_SumGenH2.csv"
    outside = "SRES/2050/SRES_EGh2_2050_SumGenH2.csv"
    profile = ("metadata\n" * 10 + "Date,Hour,WS092\n"
               + "".join(f"{date},{hour},{120 if i == 0 else 40}\n"
                         for i, (date, hour) in enumerate(tyndp_reference.SOURCE_CLOCK)))
    with ZipFile(source, "w") as archive:
        archive.writestr(inside, profile)
        archive.writestr(outside, profile)
    monkeypatch.setattr(tyndp_hydrogen, "_source_rows", lambda *args, **kwargs: [
        (2050, "All", "DE00_SRES_P2G", "DEh2", "internal", 100, 0.26, 0.33),
        (2050, "All", "EG00_SRES_P2G", "EGh2", "external", 100, 0.26, 0.33),
    ])
    offers, unpaired = tyndp_hydrogen._shared_renewable_hydrogen(source, "P2G.zip", 2050, "WS092", {"H2:DEh2"})
    assert unpaired == [outside]
    assert set(offers) == {"internal"}
    destination, available, cost = offers["internal"]
    assert (destination, cost) == ("DEh2", 0.33)
    assert len(available) == 8760
    assert available[:2] == pytest.approx([74, 29.6])


def test_hybrid_heat_keeps_separate_hydrogen_boiler_paths(tmp_path, monkeypatch):
    source = {
        "Line-data/WHEELING_CHARGES.xlsx": [("A", 12, 0)],
        "Heat/HHP_H2_HEATPUMPS.xlsx": [(2050, "A", "ARETE", "A_HH2", "H2", "pump H2", 99999, "All")],
        "Heat/HHP_CH4_HEATPUMPS.xlsx": [(2050, "A", "ARETE", "A_HCH4", "CH4", "pump CH4", 99999, "All")] * 2,
        "Heat/HHP_H2_BOILERS.xlsx": [(2050, "A", "ARETE", node, "A_HH2", "H2", f"{node} boiler", 99999, 1.1, "All")
                                    for node in ("North", "South", "Outside")],
        "Heat/HHP_CH4_BOILERS.xlsx": [(2050, "A", "ARETE", "Methane_Heat", "A_HCH4", "CH4", "CH4 boiler", 99999, 1.1, "All")],
    }
    profiles = {
        "Demand/2050/Thermal_energy_Hydrogen_2050.xlsx": {"pump H2": [3.6, 7.2]},
        "Demand/2050/Thermal_energy_Methane_2050.xlsx": {"CH4 boiler": [3.6, 7.2], "unpaired boiler": [7.2, 0]},
        "Heat/COP_2050.xlsx": {"A": [2.49998, 3.00001]},
    }
    monkeypatch.setattr(tyndp_hydrogen, "_source_rows", lambda _, member, *args, **kwargs: source[member])
    monkeypatch.setattr(tyndp_hydrogen, "_weather_demand", lambda _, member, *args, **kwargs: profiles[member])
    (tmp_path / "Heat.zip").write_bytes(b"fixture")
    profile = {field: {} for field in ("demand_mw", "available_mw", "offer_eur_per_mwh", "lower_mw", "upper_mw")}
    market = {"areas": ["A", "H2:North", "H2:South"], "hydrogen_areas": ["H2:North", "H2:South"],
              "offers": {}, "conversion_links": {}, "corridors": {}}
    config = {"name": "case", "basis": "fixture", "market": market, "technology": {}, "profiles": {"2050": profile}}

    receipt = tyndp_hydrogen._add_hybrid_heat(config, tmp_path, 2050, "WS092", 15.0)

    assert market["corridors"]["heat:boiler:North boiler"] == ["H2:North", "heat:A_HH2"]
    assert market["corridors"]["heat:boiler:South boiler"] == ["H2:South", "heat:A_HH2"]
    assert receipt["unmatched_boiler_paths"] == {"Outside boiler": "H2:Outside"}
    assert receipt["unmapped_heat_demands"]["unpaired boiler"]["demand_mwh_heat"] == 2.0
    assert market["offers"] == {"heat:boiler:CH4 boiler": "heat:A_HCH4"}
    assert profile["offer_eur_per_mwh"]["heat:boiler:CH4 boiler"] == pytest.approx(59.4)
    assert config["conversion_factors_by_profile"]["2050"] == {"heat:pump:A_HH2": [2.5, 3.0], "heat:pump:A_HCH4": [2.5, 3.0]}


def _gas_entry(tmp_path, name, records, when):
    entries = "".join(
        f"<PricesEnergyImbalance><Gasday>{day}</Gasday><Unit>EUR/MWh</Unit>"
        f"<VTPDailyAveragePrice>{value}</VTPDailyAveragePrice></PricesEnergyImbalance>"
        for day, value in records
    )
    content = f"<PricesEnergyImbalance>{entries}</PricesEnergyImbalance>".encode()
    (tmp_path / name).write_bytes(content)
    return {"file": name, "sha256": hashlib.sha256(content).hexdigest(), "snapshot_date": when[:10],
            "available_at_utc": when, "source_ref": "test observation"}


def test_the_preserves_gas_day_dst_and_excludes_late_revision(tmp_path):
    first = _gas_entry(tmp_path, "first.xml", [("2026-03-28", 26.25), ("2026-03-29", "")], "2026-04-01T10:00Z")
    later = _gas_entry(tmp_path, "later.xml", [("2026-03-29", 31)], "2026-04-02T10:00Z")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"captures": [first, later]}), encoding="utf-8")
    output = tmp_path / "export"
    later_path = tmp_path / later["file"]
    later_path.unlink()
    report = import_the_gas_prices(manifest, output, "2026-03-28", "2026-03-30", as_of="2026-04-01T12:00Z")
    frame = pd.read_csv(output / "gas_index.csv")
    assert report["excluded_captures"] == [str(later_path)]
    assert report["missing_gas_days"] == ["2026-03-30"]
    assert report["gas_days_without_values"] == ["2026-03-29"]
    assert frame.published_at_utc.isna().all()
    assert frame.native_minutes.tolist() == [1380]
    assert pd.to_datetime(frame.gas_day_start_utc, utc=True).iat[0] == pd.Timestamp("2026-03-28T05:00Z")
    assert pd.to_datetime(frame.gas_day_end_exclusive_utc, utc=True).iat[0] == pd.Timestamp("2026-03-29T04:00Z")


def test_the_rejects_revisions_that_conflict_at_one_capture_time(tmp_path):
    captures = [
        _gas_entry(tmp_path, f"index-{value}.xml", [("2026-03-28", value)], "2026-04-01T10:00Z")
        for value in (26, 27)
    ]
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"captures": captures}), encoding="utf-8")
    with pytest.raises(ValueError, match="Conflicting THE revisions"):
        import_the_gas_prices(manifest, tmp_path / "export", "2026-03-28", "2026-03-28")


def _cost_workbooks(tmp_path, openpyxl, *, gas_price=7.2, gas_factor=50):
    costs = openpyxl.Workbook()
    nt = costs.active
    nt.title = "NT"
    nt.append([])
    nt.append([])
    nt.append([])
    nt.append([None, None, None, *YEARS])
    for fuel in sorted(MODEL_FUELS | REFERENCE_FUELS):
        price = gas_price if fuel == "Gas" else 4
        nt.append(["€/net GJ", None, fuel, *([price] * 4)])
    nt.append(["€/ton", None, CARBON, *([100] * 4)])
    for index, value in enumerate(("Shares for gas calculation", *YEARS), start=2):
        nt.cell(row=24, column=index, value=value)
    for label, share in (("Natural gas", 0.5), ("Biomethane", 0.25), ("E-methane", 0.25)):
        nt.append([None, label, *([share] * 4)])
    detail = costs.create_sheet("Gasblend_calculation")
    for row, heading, values in ((11, "Shares", (0.5, 0.25, 0.2, 0.05)), (18, "Gas prices (€/Gj)", (4, 8, 12, 16))):
        for index, value in enumerate((heading, *YEARS), start=2):
            detail.cell(row=row, column=index, value=value)
        for label, value in zip(BLEND_COMPONENTS, values, strict=True):
            detail.append([None, label, *([value] * 4)])
    costs.save(tmp_path / SOURCE_FILES[0])

    common = openpyxl.Workbook()
    common.active.title = "Common Data"
    common.active.cell(row=8, column=6, value="%")
    common.active.cell(row=8, column=8, value="€/MWh")
    emissions = openpyxl.Workbook()
    emissions.active.title = "CO2 emission factor"
    for index, year in enumerate(YEARS, start=6):
        emissions.active.cell(row=3, column=index, value=f"NT{year}")
    emissions.active.cell(row=4, column=5, value="kg / Net GJ")
    shares = emissions.create_sheet("Gas Blend")
    for index, year in enumerate(YEARS, start=4):
        shares.cell(row=3, column=index, value=year)
        shares.cell(row=4, column=index, value=0.5)
    for number in range(1, 28):
        fuel, name = ("Gas", "CCGT new") if number == 1 else ("Hard coal", f"Technology {number}")
        factor = gas_factor if fuel == "Gas" else 100
        common.active.append([None, number, fuel, name, None, 0.5, None, 2])
        emissions.active.append([None, number, fuel, name, 100, *([factor] * 4)])
    common.save(tmp_path / SOURCE_FILES[1])
    emissions.save(tmp_path / SOURCE_FILES[2])


def test_tyndp_costs_check_gas_blend_and_effective_emissions(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    _cost_workbooks(tmp_path, openpyxl)
    prices, common, factors, blend, shares, _ = read_tyndp_cost_inputs(openpyxl.load_workbook, tmp_path)
    assert prices["Gas"] == (7.2,) * 4
    assert shares == (0.5,) * 4
    assert common["Gas", "ccgt new"] == (0.5, 2.0)
    assert factors["Gas", "ccgt new"] == (50,) * 4
    assert len(blend) == 16


@pytest.mark.parametrize(("change", "message"), [
    ({"gas_price": 7.3}, "Gas blend does not reproduce"),
    ({"gas_factor": 52}, "Gas emissions factors do not reproduce"),
])
def test_tyndp_costs_reject_inconsistent_workbooks(tmp_path, change, message):
    openpyxl = pytest.importorskip("openpyxl")
    _cost_workbooks(tmp_path, openpyxl, **change)
    with pytest.raises(ValueError, match=message):
        read_tyndp_cost_inputs(openpyxl.load_workbook, tmp_path)


def test_tyndp_other_non_res_preserves_source_offer_and_adds_reported_carbon(monkeypatch):
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    book.active.title = "Other RES"
    book.active.cell(row=8, column=2, value=0)
    bands = book.create_sheet("Other Non-RES")
    for row, values in {
        8: (None, "Price Band 1", "Price Band 2"),
        9: ("Installed capacity (MW)", 1183.214, 200),
        13: ("Market offer price", 0, 70.65),
        14: ("Avg. Efficiency Ratio", 0.36, 0.49),
        15: ("Avg. CO2 em. factor (ton/MWh)", 0.1539, 0),
        16: ("Start weather scenario", "WS091", "WS091"),
        17: ("End weather scenario", "WS120", "WS120"),
    }.items():
        for column, value in enumerate(values, start=2):
            bands.cell(row=row, column=column, value=value)
    monkeypatch.setattr(tyndp_supply, "_read_hourly", lambda *args: ([100.0], [200.0]))
    emitting, no_emissions = tyndp_supply._other_supply(book, "CZ00", "WS091", 502.74131271)
    assert emitting[:4] == ("CZ00:other-non-res:Price Band 1", "other non-RES", 0, 0.1539)
    assert emitting[4] == pytest.approx(77.371888025)
    assert emitting[5] == [100.0]
    assert no_emissions[2:5] == (70.65, 0.0, 0.0)
    bands.cell(row=15, column=2, value="Avg. CO2 em. factor (kg/GJ)")
    with pytest.raises(ValueError, match="tonnes per MWh of electricity"):
        tyndp_supply._other_supply(book, "CZ00", "WS091", 502.74131271)


@pytest.mark.parametrize("configured_weather", [None, "WS092"])
def test_tyndp_other_non_res_comparison_combines_commits_at_native_hour_resolution(tmp_path, monkeypatch,
                                                                                 configured_weather):
    scenario = tmp_path / "scenario"
    scenario.mkdir()
    inputs = tmp_path / "inputs.json"
    config = {"market": {"offers": {"band": "CZ00", "wind": "CZ00"}},
              "technology": {"band": "other non-RES", "wind": "wind"}}
    if configured_weather:
        config["weather_scenarios"] = {"2050": configured_weather}
    inputs.write_text(json.dumps(config), encoding="utf-8")
    expected_weather = configured_weather or "WS091"
    (scenario / "summary.json").write_text(json.dumps({
        "export_format": "window_archive_v1", "scenario_sha256": hashlib.sha256(inputs.read_bytes()).hexdigest(),
        "start": "2050-01-01T00:15Z", "end_exclusive": "2050-01-01T02:15Z", "areas": ["CZ00"],
        "intervals": 8, "solved_windows": 2,
    }), encoding="utf-8")
    pd.DataFrame({"utc_start": ["2050-01-01T00:15Z", "2050-01-01T01:15Z"], "intervals": [4, 4], "window": [1, 2]}).to_csv(
        scenario / "window_index.csv", index=False,
    )
    with ZipFile(scenario / "scenario_windows.zip", "w") as archive:
        windows = [
            ([2, 4, 6, 8], [0, -5, -10, 80], [100, 0, 0, 0]),
            ([12, 16, 24, 200], [120, 140, 100, 2600], [12, 0, 4, 80]),
        ]
        for index, (generation, prices, unserved) in enumerate(windows, start=1):
            binary = BytesIO()
            np.savez(binary, generation=np.column_stack([generation, [500] * 4]), demand=np.ones((4, 1)),
                     unserved=np.array(unserved).reshape(-1, 1), price=np.array(prices).reshape(-1, 1))
            archive.writestr(f"windows/{index}.npz", binary.getvalue())
    reference = tmp_path / "official_hourly.npz"
    prices = np.zeros(8760)
    prices[:3] = [-5, 100, 2800]
    unserved = np.full(8760, 10.0)
    unserved[1] = 7
    np.savez(reference, **{
        "CZ00:other_non_res_output": np.full(8760, 20), "SK00:other_non_res_output": np.zeros(8760),
        "CZ00:native_load": np.full(8760, 4), "CZ00:price": prices,
        "CZ00:unserved": unserved, "SK00:unserved": np.zeros(8760),
    })
    reference_receipt = tmp_path / "summary.json"
    reference_receipt.write_text(json.dumps({"year": 2050, "weather_scenario": expected_weather}), encoding="utf-8")
    workbook = tmp_path / "kpi.xlsx"
    workbook.touch()
    def official_kpis(path, year, weather):
        assert (path, year, weather) == (workbook, 2050, expected_weather)
        return {}

    monkeypatch.setattr(tyndp_kpi, "_official_kpis", official_kpis)
    output = tmp_path / "comparison"
    result = tyndp_kpi.compare_tyndp_kpis(scenario, inputs, workbook, 2050, output,
                                         hourly_reference=reference, overlap_only=True, price_error_breakdown=True)
    assert result["weather_scenario"] == expected_weather
    assert result["other_non_res_hourly_reference"]["unmatched_published_zones"] == ["SK00"]
    assert result["other_non_res_hourly_reference"]["complete_hours_per_matched_zone"] == 1
    assert pd.read_csv(output / "other_non_res_hourly_comparison.csv").iloc[0].to_dict() == {
        "zone": "CZ00", "hours": 1, "modeled_mwh": 15, "published_mwh": 20, "mae_mw": 5,
    }
    breakdown = result["native_load_price_error_breakdown"]
    assert breakdown["complete_utc_hours"] == 1
    assert breakdown["complete_hour_native_load_mwh"] == 4
    assert breakdown["quarter_mae_on_complete_hours_eur_per_mwh"] == 20
    assert breakdown["native_hour_mae_eur_per_mwh"] == 10
    by_zone = pd.read_csv(output / "native_load_price_error_by_zone.csv").iloc[0]
    assert by_zone.native_load_weighted_mae_eur_per_mwh == 36.25
    assert by_zone.mean_error_eur_per_mwh == -20.0
    assert by_zone.complete_hour_native_load_mwh == 4
    assert by_zone.quarter_mae_on_complete_hours_eur_per_mwh == 20
    assert by_zone.native_hour_mae_eur_per_mwh == 10
    by_band = pd.read_csv(output / "native_load_price_error_by_band.csv").set_index("published_price_band_eur_per_mwh")
    assert by_band.absolute_error_eur.to_dict() == {"below_0": 10, "100_to_250": 80, "2800_and_above": 200}
    adequacy = result["unserved_energy_hourly_reference"]
    assert adequacy["modeled_areas_by_zone"] == {"CZ00": ["CZ00"]}
    assert adequacy["unmatched_published_zones"] == ["SK00"]
    assert adequacy["complete_hours_per_matched_zone"] == 1
    expected = {"zone": "CZ00", "hours": 1, "modeled_mwh": 4, "published_mwh": 7, "mae_mw": 3,
                "modeled_shortfall_hours": 1, "published_shortfall_hours": 1}
    assert pd.read_csv(output / "unserved_energy_hourly_comparison.csv").iloc[0].to_dict() == expected

    bounded = tmp_path / "bounded"
    result = tyndp_kpi.compare_tyndp_kpis(scenario, inputs, workbook, 2050, bounded, hourly_reference=reference,
                                         start="2050-01-01T01:00Z", end="2050-01-01T02:00Z")
    assert result["matched_quarters"] == result["scenario_quarters"] == 4
    assert result["matched_eu27_native_load_weighted_price"]["mae_eur_per_mwh"] == 20
    assert result["modeled"]["EU27"]["unserved_mwh"] == 4
    assert pd.read_csv(bounded / "unserved_energy_hourly_comparison.csv").iloc[0].to_dict() == expected
    with pytest.raises(ValueError, match="within the UTC planning year"):
        tyndp_kpi.compare_tyndp_kpis(scenario, inputs, workbook, 2050, bounded,
                                    start="2049-12-31T23:45Z", end="2050-01-01T01:00Z")
    with pytest.raises(ValueError, match="comparison requests WS106"):
        tyndp_kpi.compare_tyndp_kpis(scenario, inputs, workbook, 2050, bounded, overlap_only=True, weather="WS106")
    reference_receipt.write_text(json.dumps({"year": 2050, "weather_scenario": "WS106"}), encoding="utf-8")
    with pytest.raises(ValueError, match="different planning year or weather scenario"):
        tyndp_kpi.compare_tyndp_kpis(scenario, inputs, workbook, 2050, bounded,
                                    overlap_only=True, hourly_reference=reference)
