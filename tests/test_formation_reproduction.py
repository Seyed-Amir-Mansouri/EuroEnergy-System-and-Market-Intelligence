import numpy as np
import pandas as pd
import pytest

from euroenergy.bidding_zones import BIDDING_ZONE_EIC
from scripts.formation_reproduction import NORWAY, nomination, prior_matrix, reconstruct


START = pd.Timestamp("2026-03-23T00:00Z")


def prior_rows():
    times = pd.date_range(end=START, periods=673, freq="15min")[:-1]
    keys = pd.MultiIndex.from_product([times, NORWAY], names=["utc_start", "area"])
    rows = keys.to_frame(index=False)
    return rows.assign(utc_end=rows.utc_start+pd.Timedelta(minutes=15), unit="EUR/MWh", native_minutes=15,
                       sequence="unnumbered", bidding_zone_eic=rows.area.map(BIDDING_ZONE_EIC),
                       value=np.arange(len(rows), dtype=float)-1500)


def test_only_five_b12_bids_change_using_exact_even_medians():
    prior = prior_matrix(prior_rows().iloc[::-1], START)
    assert prior.shape == (672, 5)
    areas = [*reversed(NORWAY), "NO1"]
    offers = pd.DataFrame(dict(area=areas, fuel=["Hydro water reservoir"]*5+["Wind onshore"], country="NO"),
                          index=[z+"/B12" for z in areas[:-1]]+["NO1/B19"])
    reference = np.full((672, 6), 90.)
    reference[:, -1] = -2.
    capacity = np.ones_like(reference)
    result = reconstruct(offers, reference, capacity, prior)
    np.testing.assert_array_equal(result[:, :-1], np.tile(np.median(prior, axis=0)[::-1], (672, 1)))
    np.testing.assert_array_equal(result[:, -1], -2.)
    np.testing.assert_array_equal(reference[:, 0], 90.)
    offers.loc["NO1/B12", "area"] = "NO2"
    with pytest.raises(ValueError, match="geography"):
        reconstruct(offers, reference, capacity, prior)


@pytest.mark.parametrize("column,value", [
    ("area", "SE1"), ("bidding_zone_eic", BIDDING_ZONE_EIC["NO3"]), ("native_minutes", 60),
    ("unit", "NOK/MWh"), ("sequence", "1"), ("value", np.nan), ("utc_end", START), ("utc_start", START),
])
def test_bad_delivery_cell_or_ambiguous_source_fails(column, value):
    data = prior_rows()
    data.loc[0, column] = value
    with pytest.raises(ValueError):
        prior_matrix(data, START)


def test_no_extra_or_missing_or_duplicate_cells_or_trial_dates():
    rows = prior_rows()
    for changed in [rows.iloc[1:], pd.concat([rows, rows.iloc[:1]]), pd.concat([rows.iloc[:-1], rows.iloc[:1]])]:
        with pytest.raises(ValueError, match="Mismatched"):
            prior_matrix(changed, START)
    for day in ("2026-04-13", "2026-05-11", "2027-01-04", "2027-01-18"):
        with pytest.raises(ValueError, match="holdout|Reserved"):
            prior_matrix(rows, pd.Timestamp(day, tz="UTC"))
    assert nomination()["eligible_to_score"] is False
