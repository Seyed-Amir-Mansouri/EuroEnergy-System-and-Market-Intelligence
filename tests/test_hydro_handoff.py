"""G04 closure evidence must preserve the direction, time and physical source of regional changes."""

from collections import defaultdict
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile

import numpy as np
import pytest
from scipy.sparse import csr_matrix

from scripts.hydro_comparison import attribute
from scripts.hydro_displacement import connections, explain, offsets, trace
from scripts.hydro_handoff import daily_errors, selected_paths
from scripts.hydro_reference import ARCHIVE, CONFIG


def example():
    meta = dict(market=dict(areas=["A", "B"], offers={"generator": "A"}, corridors={"AB": ["A", "B"]}),
                storage={"lake": dict(area="A")})
    old = {field: np.zeros((192, 1)) for field in ("generation", "exchange", "charge", "discharge")}
    old.update(unserved=np.zeros((192, 2)))
    old["unserved"][:2] = [[0., 3.], [2., 0.]]
    old["generation"][0] = 1.
    new = {k: v.copy() for k, v in old.items()}
    new["unserved"][:2] = [[5., 0.], [0., 1.]]
    new["generation"][0] = 0.
    new["charge"][0] = 1.
    new["discharge"][1] = 1.
    new["exchange"][:2] = [[3.], [-1.]]
    new["unserved"][96:] = 9999.
    return meta, old, new


def archive(path, values):
    data = BytesIO()
    np.savez(data, **values)
    with ZipFile(path, "w") as file:
        file.writestr("windows/1.npz", data.getvalue())
    return path


def test_private_trace_matches_independent_daily_attribution(tmp_path):
    meta, old, new = example()
    source = csr_matrix([[1.], [0.]])
    book = SimpleNamespace(offers=source, sites=source, incidence=csr_matrix([[-1.], [1.]]))
    rows, _ = attribute(book, {k: v[:96] for k, v in old.items()}, {k: v[:96] for k, v in new.items()})
    by_area = {name: {k: v[i] for k, v in rows.items()} for i, name in enumerate(["A", "B"])}
    base = dict(unmet_mwh=np.array([[.5, .75]]), shortage_hours=np.array([[.25, .25]]))
    trial = dict(unmet_mwh=np.array([[1.25, .25]]), shortage_hours=np.array([[.25, .25]]),
                 **{k: v[None, :] for k, v in rows.items()})
    report = explain(archive(tmp_path/"a.zip", old), archive(tmp_path/"b.zip", new),
                     tmp_path, meta, base, trial, np.array([.5]), by_area)
    assert report["changed_area_quarters"] == 4
    a = report["regional"]["A"]
    assert a["higher"]["contributions_mwh"] == dict(generation={"generator": .25}, imports={"AB": .75},
                                                    release={}, pumping={"lake": .25})
    assert a["lower"]["contributions_mwh"]["release"] == {"lake": -.25}
    assert report["regional"]["B"]["lower"]["contributions_mwh"]["imports"] == {"AB": -.75}
    shift = report["offsets"]
    assert shift["offset_same_quarter_mwh"] == 1.
    assert shift["offset_across_quarters_mwh"] == .25
    assert shift["net_increase_mwh"] == .25
    assert shift["system_higher_mwh"] == .5 and shift["system_lower_mwh"] == .25
    with np.load(tmp_path/"events.npz", allow_pickle=False) as data:
        assert data["events"]["quarter"].tolist() == [0, 0, 1, 1]
        assert data["events"]["system_change_mw"].tolist() == [2., 2., -1., -1.]
        assert data["offsets_mw"].shape == (96, 2)


def test_trace_rejects_counterfeit_contributions_and_negative_gross_changes():
    meta, old, new = example()
    new["charge"][0] = 0.
    with pytest.raises(ValueError, match="quarter attribution"):
        trace(0, old, new, connections(**meta), defaultdict(list))
    with pytest.raises(ValueError, match="offset"):
        offsets(np.array([[1., -1.]]))


def test_equal_endpoints_do_not_mask_broken_stock_carry():
    water = dict(opening_mwh=np.array([[1.], [2.]]), closing_mwh=np.array([[1.], [2.]]),
                 natural_inflow_mwh=0., stored_charge_mwh=0., release_mwh=0., spill_mwh=0.)
    with pytest.raises(ValueError, match="day transition"):
        daily_errors(water, {})


def test_unmet_target_forces_reference_even_when_candidate_improves(tmp_path):
    plan = dict(start="first", end_exclusive="last", quarters=844224, threshold_mwh=5.)
    reference = dict(unserved_mwh=10., scenario_sha256="old", archive_sha256="a", index_sha256="i")
    summary = dict(market_unserved_mwh=5.1, scenario_sha256="new")
    primary = dict(control_mwh=10., challenge_mwh=5.1, threshold_mwh=5., saved_mwh=10.-5.1,
                   improvement_fraction=(10.-5.1)/10., met=False, selected="control", qualification="pending",
                   scope="planning engineering only")
    output = dict(goal="G05", activated=False, dispatch=ARCHIVE.as_posix(), inputs=CONFIG.as_posix(),
                  configuration="old", archive="a", index="i", start="first", end_exclusive="last", quarters=844224)
    selected_paths(tmp_path, output, plan, primary, summary, reference, {})
    with pytest.raises(ValueError, match="Incorrect"):
        selected_paths(tmp_path, {**output, "configuration": "new"}, plan, primary, summary, reference, {})
    with pytest.raises(ValueError, match="Decision"):
        selected_paths(tmp_path, {**output, "activated": True}, plan, primary, summary, reference, {})
