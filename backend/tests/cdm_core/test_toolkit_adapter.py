import json
import subprocess
import unittest
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from soc_graphrag.cdm_core.mapping_engine import SchemaValidationStatus as Status
from soc_graphrag.cdm_core.mapping_engine import ToolkitAdapter
from soc_graphrag.cdm_core.mapping_engine.toolkit_adapter import SCHEMA_SHA256
from soc_graphrag.cdm_core.mapping_engine.toolkit_reports import (
    ReportError,
    parse_report,
)

from .test_event_builder import EventBuilderCase
from .test_mapping_runtime import flow, ssh


def wire(obj):
    return json.dumps(obj, allow_nan=False).encode("utf-8")


def finding(code, level="error", path="severity_id"):
    return {
        "level": level,
        "code": code,
        "message": "fixture-private-message",
        "details": {
            "attribute_path": path,
            "unapproved_value": "fixture-private-details",
        },
    }


class FakeToolkit:
    def __init__(self, case="normal"):
        self.case = case
        self.calls = []
        self.payloads = {}

    def __call__(self, arguments, *, cwd, shell, capture_output, timeout):
        if not (
            type(arguments) is list
            and cwd.is_absolute()
            and shell is False
            and capture_output
            and timeout > 0
        ):
            raise AssertionError("Unexpected process invocation")
        if arguments[1:] == ["--version"]:
            self.calls.append(("version", (), cwd))
            version = "v9.9.9" if self.case == "version" else "v0.9.0"
            return subprocess.CompletedProcess(
                arguments, 0, f"ocsf-toolkit {version}\n".encode(), b""
            )
        output = Path(arguments[arguments.index("--output-dir") + 1])
        schema = arguments[arguments.index("--schema") + 1]
        batch = "--events-dir" in arguments
        enrich = "--observables" in arguments
        post = not enrich and any(stage == "enrichment" for stage, _, _ in self.calls)
        stage = "enrichment" if enrich else "post" if post else "validation"
        if batch:
            inputs = sorted(
                Path(arguments[arguments.index("--events-dir") + 1]).glob("*.json")
            )
        else:
            inputs = [Path(arguments[arguments.index("--event") + 1])]
        self.calls.append((stage, tuple(arguments[1:]), cwd))
        self.payloads[stage] = tuple(path.read_bytes() for path in inputs)
        if output.exists():
            raise AssertionError("Output should be isolated and empty before launch")
        if self.case == "timeout" or (stage == "post" and self.case == "post_timeout"):
            raise subprocess.TimeoutExpired(arguments, timeout)
        if self.case == "schema_failure":
            return subprocess.CompletedProcess(
                arguments,
                2,
                b"",
                b"error: open --schema file for reading: fixture-private-message",
            )
        if self.case == "crash" or (self.case == "enrich_crash" and enrich):
            return subprocess.CompletedProcess(
                arguments, 7, b"", b"fixture-private-message"
            )
        if self.case == "operational_exit_one":
            return subprocess.CompletedProcess(
                arguments, 1, b"", b"fixture-private-message"
            )

        (output / "reports").mkdir(parents=True)
        if enrich:
            (output / "events").mkdir()
        errors = reports = events = 0
        for pos, path in reversed(list(enumerate(inputs))):
            document = json.loads(path.read_bytes())
            report = {"report_version": 1, "event_source": str(path)}
            if enrich:
                target = output / "events" / path.name
                report["event_destination"] = str(target)
                count = 0 if self.case == "unchanged" else 1
                report["enrichment"] = {
                    "enum_siblings_added": 0,
                    "observables_added": count,
                }
                if self.case == "enrich_issues":
                    report["issues"] = [
                        {
                            "source": "enrichment",
                            "code": "issue_enrichment_observables_not_added_wrong_type",
                            "message": "fixture-private-message",
                            "details": {"attribute": "observables"},
                        }
                    ]
                if count:
                    document.setdefault("observables", []).append(
                        {"name": "src_endpoint.ip", "type_id": 2, "value": "192.0.2.1"}
                    )
                if self.case == "changed_field":
                    document["metadata"]["product"]["name"] = "changed"
                if self.case == "changed_observable":
                    document["observables"][0]["name"] = "edited-existing"
                if self.case == "wrong_destination":
                    report["event_destination"] = str(output / "events" / "other.json")
                if self.case != "no_output":
                    target.write_bytes(
                        b"invalid-json"
                        if self.case == "invalid_output"
                        else b"  " + wire(document) + b"\n"
                    )
                    events += 1
            else:
                report["validation"] = {}
                if "severity_id" not in document or (
                    post and self.case == "post_invalid"
                ):
                    errors += 1
                    report["validation"]["findings"] = [
                        finding("validation_attribute_required_missing")
                    ]
                if self.case == "warning":
                    report["validation"]["findings"] = [
                        finding("validation_class_deprecated", "warning")
                    ]
                if self.case == "processing_issue":
                    report["issues"] = [
                        {
                            "code": "issue_uncertain",
                            "source": "processing",
                            "message": "fixture-private-message",
                        }
                    ]
            if pos == 0:
                if self.case in {"missing", "no_reports"}:
                    continue
                if self.case == "wrong_correlation":
                    report["event_source"] = str(path.with_name("no-match.json"))
                if self.case == "stale":
                    report["event_source"] = str(
                        cwd.parent / "old-run" / "input" / path.name
                    )
                if self.case == "duplicate":
                    (output / "reports" / "extra.report.json").write_bytes(wire(report))
                if self.case == "unknown_version":
                    report["report_version"] = 2
            if self.case == "no_reports":
                continue
            payload = (
                b"invalid-json" if pos == 0 and self.case == "corrupt" else wire(report)
            )
            (output / "reports" / f"{path.stem}.report.json").write_bytes(payload)
            reports += 1
        summary = {
            "summary_version": 1,
            "metadata": {"tool": {"name": "ocsf-toolkit", "version": "v0.9.0"}},
            "schema_path": schema,
            "event_files_processed": len(inputs),
            "output": {"reports_written": reports, "events_written": events},
        }
        if self.case == "bad_summary":
            summary["schema_path"] = str(cwd / "unknown.json")
        if self.case == "inconsistent_summary":
            summary["output"]["reports_written"] = 0
        return subprocess.CompletedProcess(
            arguments, int(bool(errors)), wire(summary) if batch else b"", b""
        )


