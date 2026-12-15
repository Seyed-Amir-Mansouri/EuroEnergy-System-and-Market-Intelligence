"""Preserve supply, demand and headroom while changing Swiss geography."""

import numpy as np
import pandas as pd
import pytest

from euroenergy.swiss_allocation import BASE_OFFER, nuclear_shares


def test_capped_units_use_only_available_capacity_and_share_a_bus():
    labels = pd.Index(["a", "b", "c"])
    base = np.array([.5, 0., .5])
    assets = pd.DataFrame({"bus": ["b", "b", "a"]}, index=["one", "two", "three"])
    caps = pd.DataFrame([[300., 200., 400.], [0., 0., 0.], [0., 1100., 1400.]], columns=assets.index)
    weights, fallback = nuclear_shares(assets, caps, labels, "bus", base)
    assert np.allclose(weights.sum(axis=1), 1.) and np.all(weights >= 0.)
    assert weights[0, 1]*BASE_OFFER == pytest.approx(500.)
    assert fallback[0]*BASE_OFFER == pytest.approx(BASE_OFFER-900.)
    assert np.array_equal(weights[1], base) and fallback[1] == 1.
    assert weights[2, 1] == pytest.approx(1100./2500.)
    assert fallback[2] == pytest.approx(0.)
    with pytest.raises(ValueError, match="schedules"):
        nuclear_shares(assets, caps[assets.index[::-1]], labels, "bus", base)
    with pytest.raises(ValueError, match="Unmatched"):
        nuclear_shares(assets, caps, pd.Index(["a", "b2", "c"]), "bus", base)
    with pytest.raises(ValueError, match="schedules"):
        nuclear_shares(assets, -caps, labels, "bus", base)
