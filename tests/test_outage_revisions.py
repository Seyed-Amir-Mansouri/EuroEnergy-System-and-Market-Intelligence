from io import BytesIO
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

import pandas as pd
import pytest

from euroenergy.__main__ import _outage_month
from euroenergy.entsoe_schedule import API_URL
from euroenergy.forecast_development import run_de_lu_development
from euroenergy.outage_revision_archive import BATCHES, planned
from euroenergy.outage_revision_audit import creation_sensitivity, reconcile
from euroenergy.outage_revision_evidence import _response, check_profile, parse_document


QUERY = next(iter(planned(BATCHES["batch-01"]).values()))
XML = f"""<Unavailability_MarketDocument xmlns="urn:example">
<mRID>{QUERY["mRID"]}</mRID><revisionNumber>2</revisionNumber><type>A80</type>
<createdDateTime>2025-12-01T10:00:00Z</createdDateTime>
<unavailability_Time_Period.timeInterval><start>2026-03-01T00:00Z</start><end>2026-03-01T00:45Z</end>
</unavailability_Time_Period.timeInterval><TimeSeries><businessType>A53</businessType>
<biddingZone_Domain.mRID>{QUERY["BiddingZone_Domain"]}</biddingZone_Domain.mRID>
<quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name><curveType>A03</curveType>
<production_RegisteredResource.pSRType.powerSystemResources.mRID>11W1111111111111</production_RegisteredResource.pSRType.powerSystemResources.mRID>
<Available_Period><timeInterval><start>2026-03-01T00:00Z</start><end>2026-03-01T00:45Z</end></timeInterval>
<resolution>PT1M</resolution><Point><position>1</position><quantity>50</quantity></Point>
<Point><position>16</position><quantity>0</quantity></Point></Available_Period></TimeSeries>
</Unavailability_MarketDocument>""".encode()


def _rows(d):
    meta = {key: value for key, value in d.items() if key not in {"points", "xml_sha256", "created_utc"}}
    return pd.DataFrame(dict(meta, production_type="Fossil Gas", outage_type="Planned", OldVersion="false",
                             published_at_utc=d["created_utc"] + pd.Timedelta(milliseconds=780),
                             segment_start_utc=[s for s, _ in d["points"]],
                             segment_end_utc=[d["points"][1][0], d["outage_end_utc"]],
                             available_capacity_mw=[50., 0.]))


def test_a80_interval_changes_are_verified_at_exact_minute_boundaries():
    d = parse_document(XML, QUERY)
    rows = _rows(d)
    assert check_profile(rows, d) == 2
    with pytest.raises(ValueError, match="MW"):
        check_profile(rows.assign(available_capacity_mw=50.), d)
    with pytest.raises(ValueError, match="metadata"):
        check_profile(rows.assign(published_at_utc=d["created_utc"] + pd.Timedelta(seconds=1)), d)
    with pytest.raises(ValueError, match="MW"):
        check_profile(rows.assign(segment_end_utc=d["outage_end_utc"]), d)


@pytest.mark.parametrize("old,new", [
    (b"A80", b"A44"), (b"PT1M", b"PT15M"), (b"MAW", b"MWH"), (b"A03", b"A01"),
    (b">16<", b">1<"), (b">16<", b">46<"), (b">50<", b">nan<"),
    (b"A53", b"A54"), (QUERY["BiddingZone_Domain"].encode(), b"10YFR-RTE------C"),
])
def test_changed_a80_product_rejected(old, new):
    with pytest.raises(ValueError):
        parse_document(XML.replace(old, new), QUERY)


def test_archive_checks_request_and_receipt_and_duplicate_versions(tmp_path):
    path = tmp_path / "notice.raw"
    for count in (1, 2):
        data = BytesIO()
        with ZipFile(data, "w") as archive:
            for i in range(count):
                archive.writestr(f"{i}.xml", XML)
        raw = data.getvalue()
        path.write_bytes(raw)
        receipt = {"source": API_URL, "request": QUERY, "http_status": 200, "forecast_eligible": False,
                   "retrieved_utc": "2026-10-31T12:00Z", "sha256": sha256(raw).hexdigest()}
        path.with_suffix(".json").write_text(json.dumps(receipt), encoding="utf-8")
        if count == 1:
            docs, _ = _response(path, QUERY)
            assert len(docs) == 1
            with pytest.raises(ValueError, match="Changed"):
                _response(path, dict(QUERY, documentType="A44"))
            path.write_bytes(raw + b"bad")
            with pytest.raises(ValueError, match="Changed"):
                _response(path, QUERY)
        else:
            with pytest.raises(ValueError, match="Duplicate"):
                _response(path, QUERY)


