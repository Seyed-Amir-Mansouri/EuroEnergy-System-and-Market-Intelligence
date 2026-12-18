"""The registered G04 I/O change can only retry journal publication and preserve scratch data."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from scripts import hydro_recovery as recovery


def conflict(path):
    exc = PermissionError(13, "Busy", str(path))
    exc.winerror = 5
    return exc


def test_transient_windows_lock_rewrites_only_journal(tmp_path, monkeypatch):
    scenario = recovery.scenario_run
    original = scenario._record_compact_progress
    log, sleeps = [], []
    monkeypatch.setattr(recovery, "sleep", sleeps.append)
    actual = Path.replace
    calls = []

    def interrupted(path, target):
        calls.append(path)
        if len(calls) < 3:
            raise conflict(path)
        return actual(path, target)

    monkeypatch.setattr(Path, "replace", interrupted)
    settings, progress = {"use_cache": False}, {"offset": 96, "initial": [1., 2.]}
    with recovery.protected_io(log):
        with (tmp_path/"archive").open("wb") as stream, (tmp_path/"index").open("w") as index:
            stream.write(b"unchanged")
            index.write("1")
            scenario._record_compact_progress(tmp_path, settings, progress, stream, index)
    record = json.loads((tmp_path/scenario.PROGRESS_NAME).read_bytes())
    assert record == dict(settings=settings, progress=progress, archive_bytes=9, index_bytes=1)
    assert (tmp_path/"archive").read_bytes() == b"unchanged"
    assert sleeps == [.1, .2] and len(log) == 2
    assert scenario._record_compact_progress is original


def test_persistent_failure_preserves_staging_and_exits(tmp_path, monkeypatch):
    scenario = recovery.scenario_run
    monkeypatch.setattr(recovery, "sleep", lambda delay: None)
    log = []

    def fail(staging, *args):
        raise conflict(staging/scenario.PROGRESS_NAME)

    with pytest.raises(PermissionError), recovery.protected_io(log):
        with scenario.TemporaryDirectory(prefix="scenario-", dir=tmp_path) as name:
            path = Path(name)
            (path/"kept").write_bytes(b"saved")
            recovery.journal(fail, log)(path, {}, {"offset": 96}, None, None)
    assert len(log) == len(recovery.DELAYS)
    assert (path/"kept").read_bytes() == b"saved"
    assert scenario.TemporaryDirectory is TemporaryDirectory


def test_unrelated_permission_error_is_not_retried(tmp_path):
    log = []

    def fail(*args):
        raise conflict(tmp_path/"window_index.csv")

    with pytest.raises(PermissionError):
        recovery.journal(fail, log)(tmp_path, {}, {"offset": 96}, None, None)
    assert not log