class ToolkitReportParserTests(unittest.TestCase):
    def test_reports_with_empty_validation_and_error(self):
        envelope = {"report_version": 1, "event_source": "V1.json"}
        valid = parse_report(wire({**envelope, "validation": {}}))
        self.assertEqual(valid.validation_status, Status.VALID)
        self.assertEqual(Path(valid.event_source).name, "V1.json")
        issue = finding(
            "validation_attribute_required_missing", path="metadata.product"
        )
        invalid = parse_report(wire({**envelope, "validation": {"findings": [issue]}}))
        self.assertEqual(invalid.validation_status, Status.INVALID)
        self.assertEqual(invalid.findings[0].target_path, "metadata.product")

    def test_multiple_findings_and_warn_only_status(self):
        warning = finding("validation_class_deprecated", "warning", "class_uid")
        errors = [
            finding("validation_attribute_wrong_type"),
            finding("validation_constraint_failed"),
        ]
        for findings, expected in (
            ([warning], Status.VALID_WITH_WARNINGS),
            ([warning, *errors], Status.INVALID),
        ):
            with self.subTest(expected=expected):
                parsed = parse_report(
                    wire(
                        {
                            "report_version": 1,
                            "event_source": "staged.json",
                            "validation": {"findings": findings},
                        }
                    )
                )
                self.assertEqual(parsed.validation_status, expected)
                self.assertEqual(
                    [f.code for f in parsed.findings], [f["code"] for f in findings]
                )
                self.assertNotIn("fixture-private", repr(parsed.findings))

    def test_rejects_incomplete_or_unknown_report_shapes(self):
        base = {"report_version": 1, "event_source": "staged.json", "validation": {}}
        cases = (
            b"{broken",
            b"[]",
            b'{"report_version":1,"report_version":1}',
            wire({**base, "report_version": 2}),
            wire({**base, "report_version": True}),
            wire({**base, "event_source": ""}),
            wire({**base, "validation": None}),
            wire({**base, "validation": {"errors": []}}),
            wire({**base, "validation": {"findings": [None]}}),
            wire(
                {
                    **base,
                    "validation": {
                        "findings": [{"code": "validation_example", "level": "unknown"}]
                    },
                }
            ),
            wire({"report_version": 1, "event_source": "staged.json"}),
        )
        for raw in cases:
            with self.subTest(raw=raw), self.assertRaises(ReportError):
                parse_report(raw)