def test_supplement_never_inserts_an_unpublished_api_capacity():
    d = parse_document(XML, QUERY)
    rows = _rows(d)
    clock = pd.DataFrame({"utc_start": [d["outage_start_utc"]]})
    first = d["instance_code"], 1
    second = d["instance_code"], 2
    targets = {d["instance_code"]}
    with pytest.raises(ValueError, match="numbering"):
        reconcile(rows, rows, targets, {second: d}, clock)
    with pytest.raises(ValueError, match="overlaps"):
        reconcile(rows, rows, targets, {first: dict(d, version=1), second: d}, clock)
    old = dict(d, version=1, outage_start_utc=pd.Timestamp("2025-12-10T00:00Z"),
               outage_end_utc=pd.Timestamp("2025-12-11T00:00Z"))
    added, evidence = reconcile(rows, rows, targets, {first: old, second: d}, clock)
    assert added == [old] and evidence["matched_versions"] == 1
    times = [d["created_utc"], d["created_utc"] + pd.Timedelta(seconds=1)]
    active = rows.assign(as_of_utc=times)
    assert creation_sensitivity(active, added).equals(active)
    kept = creation_sensitivity(active, [dict(old, version=3)])
    assert kept.as_of_utc.tolist() == times[:1]
    assert len(active) == 2


def test_additional_month_requires_development_outage_option(tmp_path):
    month = _outage_month("2026-05")
    assert pd.Timestamp(month) == pd.Timestamp("2026-05-01T00:00Z")
    with pytest.raises(ValueError, match="include-outages"):
        run_de_lu_development(tmp_path, None, tmp_path, revision_months=[month])
    with pytest.raises(ValueError):
        _outage_month("2026-05-01")


def test_outage_evidence_covers_only_the_named_development_cases():
    report = json.loads(Path("docs/benchmarks/outage-revisions-2026.json").read_bytes())
    assert report["forecast_eligible"] is report["original_availability_verified"] is False
    archive = report["archive"]
    assert archive["requests"] == sum(len(planned(batch)) for batch in BATCHES.values()) == 28
    assert archive["documents"] - archive["identical_repeats"] == archive["distinct_versions"] == 158
    assert len(archive["no_matching_data"]) == 3
    de, fr = report["de_lu"], report["french_nuclear"]
    assert de["end_exclusive_utc"] == "2026-04-12T22:00:00+00:00" and de["quarters"] == 9788
    assert fr["additional_versions"] == 39 and fr["changed_march_segments"] == 0
    assert de["revision_evidence"]["additional_versions"] == 13
    assert de["other_untested_incomplete_notices"] == 49
    cases = de["cases"]
    assert cases["original"]["segments"] - cases["six_months"]["segments"] == 316
    assert cases["six_months"]["changed_quarters"] == de["quarters"]
    assert cases["creation_time_sensitivity"]["segments"] == 5544


def test_paired_model_comparison_does_not_count_development_as_holdout():
    from euroenergy.outage_feature_comparison import CASES, MODELS

    report = json.loads(Path("docs/benchmarks/de-lu-outage-development-2026.json").read_bytes())
    assert report["forecast_eligible"] is report["holdout_scored"] is False
    assert report["paired_unchanged_controls"] and report["identical_repeated_exports"]
    assert report["matched"] == sum(report["quarters_by_local_day"].values()) == 580
    assert max(report["quarters_by_local_day"]) < "2026-04-13" and report["possible"] == 2684
    a, b = [report["results"][key]["mae_eur_per_mwh"] for key in CASES]
    for model in MODELS[:-2]:
        assert a[model] == b[model]
    for model in MODELS[-2:]:
        assert b[model] > a[model] > a["previous_day"]
