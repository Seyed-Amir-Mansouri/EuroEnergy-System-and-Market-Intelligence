"""Preserve G04 compact staging and retry transient Windows journal locks in one isolated CLI worker."""

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import mkdtemp
from time import sleep

from euroenergy import scenario_run
from euroenergy.sources import _sha256
from euroenergy.validation_archive import write
from scripts.hydro_episodes import fingerprint
from scripts.hydro_ledger import require
from scripts.hydro_replay import LOCK as REPLAY, location, solve


LOCK = Path("data/validation/hydro-recovery-v1.json")
DELAYS = (.1, .2, .4, .8, 1.6, 3.2, 6.4)


@contextmanager
def retained(*, prefix, dir):
    """Leave the staging journal in place even if the native solver exits with an exception."""
    require(prefix == "scenario-", "Expected compact scenario staging")
    yield mkdtemp(prefix=prefix, dir=dir)


def journal(writer, log):
    """Retry only the existing journal update. The archive, index, solution and progress stay unchanged."""
    def commit(staging, settings, progress, archive_stream, index_stream):
        for attempt in range(len(DELAYS)+1):
            try:
                return writer(staging, settings, progress, archive_stream, index_stream)
            except PermissionError as exc:
                names = {scenario_run.PROGRESS_NAME, scenario_run.PROGRESS_NAME+".pending"}
                if (attempt == len(DELAYS) or not exc.filename or Path(exc.filename).name not in names
                        or getattr(exc, "winerror", None) not in (5, 32, 33)):
                    raise
                log.append(dict(offset=progress["offset"], delay=DELAYS[attempt], winerror=exc.winerror))
                sleep(DELAYS[attempt])
    return commit


@contextmanager
def protected_io(log):
    """Confine changes to the two file-handling functions in the single-process replay."""
    directory, writer = scenario_run.TemporaryDirectory, scenario_run._record_compact_progress
    try:
        scenario_run.TemporaryDirectory = retained
        scenario_run._record_compact_progress = journal(writer, log)
        yield
    finally:
        scenario_run.TemporaryDirectory = directory
        scenario_run._record_compact_progress = writer


def run(name, checkpoint):
    spec = json.loads(LOCK.read_bytes())
    require(spec["code"] == fingerprint(Path(__file__)) and spec["replay"] == fingerprint(REPLAY),
            "Different I/O protocol or primary registration")
    source = location(checkpoint)
    root = location(name)
    require(not root.exists(), "Use a fresh destination")
    digest = _sha256(source/"checkpoint.json")
    require(digest == spec["checkpoint"], "Different recovery point")
    log = []
    try:
        with protected_io(log):
            solve(name, resume=source)
    finally:
        if root.exists():
            write(root/"recovery.json", dict(lock=fingerprint(LOCK), source=checkpoint, checkpoint=digest,
                                             retries=log))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("checkpoint")
    run(**vars(parser.parse_args()))
