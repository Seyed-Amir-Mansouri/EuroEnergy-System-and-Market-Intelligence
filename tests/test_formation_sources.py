from hashlib import sha256
import json

import pytest

from scripts.formation_sources import (API_URL, BENCH, DAY, check_envelope, design, document,
                                       historical_summary, instruments, iso, stamp, verified, whole_days)


START = stamp("2026-05-10T22:00Z")
SPANS = [(START, START+DAY)]


def series(start=START, contract="A01", mark=None):
    position = "classificationSequence_AttributeInstanceComponent.position"
    seq = f"<{position}>{mark}</{position}>" if mark is not None else ""
    return (f"<TimeSeries>{seq}<contract_MarketAgreement.type>{contract}</contract_MarketAgreement.type>"
            f"<Period><timeInterval><start>{iso(start)}</start><end>{iso(start+DAY)}</end>"
            "</timeInterval></Period></TimeSeries>")


def check(*parts):
    return check_envelope("<doc>"+"".join(parts)+"</doc>", "unnumbered", SPANS, design())


def test_exclude_other_auctions_and_intraday_without_mixing_them():
    assert check(series(), series(mark=2), series(mark=1, contract="A07")) == {"A01/2": 1, "A07/1": 1}
    with pytest.raises(ValueError, match="Non-daily"):
        check(series(contract="A07"))
    with pytest.raises(ValueError, match="Unknown contract"):
        check(series(mark=2, contract="A99"))


@pytest.mark.parametrize("parts", [(), (series(mark=2),), (series(), series())])
def test_require_exact_daily_series(parts):
    with pytest.raises(ValueError, match="diverges"):
        check(*parts)


def test_sealed_dates_also_rejected_for_excluded_series():
    assert check(series()) == {}
    with pytest.raises(ValueError, match="holdout"):
        check(series(), series(START-DAY, mark=2))
    with pytest.raises(ValueError, match="outside envelope"):
        check(series(), series(START+DAY, mark=1))
    with pytest.raises(ValueError, match="Reserved"):
        check(series(), series(stamp("2027-01-04T00:00Z"), mark=2))
    with pytest.raises(ValueError, match="development archives"):
        historical_summary("march", {}, {})


def test_verify_receipt_and_digest_before_consuming_xml(tmp_path):
    record = dict(zone="ES", window="may", source=API_URL, plan_sha256="plan", request={},
                  http_status=200, sha256="0"*64)
    folder = tmp_path/"capture-02"
    folder.mkdir()
    raw = json.dumps(record).encode()
    (folder/"may-ES.json").write_bytes(raw)
    (folder/"may-ES.xml").write_bytes(b"invalid")
    pin = dict(sha256=record["sha256"], receipt_sha256=sha256(raw).hexdigest())
    with pytest.raises(ValueError, match="Wrong source"):
        document(tmp_path, "may", "ES", pin, {"documentType": "A31"}, "plan")
    with pytest.raises(ValueError, match="Changed native"):
        document(tmp_path, "may", "ES", pin, {}, "plan")
    with pytest.raises(ValueError, match="No matching"):
        document(tmp_path, "may", "ES", dict(pin, receipt_sha256="1"*64), {}, "plan")


def test_published_aggregate_matches_frozen_scope_and_clocks():
    evidence = verified(BENCH/"formation-sources-v1.json",
                        "b4741c551d623760562d050b90144362f8abca81702c5c6882c5e8539e9f721f")
    assert evidence["trial_access"] is False
    assert evidence["baseline_sha256"] == design()["baseline_sha256"]
    assert evidence["weeks"]["may"]["envelope_utc"][0] == iso(START)
    products = instruments()
    assert len(products["A44"]) == 38 and len(products["A31"]) == 16
    assert all(r["in_Domain"] == r["out_Domain"] for r in products["A44"].values())
    assert all(r["in_Domain"] != r["out_Domain"] for r in products["A31"].values())
    for item in evidence["weeks"].values():
        days = whole_days(*map(stamp, item["query_utc"]))
        assert len(days) == 15
        assert item["envelope_utc"] == [iso(days[0][0]), iso(days[-1][1])]
        assert item["extra_before"]+item["extra_after"] == 96
        assert set(item["excluded_periods_by_contract_sequence"]) == {"AT", "DE-LU", "DK1", "DK2", "ES"}
    assert sum(r["extra_before"]+r["extra_after"] for r in evidence["totals"].values()) == 25920