@contextmanager
def mock_toolkit(fake):
    with TemporaryDirectory() as directory:
        executable = Path(directory) / "fixture.exe"
        executable.write_bytes(b"mock toolkit")
        digest = sha256(executable.read_bytes()).hexdigest()
        with (
            patch(
                "soc_graphrag.cdm_core.mapping_engine.toolkit_adapter.subprocess.run",
                side_effect=fake,
            ),
            patch(
                "soc_graphrag.cdm_core.mapping_engine.toolkit_adapter._TOOLKIT_SHA256",
                digest,
            ),
        ):
            yield ToolkitAdapter(executable=executable, timeout=2)


class ToolkitAdapterTests(EventBuilderCase):
    def build(self, payload):
        builder, mapping = self.run_mapping(payload)
        return builder.build(mapping)

    def candidates(self):
        candidates = []
        for ordinal in range(3):
            payload = flow()
            payload["provenance"]["processing_unit_id"] = f"test-unit-{ordinal}"
            candidates.append(self.build(payload))
        return tuple(candidates)

    def run_fake(self, candidates, case="normal", *, enrich=False, batch=True):
        fake = FakeToolkit(case)
        with mock_toolkit(fake) as adapter:
            result = (
                adapter.validate_batch(candidates, enrich=enrich)
                if batch
                else adapter.validate(candidates[0], enrich=enrich)
            )
        return result, fake

    def invalid(self, event):
        candidate = deepcopy(event.candidate_event)
        del candidate["severity_id"]
        return replace(event, candidate_event=candidate)

    def test_mixed_batch_exit_one_preserves_each_report_in_manifest_order(self):
        first, second, third = self.candidates()
        results, fake = self.run_fake((first, self.invalid(second), third))
        self.assertEqual(
            [r.schema_validation_status for r in results],
            [Status.VALID, Status.INVALID, Status.VALID],
        )
        self.assertEqual(
            [r.processing_status for r in results],
            ["PENDING_VALIDATION", "HOLD", "PENDING_VALIDATION"],
        )
        self.assertEqual(
            [r.provenance.processing_unit_id for r in results],
            [f"test-unit-{i}" for i in range(3)],
        )
        self.assertEqual({r.validation.execution.exit_code for r in results}, {1})
        self.assertEqual(len({r.validation.correlation_id for r in results}), 3)
        for result in results:
            self.assertEqual(
                result.final.sha256, result.validation.report_reference.input_sha256
            )
        self.assertEqual(
            [stage for stage, _, _ in fake.calls], ["version", "validation"]
        )

    def test_all_valid_all_invalid_and_single_are_consistent(self):
        first, second, _ = self.candidates()
        for events, expected in (
            ((first, second), Status.VALID),
            ((self.invalid(first), self.invalid(second)), Status.INVALID),
        ):
            with self.subTest(expected=expected):
                batch, _ = self.run_fake(events)
                self.assertEqual(
                    [r.schema_validation_status for r in batch], [expected, expected]
                )
                for event, b in zip(events, batch):
                    single, fake = self.run_fake((event,), batch=False)
                    self.assertIn("--event", fake.calls[1][1])
                    self.assertEqual(
                        (single.schema_validation_status, single.validation.findings),
                        (b.schema_validation_status, b.validation.findings),
                    )

    def test_missing_duplicate_stale_and_corrupt_reports_are_per_event(self):
        candidates = self.candidates()
        cases = {
            "missing": "REPORT_MISSING",
            "duplicate": "DUPLICATE_REPORT",
            "wrong_correlation": "REPORT_CORRELATION",
            "stale": "REPORT_CORRELATION",
            "corrupt": "MALFORMED_JSON",
            "unknown_version": "REPORT_VERSION",
        }
        for case, code in cases.items():
            with self.subTest(case=case):
                (bad, good, also_good), _ = self.run_fake(candidates, case)
                self.assertEqual(
                    (
                        bad.schema_validation_status,
                        good.schema_validation_status,
                        also_good.schema_validation_status,
                    ),
                    (Status.UNAVAILABLE, Status.VALID, Status.VALID),
                )
                self.assertEqual(bad.operational_errors[0].code, code)
                self.assertEqual(
                    bad.operational_errors[0].processing_unit_id, "test-unit-0"
                )
                self.assertEqual(bad.processing_status, "RETRY")
                if case == "duplicate":
                    self.assertEqual(good.validation.execution.unassigned_reports, 1)

    def test_process_and_schema_failures_never_emit_validation_findings(self):
        event = self.build(flow())
        for case, code in {
            "timeout": "TOOLKIT_TIMEOUT",
            "crash": "TOOLKIT_PROCESS_FAILED",
            "schema_failure": "SCHEMA_LOAD_FAILED",
            "operational_exit_one": "TOOLKIT_PROCESS_FAILED",
            "bad_summary": "UNTRUSTED_BATCH_SUMMARY",
            "inconsistent_summary": "UNTRUSTED_BATCH_SUMMARY",
            "no_reports": "REPORT_MISSING",
            "processing_issue": "INCOMPLETE_VALIDATION",
        }.items():
            with self.subTest(case=case):
                (result,), _ = self.run_fake((event,), case)
                self.assertEqual(result.schema_validation_status, Status.UNAVAILABLE)
                self.assertEqual(result.processing_status, "RETRY")
                self.assertEqual(result.validation.findings, ())
                issue = result.operational_errors[0]
                self.assertTrue(issue.retryable)
                self.assertEqual((issue.code, issue.stage), (code, "validation"))
                self.assertNotIn("fixture-private-message", repr(result))

    def test_missing_or_changed_artifact_is_blocked_before_process_launch(self):
        event = self.build(flow())
        with (
            TemporaryDirectory() as root,
            patch(
                "soc_graphrag.cdm_core.mapping_engine.toolkit_adapter.subprocess.run"
            ) as process,
        ):
            wrong = Path(root) / "wrong.json"
            wrong.write_bytes(b"{}")
            for adapter, expected in (
                (
                    ToolkitAdapter(executable=Path(root) / "absent.exe"),
                    "EXECUTABLE_UNAVAILABLE",
                ),
                (ToolkitAdapter(executable=wrong), "EXECUTABLE_HASH_MISMATCH"),
            ):
                with self.subTest(expected=expected):
                    v = adapter.validate(event)
                    self.assertEqual(v.schema_validation_status, Status.UNAVAILABLE)
                    self.assertEqual(v.operational_errors[0].code, expected)
            with patch(
                "soc_graphrag.cdm_core.mapping_engine.toolkit_adapter._TOOLKIT_SHA256",
                sha256(wrong.read_bytes()).hexdigest(),
            ):
                result = ToolkitAdapter(executable=wrong, schema_path=wrong).validate(
                    event
                )
            self.assertEqual(result.schema_validation_status, Status.UNAVAILABLE)
            self.assertEqual(result.operational_errors[0].code, "SCHEMA_HASH_MISMATCH")
            process.assert_not_called()
        (v,), _ = self.run_fake((event,), "version")
        self.assertEqual(v.operational_errors[0].code, "TOOLKIT_VERSION_MISMATCH")

    def test_blocked_or_already_validated_input_does_not_launch_toolkit(self):
        payload = ssh(trusted_time=False)
        del payload["parsed_record"]["data"]["user"]
        rejected = self.build(payload)
        already_processed = self.build(flow())
        object.__setattr__(already_processed, "schema_validation_status", "VALID")
        (first, second), fake = self.run_fake(
            (rejected, already_processed), enrich=True
        )
        self.assertEqual(fake.calls, [])
        for result in (first, second):
            self.assertIsNone(result.final_candidate_event)
            self.assertEqual(result.schema_validation_status, Status.NOT_RUN)
            self.assertEqual(result.enrichment.status, "NOT_RUN")
            self.assertEqual(result.processing_status, "HOLD")
            self.assertEqual(result.operational_errors[0].code, "EVENT_NOT_ELIGIBLE")

    def test_warning_and_enrichment_disabled_preserve_original_and_provenance(self):
        candidate = self.build(flow())
        before = deepcopy(candidate)
        result, fake = self.run_fake((candidate,), "warning", batch=False)
        self.assertEqual(result.schema_validation_status, Status.VALID_WITH_WARNINGS)
        self.assertEqual(result.enrichment.status, "NOT_REQUESTED")
        self.assertEqual(result.processing_status, "PENDING_VALIDATION")
        self.assertEqual(result.evidence_quality_status, "NOT_ASSESSED")
        self.assertEqual(result.final_candidate_event, before.candidate_event)
        self.assertEqual(result.provenance, before.provenance)
        result.provenance.raw_refs[1]["record"] = "detached"
        self.assertEqual(result.config_sha256, before.mapping_ref.config_sha256)
        self.assertEqual(result.schema_sha256, SCHEMA_SHA256)
        changed = result.final_candidate_event
        changed["metadata"]["version"] = "mutated"
        self.assertEqual(candidate, before)
        self.assertEqual(result.final_candidate_event, before.candidate_event)
        self.assertEqual(len(fake.calls), 2)

    def test_enriched_bytes_get_independent_validation_with_unchanged_original(self):
        candidate = self.build(flow())
        before = deepcopy(candidate.candidate_event)
        (result,), fake = self.run_fake((candidate,), enrich=True)
        self.assertTrue(result.enrichment.completed)
        self.assertTrue(result.enrichment.changed)
        self.assertEqual(result.enrichment.status, "ENRICHED")
        self.assertEqual(result.enrichment.validation.status, Status.VALID)
        self.assertEqual(result.validation.payload_sha256, result.final.sha256)
        self.assertEqual(fake.payloads["post"][0], result.enrichment.output.json_bytes)
        self.assertNotEqual(
            result.validation.correlation_id, result.original_validation.correlation_id
        )
        self.assertEqual(
            result.final_candidate_event,
            {
                **before,
                "observables": [
                    {"name": "src_endpoint.ip", "type_id": 2, "value": "192.0.2.1"}
                ],
            },
        )
        self.assertEqual(candidate.candidate_event, before)
        self.assertEqual(result.original_candidate_event, before)

    def test_no_observable_changes_use_original_validation(self):
        (result,), fake = self.run_fake((self.build(flow()),), "unchanged", enrich=True)
        self.assertTrue(result.enrichment.completed)
        self.assertFalse(result.enrichment.changed)
        self.assertEqual(result.enrichment.status, "UNCHANGED")
        self.assertIs(result.original_validation, result.validation)
        self.assertNotIn("post", fake.payloads)

    def test_enrichment_failures_keep_original_and_correlated_diagnostics(self):
        candidate = self.build(flow())
        for case, expected in {
            "enrich_crash": "TOOLKIT_PROCESS_FAILED",
            "changed_field": "ENRICHMENT_SCOPE",
            "wrong_destination": "ENRICHMENT_CORRELATION",
            "invalid_output": "ENRICHED_JSON_INVALID",
            "no_output": "ENRICHED_OUTPUT_MISSING",
            "enrich_issues": "TOOLKIT_ENRICHMENT_ISSUE",
        }.items():
            with self.subTest(case=case):
                (result,), fake = self.run_fake((candidate,), case, enrich=True)
                self.assertEqual(result.enrichment.status, "FAILED")
                self.assertFalse(result.enrichment.completed)
                self.assertEqual(result.enrichment.operational_errors[0].code, expected)
                self.assertEqual(result.schema_validation_status, Status.VALID)
                self.assertEqual(
                    result.final_candidate_event, candidate.candidate_event
                )
                self.assertIsNone(result.enriched_candidate_event)
                self.assertNotIn("post", fake.payloads)

    def test_post_validation_invalid_and_unavailable_are_not_masked_by_original(self):
        candidate = self.build(flow())
        for case, status, processing in (
            ("post_invalid", Status.INVALID, "HOLD"),
            ("post_timeout", Status.UNAVAILABLE, "RETRY"),
        ):
            with self.subTest(case=case):
                (result,), _ = self.run_fake((candidate,), case, enrich=True)
                self.assertEqual(result.original_validation.status, Status.VALID)
                self.assertEqual(result.schema_validation_status, status)
                self.assertEqual(result.processing_status, processing)
                self.assertEqual(
                    result.enrichment.validation.payload_sha256, result.final.sha256
                )

    def test_existing_observables_can_be_appended_but_not_rewritten(self):
        candidate = self.build(flow())
        old = {"name": "existing", "type_id": 2, "value": "192.0.2.5"}
        candidate = replace(
            candidate,
            candidate_event={**candidate.candidate_event, "observables": [old]},
        )
        (extended,), _ = self.run_fake((candidate,), enrich=True)
        self.assertEqual(extended.enriched_candidate_event["observables"][0], old)
        (failed,), _ = self.run_fake((candidate,), "changed_observable", enrich=True)
        self.assertEqual(
            failed.enrichment.operational_errors[0].code, "ENRICHMENT_SCOPE"
        )
        self.assertEqual(failed.final_candidate_event, candidate.candidate_event)
