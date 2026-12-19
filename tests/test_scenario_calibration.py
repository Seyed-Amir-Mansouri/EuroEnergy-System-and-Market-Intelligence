"""Source and design guards for the G05 continuous pricing experiment."""

from hashlib import sha256
import json

import numpy as np
import pytest

from scripts import scenario_calibration as study
from scripts.scenario_drivers import LOCK as DRIVERS, march


def test_private_replay_lock_matches_repository():
    assert study.fingerprint(study.LOCK) == "f14881b8b884ee4c9f2a3a31b0ef53742d0554b24146bb8150d378683778dab1"
    for plan, key in [(study.LOCK, "code_and_registrations_lf_sha256"), (DRIVERS, "code_lf_sha256")]:
        for path, digest in study.load(plan)[key].items():
            if not path.startswith("euroenergy/"):
                assert study.fingerprint(study.Path(path)) == digest
    control = study.load(study.HANDOFF)["handoff"]
    lock = study.load(study.LOCK)
    assert lock["control"]["scenario_windows.zip"] == control["archive"]
    assert lock["control_config"] == control["configuration"] != lock["candidate_config"]


def test_no_legacy_softening_or_changed_physics():
    plan = study.load(study.PLAN)
    raw = b'{"physical": [12, 13]}'
    digest = sha256(raw).hexdigest()
    curves = {str(y): {store: (None, np.array([4.])) for store in plan["reservoirs"]}
              for y in (2026, 2028, *study.YEARS)}
    config = json.loads(study.build(plan, curves, raw, digest))
    assert config.pop(study.PENALTIES) == dict.fromkeys(plan["reservoirs"], 30.)
    assert all(set(values) == set(plan["reservoirs"]) for values in config.pop(study.TARGETS).values())
    assert config == json.loads(raw)
    with pytest.raises(ValueError):
        study.build(plan, curves, raw+b" ", digest)
    del curves["2028"]["SE01:HRI"]
    with pytest.raises(ValueError):
        study.build(plan, curves, raw, digest)


@pytest.mark.parametrize("name", ["..", "../outside", "run/old", "", "ab:cd"])
def test_scoped_run_name(name):
    with pytest.raises(ValueError):
        study.location(name)


def test_driver_requires_admitted_march_dates():
    source = dict(start="2026-03-23T00:00Z", end_exclusive="2026-03-30T00:00Z",
                  input_archive_end_exclusive="2026-03-30T00:00Z",
                  calibration_start="2026-03-16T00:00Z", study="historical_reconstruction")
    march(source)
    for field in source:
        with pytest.raises(ValueError):
            march(source | {field: "2026-04-01T00:00Z"})
