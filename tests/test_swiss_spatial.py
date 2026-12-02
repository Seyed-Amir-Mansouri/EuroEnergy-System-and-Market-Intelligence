import pandas as pd
import pytest

from euroenergy.swiss_spatial import _group_weights, _match_cantons


def test_canton_allocation_preserves_group_share_and_falls_back_for_missing_substations():
    points = pd.DataFrame({"x": [1.0, 3.0, 10.0], "y": [1.0, 3.0, 10.0]}, index=["inside", "hole", "outside"])
    geojson = {"type": "FeatureCollection", "features": [{
        "properties": {"canton": "AG"},
        "geometry": {"type": "Polygon", "coordinates": [
            [[0, 0], [8, 0], [8, 8], [0, 8], [0, 0]],
            [[2, 2], [4, 2], [4, 4], [2, 4], [2, 2]],
        ]},
    }]}
    membership = _match_cantons(points, geojson)
    assert membership.dropna().to_dict() == {"inside": "AG"}
    base = pd.Series(1 / 3, index=points.index)
    metered = pd.DataFrame({"AG": [60, 40], "AI, AR": [30, 50], "across cantons": [10, 10]}, dtype=float)
    weights, fallback = _group_weights(metered, membership, base)
    assert weights.sum(axis=1).tolist() == pytest.approx([1.0, 1.0])
    assert weights.loc[0].tolist() == pytest.approx([0.6 + 0.4 / 3, 0.4 / 3, 0.4 / 3])
    assert weights.loc[1].tolist() == pytest.approx([0.6, 0.2, 0.2])
    assert fallback == pytest.approx(0.5)
