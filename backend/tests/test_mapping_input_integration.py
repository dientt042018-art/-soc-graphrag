import runpy
from pathlib import Path

import pytest
from test_mapping_input_builder import builder as builder_fixture  # noqa: F401
from test_mapping_input_builder import context, producer_evidence
from test_mapping_input_builder import pipeline as parser_fixture  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
VERIFY = runpy.run_path(str(ROOT / "scripts/verify-mapping-input.py"))


@pytest.mark.parametrize(
    ("producer", "class_uid"),
    [("suricata", 4001), ("openssh", 3002), ("ansible", 5001)],
)
def test_fixture_attribution_allows_classification(
    builder_fixture,  # noqa: F811
    parser_fixture,  # noqa: F811
    producer,
    class_uid,
):
    parsed = parser_fixture(producer)
    engine = VERIFY["classifier"]()
    no_evidence = builder_fixture.build(parsed, context())
    assert (
        engine.classify(no_evidence.mapping_input.model_dump(exclude_unset=True)).status
        == "SOURCE_UNVERIFIED"
    )
    trusted = builder_fixture.build(
        parsed, context(producer=producer_evidence(parsed.parsed_record))
    )
    result = engine.classify(trusted.mapping_input.model_dump(exclude_unset=True))
    assert result.status == "CLASSIFIED"
    assert result.selected_mapping_ref.class_uid == class_uid


def test_sample_archive_pipeline_leaves_records_unverified(tmp_path, russell_sample):
    path = russell_sample
    fixtures, digest = VERIFY["ARCHIVE_VERIFIER"]["read_sample"](path)
    assert digest == "8d8f4a6d22185f09a3ea24bd019bb99256707370eeb53278fb6f29c81c0c964a"
    summary = VERIFY["verify_records"](
        fixtures, tmp_path / "sample.sqlite3", "fixture-pack"
    )
    assert summary["unchanged_pending"] == 135
    for source, count, built in (
        ("suricata-01", 100, 100),
        ("linux-auth-01", 29, 29),
        ("ansible-01", 6, 0),
    ):
        row = summary["sources"][source]
        assert row["ARCHIVED"] == row["DECODED"] == row["ADAPTED"] == count
        assert row["PARSED"] == row["BUILT"] == built
        assert row["classification"] == ({"SOURCE_UNVERIFIED": built} if built else {})
    assert summary["sources"]["ansible-01"]["errors"] == {
        "UPSTREAM_FAILED/INVALID_RECORD_STRUCTURE": 6
    }
    assert (
        summary["sources"]["linux-auth-01"]["issues"]["TRUSTED_SYSLOG_TIME_MISSING"]
        == 29
    )


def test_read_only_archive_facts_build_without_evidence(tmp_path, russell_archive):
    path = russell_archive
    snapshots = VERIFY["PARSER_VERIFIER"]["read_host_snapshots"](path)
    fixtures = [
        VERIFY["ARCHIVE_VERIFIER"]["FixtureRecord"](
            "ansible-01", "application/json", "ansible-facts", item.raw
        )
        for item in snapshots
    ]
    summary = VERIFY["verify_records"](
        fixtures, tmp_path / "facts.sqlite3", "fixture-facts"
    )
    assert summary["unchanged_pending"] == 2
    assert summary["sources"]["ansible-01"] == {
        "ARCHIVED": 2,
        "DECODED": 2,
        "ADAPTED": 2,
        "PARSED": 2,
        "BUILT": 2,
        "errors": {},
        "classification": {"SOURCE_UNVERIFIED": 2},
        "issues": {"PRODUCER_EVIDENCE_MISSING": 2},
    }
