"""Preserve the winter and summer external trade validation design before accessing observations."""

from pathlib import Path

from euroenergy.italian_validation_plan import read_italian_plan
from euroenergy.nordic_plan import INHERITED_PLAN, _validate_windows, read_nordic_plan
from euroenergy.routing_inventory import verified
from euroenergy.routing_plan import read_routing_plan
from euroenergy.validation_plan import PLAN_SHA256, read_plan


STUDY = "external-independent-2026"
PLAN = Path("data")/(STUDY+".json")
PIN = "81881d18aa86cd14038e8fbd75f960c26348963b5c2228259a0a8f20d002822b"
ARCHIVE = Path("raw/entsoe")/STUDY
BENCHMARKS = Path("docs/benchmarks")


def read_external_plan(path=PLAN):
    study = verified(path, PIN)
    original = read_plan(INHERITED_PLAN)
    previous = {**original["windows"], **read_nordic_plan()["windows"], **read_routing_plan()["windows"],
                **read_italian_plan()["windows"]}
    _validate_windows(study, {"windows": previous})
    for key, suffix in (("market", ""), ("grid", "-grid")):
        evidence = verified(BENCHMARKS/("march-2026-external-trade"+suffix+".json"),
                            study["development_"+key+"_sha256"])
        if (evidence["forecast_eligible"] or not set(study["design"][key+"_cases"]).issubset(evidence["cases"])):
            raise ValueError("Unexpected external trade benchmark or eligibility")
    if study["inherited_replay_sha256"] != PLAN_SHA256 or study["forecast_eligible"] or study["cadence_minutes"] != 15:
        raise ValueError("Unexpected inherited protocol")
    study["reference"] = study["controls"]["geography"]
    study["cases"] = {name: original["cases"][name] for name in (study["controls"]["national"], study["reference"])}
    for key in ("model", "observed_zones", "internal_spreads", "commercial_corridors"):
        study[key] = original[key]
    return study


COVERAGE = BENCHMARKS/"external-independent-panel-2026.json"
COVERAGE_SHA = "707f98a2167e38f0f295235e675c0048453998daa1e6b94b2920dc987c784c54"
INVENTORIES = Path("outputs/data-foundation")/STUDY/"panel-audit-01"
LOAD_DIGESTS = {
    "winter_trade": "0a755c8be52bc16607df855446e635c19af741de5a7d5d348daf386d59077308",
    "summer_trade": "f2bebfadca9b1005d22ad9426daf01d6d68d4edaa11345532de190f3de6a13eb",
}
NORWAY = {
    "winter_trade": (2, "417e97cb2afea5a3f7dc72f8052efa2462de4df0d7b24e92d274c9e276ef5bcc"),
    "summer_trade": (2, "48403b4cd91e4792e83cb87ae5b2fa71c6d38918871f096204d606360f49898d"),
}


def load_evidence(window):
    season = window.split("_")[0]
    evidence = verified(BENCHMARKS/f"external-independent-{season}-inputs-2026.json", LOAD_DIGESTS[window])
    span = read_external_plan()["windows"][window]
    if (evidence["plan_sha256"] != PIN or evidence["forecast_eligible"] or evidence["national"]["window"] != span
            or evidence["zonal"]["window"] != span or evidence["zonal"]["quarters"] != 1344):
        raise ValueError("Unexpected external study inputs")
    return evidence


def norwegian_archive(geo, base, window):
    from euroenergy.zonal_retry import verify_chain

    count, expected = NORWAY[window]
    folders = [base/f"no-retry-{i}" for i in range(1, count+1)]
    history = verify_chain(geo/"NO.json", base/"no", folders)
    if history[-1]["receipt_sha256"] != expected:
        raise ValueError("Unexpected Norwegian source vintage")
    return folders[-1], history


def _coverage():
    report = verified(COVERAGE, COVERAGE_SHA)
    plan = read_external_plan()
    complete = report.get("complete_panel_sha256", {})
    if (report["periods"] != plan["windows"] or list(complete) != report["verified_windows"]
            or report["plan_sha256"] != PIN or report["forecast_eligible"] is not False
            or set(complete) != {w for w in plan["windows"] if not any(
                k.startswith(w+"/") for k in report["issues"])}):
        raise ValueError("Unexpected external validation coverage")
    return dict(plan, windows={w: plan["windows"][w] for w in complete}), complete


def inventory_path(window):
    if window not in _coverage()[1]:
        raise ValueError("No complete inventory for the selected window")
    return INVENTORIES/(window+".json")


def inventory(window, path=None):
    from euroenergy.nordic_panel import _inventory

    expected = _coverage()[1][window]
    return _inventory(path or inventory_path(window), expected, PIN)[window], expected


def external_inputs():
    from euroenergy.independent_panel import _select_window
    from euroenergy.nordic_panel import _load

    plan, hashes = _coverage()
    if not hashes:
        raise ValueError("No verified prices and capacities for the external trade comparison")

    def load(root, timeline, start, *, inventory_path=None):
        window = _select_window(plan, timeline, start)
        source = inventory_path or INVENTORIES/(window+".json")
        return _load(root, timeline, start, source, plan, ARCHIVE, hashes[window], PIN)

    return plan, load, PIN
