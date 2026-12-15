import hashlib
import json

import pandas as pd
import pytest

from euroenergy import mauranger_archive
from euroenergy.cut_range_validation import verified_chunks
from euroenergy.mauranger_limit import DIRECTIONS, TERMINAL, _base_cases
from euroenergy.mauranger_validation import _differences
from euroenergy.norwegian_cut_range import CHUNK
from euroenergy.norwegian_spatial import STUDY


def _records(clock):
    return [
        {"cneName": TERMINAL + key, "contName": "BASECASE", "contStatus": "N", "cneStatus": "OK",
         "tso": "STATNETT", "cnecType": "BRANCH", "dateTimeUtc": t.isoformat(), "mrId": key,
         "biddingZoneFrom": zones[0], "biddingZoneTo": zones[1], "fmax": 981 + i}
        for i, t in enumerate(clock) for key, zones in DIRECTIONS.items()
    ]


def test_each_market_interval_requires_two_matching_base_case_directions():
    clock = STUDY[:4]
    rows = _records(clock)
    extra = {**rows[0], "contName": "other", "fmax": 1010}
    assert _base_cases([extra, *rows[::-1]], clock) == [981, 982, 983, 984]
    with pytest.raises(ValueError, match="Missing"):
        _base_cases(rows[1:], clock)
    with pytest.raises(ValueError, match="duplicate"):
        _base_cases([*rows, rows[0]], clock)
    for changes in ({"fmax": -1}, {"fmax": 980}, {"fmax": True}, {"cneStatus": "OUT"},
                    {"biddingZoneFrom": "NO5"}, {"dateTimeUtc": "2026-03-30T00:00Z"},
                    {"contStatus": "NK"}, {"mrId": "T2"}, {"tso": "unexpected"}):
        with pytest.raises(ValueError):
            _base_cases([{**rows[0], **changes}, *rows[1:]], clock)


def test_tighter_rating_preserves_order_when_action_budgets_are_equal():
    times = STUDY[:2]
    base = pd.DataFrame({"lower_mw": 0., "upper_mw": 1000., "primary_mw": 0., "schedule_l1_mw": 10.,
                         "default_mw": 500., "midpoint_mw": 500., "alternate_mw": 0.}, index=times)
    changed = base.assign(default_mw=[480., 510.], jao_limit_mw=981.)
    meter, line = pd.Series([470., 500.], index=times), pd.Series([-990., 800.], index=times)
    metrics = _differences(base, changed, line, meter)
    assert metrics["original_line_over_limit_quarters"] == 1
    assert metrics["mae_change_mw"]["default"] == -5.
    assert metrics["mae_change_contribution_mw_previously_feasible"] == 5.
    assert metrics["mae_change_contribution_mw_previously_over"] == -10.
    assert metrics["default_change_over_1_mw_at_previously_feasible_point"] == 1
    with pytest.raises(ValueError, match="improved"):
        _differences(base, changed.assign(schedule_l1_mw=9.), line, meter)
    with pytest.raises(ValueError, match="interval"):
        _differences(base, changed.assign(upper_mw=1050.), line, meter)
    with pytest.raises(ValueError, match="matching"):
        _differences(base, changed, line.iloc[::-1], meter)


def test_reassembly_rejects_replaced_block_and_unmatched_elapsed_time(tmp_path):
    for i in range(0, len(STUDY), CHUNK):
        part = {"metadata": {"case": "both"}, "first": i, "seconds": .5, "rows": [{"value": i}]*CHUNK}
        (tmp_path / f"part-{i:04d}.json").write_text(json.dumps(part))
    frame = verified_chunks(tmp_path, {"case": "both"}, 14.)
    assert frame.index.equals(STUDY) and frame.iloc[-1, 0] == 648
    with pytest.raises(ValueError, match="Solve times"):
        verified_chunks(tmp_path, {"case": "both"}, 15.)
    (tmp_path / "part-0000.json").write_text(json.dumps(part))
    with pytest.raises(ValueError, match="Mismatched"):
        verified_chunks(tmp_path, {"case": "both"}, 14.)


def test_source_recovery_rejects_revisions_and_does_not_replace_original(monkeypatch, tmp_path):
    class Response:
        status_code = 200
        content = json.dumps({
            "rejected": False, "skip": 0, "totalRowsWithFilter": 96, "data": _records(STUDY[:48]),
            "appliedFilter": {"cnecName": "Mauranger"}, "lastModifiedOn": "2026-03-22T01:00Z",
        }).encode()

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get(self, *args, **kwargs):
            return Response()

    pinned = mauranger_archive.pinned_receipt()
    assert hashlib.sha256(pinned).hexdigest() == mauranger_archive.RECEIPT_SHA256
    entry = json.loads(pinned)["requests"][0]
    monkeypatch.setattr(mauranger_archive, "_session", Session)
    monkeypatch.setattr(mauranger_archive, "pinned_receipt", lambda: json.dumps({"requests": [entry]}).encode())
    target = tmp_path / "restore"
    report = mauranger_archive.capture(target, restore=True)
    assert "differs" in report["batches"][0]["issue"]
    assert not (target / "archive-receipt.json").exists()
    assert (target / "repeat.json").exists()
    with pytest.raises(FileExistsError):
        mauranger_archive.capture(target, restore=True)
