from datetime import date

from openpyxl.utils.datetime import to_excel
import pytest

from scripts import formation_commodities as inputs


def test_only_complete_gas_days_in_the_six_allowed_windows():
    periods = inputs.windows()
    assert set(periods) == set(inputs.GAS_RECEIPTS)
    assert periods["may"][0] == date(2026, 5, 11)
    assert periods["july"][-1] == date(2026, 7, 4)
    for days in periods.values():
        assert [d.weekday() for d in days] == list(range(6))


def test_quote_selection_matches_date_before_parsing_values():
    days = inputs.windows()["march"]
    selected, excluded = [int(to_excel(day)) for day in days[:2]]
    row = f'<row r="7"><c r="B7" t="n"><v>{selected}.0</v></c></row>'.encode()
    corrupt = f'<row r="8"><c r="B8" t="n"><v>{excluded}.0</v></c><ignored/></row>'.encode()
    other = f'<row r="9"><c r="B9" t="n"><v>{selected}1.0</v></c></row>'.encode()
    assert list(inputs.selected_rows(corrupt+row+other, [days[0]])) == [(days[0], row)]
    for forbidden in (date(2026, 4, 17), date(2027, 1, 4), date(2026, 3, 22)):
        with pytest.raises(ValueError, match="Unregistered"):
            list(inputs.selected_rows(b"", [days[0], forbidden]))


def test_native_headers_units_and_ranges_cannot_silently_change():
    xml = '<row r="6">'+''.join(f'<c r="{k}6" t="s"><v>{i}</v></c>' for i, k in enumerate("BCDEFGHIJKL"))+'</row>'
    assert inputs.cells(xml.encode(), inputs.HEADER) == inputs.HEADER
    with pytest.raises(ValueError, match="Malformed"):
        inputs.cells(xml.replace('t="s"', 't="b"').encode(), inputs.HEADER)
    with pytest.raises(ValueError, match="Malformed"):
        inputs.cells(xml.replace('r="G6"', 'r="C6"').encode(), inputs.HEADER)


def test_wrong_gas_or_auction_receipt_fail_before_opening_snapshots(tmp_path):
    days = inputs.windows()["march"]
    folder = tmp_path/"g02/the"/f"{days[0]}_{days[-1]}"
    folder.mkdir(parents=True)
    (folder/"manifest.json").write_text("{}")
    with pytest.raises(ValueError, match="Different source receipt"):
        inputs.gas(tmp_path, "march", days)
    (tmp_path/"eex").mkdir()
    (tmp_path/"eex/commodity-audit.json").write_text("[]")
    with pytest.raises(ValueError, match="Different source receipt"):
        inputs.carbon(tmp_path)
