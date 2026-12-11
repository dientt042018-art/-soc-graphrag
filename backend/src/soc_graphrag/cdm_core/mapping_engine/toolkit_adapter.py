"""Validate MP.04 candidates with the pinned OCSF Toolkit executable."""

import json
import subprocess
from collections.abc import Iterable
from copy import deepcopy
from dataclasses import dataclass, field, replace
from hashlib import file_digest, sha256
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Literal
from uuid import uuid4

from ..resources import (
    SCHEMA_PATH as _SCHEMA_FILE,
)
from ..resources import (
    SCHEMA_SHA256,
    TOOLKIT_VERSION,
)
from ..resources import (
    TOOLKIT_EXECUTABLE as _TOOLKIT_BIN,
)
from ..resources import (
    TOOLKIT_SHA256 as _TOOLKIT_SHA256,
)
from .config import SCHEMA_VERSION
from .event_builder import EventBuildProvenance, EventBuildResult, EventBuildStatus
from .models import MappingReference
from .reporting import MappingStatus
from .toolkit_reports import (
    ParsedReport,
    ReportError,
    SchemaValidationStatus,
    ToolkitFinding,
    parse_report,
    read_json_object,
)


@dataclass(frozen=True, slots=True)
class EventSnapshot:
    json_bytes: bytes = field(repr=False)

    @classmethod
    def capture(cls, event: dict):
        if not isinstance(event, dict):
            raise ValueError("Expected a Candidate Event object")
        return cls(
            json.dumps(
                event,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8")
        )

    @property
    def event(self) -> dict:
        return read_json_object(self.json_bytes)

    @property
    def sha256(self) -> str:
        return sha256(self.json_bytes).hexdigest()


@dataclass(frozen=True, slots=True)
class CLIExecution:
    run_id: str
    stage: str
    arguments: tuple[str, ...]
    working_directory: str
    exit_code: int | None
    elapsed_seconds: float
    stdout_bytes: int
    stderr_bytes: int
    unassigned_reports: int = 0


@dataclass(frozen=True, slots=True)
class OperationalError:
    code: str
    stage: str
    retryable: bool
    message: str
    processing_run_id: str | None
    processing_unit_id: str | None
    environment_id: str | None
    source_id: str | None


@dataclass(frozen=True, slots=True)
class ReportReference:
    reference: str
    correlation_id: str
    input_sha256: str
    sha256: str
    report_json: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class ValidationResult:
    status: SchemaValidationStatus
    payload_sha256: str | None = None
    findings: tuple[ToolkitFinding, ...] = ()
    toolkit_issues: tuple[ToolkitFinding, ...] = ()
    report_reference: ReportReference | None = None
    execution: CLIExecution | None = None
    correlation_id: str | None = None


@dataclass(frozen=True, slots=True)
class EnrichmentResult:
    requested: bool
    status: Literal["NOT_REQUESTED", "NOT_RUN", "FAILED", "UNCHANGED", "ENRICHED"]
    output: EventSnapshot | None = field(default=None, repr=False)
    output_reference: str | None = None
    findings: tuple[ToolkitFinding, ...] = ()
    operational_errors: tuple[OperationalError, ...] = ()
    report_reference: ReportReference | None = None
    execution: CLIExecution | None = None
    validation: ValidationResult | None = None

    @property
    def completed(self) -> bool:
        return self.status in ("UNCHANGED", "ENRICHED")

    @property
    def changed(self) -> bool:
        return self.status == "ENRICHED"


@dataclass(frozen=True, slots=True)
class ToolkitProcessingResult:
    original: EventSnapshot | None = field(repr=False)
    final: EventSnapshot | None = field(repr=False)
    original_validation: ValidationResult
    validation: ValidationResult
    enrichment: EnrichmentResult
    provenance: EventBuildProvenance | None = field(repr=False)
    toolkit_version: str | None
    schema_version: str
    schema_sha256: str
    evidence_quality_status: str
    processing_status: Literal["PENDING_VALIDATION", "HOLD", "RETRY"]
    operational_errors: tuple[OperationalError, ...]

    @property
    def original_candidate_event(self) -> dict | None:
        return self.original.event if self.original is not None else None

    @property
    def final_candidate_event(self) -> dict | None:
        return self.final.event if self.final is not None else None

    @property
    def enriched_candidate_event(self) -> dict | None:
        return (
            self.enrichment.output.event if self.enrichment.output is not None else None
        )

    @property
    def schema_validation_status(self) -> SchemaValidationStatus:
        return self.validation.status

    @property
    def mapping_ref(self) -> MappingReference | None:
        return self.provenance.mapping_ref if self.provenance is not None else None

    @property
    def config_sha256(self) -> str | None:
        return self.provenance.config_sha256 if self.provenance is not None else None


class _Failure(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable

    def for_unit(
        self, stage: str, provenance: EventBuildProvenance | None
    ) -> OperationalError:
        return OperationalError(
            self.code,
            stage,
            self.retryable,
            str(self),
            getattr(provenance, "processing_run_id", None),
            getattr(provenance, "processing_unit_id", None),
            getattr(provenance, "environment_id", None),
            getattr(provenance, "source_id", None),
        )


@dataclass(slots=True)
class _Outcome:
    execution: CLIExecution | None = None
    correlation_id: str | None = None
    report: ParsedReport | None = None
    reference: ReportReference | None = None
    output: EventSnapshot | None = None
    output_reference: str | None = None
    failure: _Failure | None = None


@dataclass(slots=True)
class _Unit:
    source: EventBuildResult
    original: EventSnapshot | None = None
    input_failure: _Failure | None = None

    @classmethod
    def prepare(cls, source: EventBuildResult):
        unit = cls(source)
        try:
            if source.candidate_event is not None:
                unit.original = EventSnapshot.capture(source.candidate_event)
        except (TypeError, ValueError, RecursionError):
            unit.input_failure = _Failure(
                "EVENT_JSON_INVALID",
                "Candidate Event cannot be serialized as UTF-8 JSON",
            )
            return unit
        ref, provenance = source.mapping_ref, source.provenance
        if (
            source.event_build_status is not EventBuildStatus.BUILT
            or unit.original is None
            or source.mapping_status is not MappingStatus.MAPPED
            or source.schema_validation_status != "NOT_RUN"
            or not isinstance(ref, MappingReference)
            or ref.schema_version != SCHEMA_VERSION
            or not isinstance(provenance, EventBuildProvenance)
            or provenance.mapping_ref != ref
            or not provenance.processing_run_id
            or not provenance.processing_unit_id
            or not provenance.raw_refs
        ):
            unit.input_failure = _Failure(
                "EVENT_NOT_ELIGIBLE",
                "Expected an unvalidated BUILT event from a mapped processing unit",
            )
        return unit


def _check_summary(data: bytes, schema: Path, staged: int):
    try:
        summary = read_json_object(data)
        output = summary["output"]
        tool = summary["metadata"]["tool"]
        processed, reports, events = (
            summary["event_files_processed"],
            output["reports_written"],
            output["events_written"],
        )
        if (
            type(summary["summary_version"]) is not int
            or summary["summary_version"] != 1
            or tool["name"] != "ocsf-toolkit"
            or tool["version"] != TOOLKIT_VERSION
            or not _matches_path(summary["schema_path"], schema)
            or any(type(n) is not int or n < 0 for n in (processed, reports, events))
            or not max(reports, events) <= processed <= staged
        ):
            raise ValueError("Unexpected summary")
    except (KeyError, TypeError, ValueError) as error:
        raise _Failure(
            "UNTRUSTED_BATCH_SUMMARY",
            "Toolkit did not return a recognizable summary for this batch",
            retryable=True,
        ) from error
    return reports


def _matches_path(reported, expected: Path) -> bool:
    return (
        isinstance(reported, str)
        and Path(reported).is_absolute()
        and Path(reported) == expected
    )


def _owned_file(path: Path, directory: Path) -> bytes:
    if (
        path.resolve(strict=True) != path
        or not path.is_relative_to(directory)
        or not path.is_file()
    ):
        raise _Failure(
            "OUTPUT_OUTSIDE_RUN", "An output file is outside the trusted run directory"
        )
    if any(
        part.is_symlink() or part.is_junction()
        for part in (path, path.parent, directory)
    ):
        raise _Failure(
            "OUTPUT_OUTSIDE_RUN",
            "An output location redirects outside the staging contract",
        )
    return path.read_bytes()


def _check_observables(
    original: EventSnapshot, output: bytes, count: int
) -> EventSnapshot:
    try:
        before = original.event
        after = read_json_object(output)
        normalized = EventSnapshot.capture(after)
        if count == 0 and normalized.json_bytes == original.json_bytes:
            return original
        before_obs = before.pop("observables", [])
        after_obs = after.pop("observables", None)
        if (
            count > 0
            and isinstance(before_obs, list)
            and isinstance(after_obs, list)
            and len(after_obs) == len(before_obs) + count
            and all(isinstance(item, dict) for item in after_obs[len(before_obs) :])
            and EventSnapshot.capture({"observables": after_obs[: len(before_obs)]})
            == EventSnapshot.capture({"observables": before_obs})
            and EventSnapshot.capture(before) == EventSnapshot.capture(after)
        ):
            return EventSnapshot(output)
    except (TypeError, ValueError, RecursionError) as error:
        raise _Failure(
            "ENRICHED_JSON_INVALID",
            "Toolkit output is not a complete JSON event",
            retryable=True,
        ) from error
    raise _Failure(
        "ENRICHMENT_SCOPE",
        "Toolkit changed fields outside an append to the observables array",
    )


class ToolkitAdapter:
    """Run the pinned CLI in isolated staging directories and preserve per-event evidence."""

    def __init__(
        self,
        *,
        executable: str | Path = _TOOLKIT_BIN,
        schema_path: str | Path = _SCHEMA_FILE,
        timeout: float = 30.0,
    ):
        if not isfinite(timeout) or timeout <= 0:
            raise ValueError("Toolkit timeout must be finite and positive")
        self.executable = Path(executable).resolve()
        self.schema_path = Path(schema_path).resolve()
        self.timeout = timeout

    def validate(
        self, event: EventBuildResult, *, enrich: bool = False
    ) -> ToolkitProcessingResult:
        return self._process((event,), enrich=enrich, batch=False)[0]

    def validate_batch(
        self, events: Iterable[EventBuildResult], *, enrich: bool = False
    ) -> tuple[ToolkitProcessingResult, ...]:
        return self._process(events, enrich=enrich, batch=True)

    def _call(self, arguments: list[str], folder: Path):
        try:
            return subprocess.run(
                arguments,
                cwd=folder,
                shell=False,
                capture_output=True,
                timeout=self.timeout,
            )
        except subprocess.TimeoutExpired as error:
            raise _Failure(
                "TOOLKIT_TIMEOUT",
                "Toolkit exceeded the execution timeout",
                retryable=True,
            ) from error
        except FileNotFoundError as error:
            raise _Failure(
                "EXECUTABLE_UNAVAILABLE",
                "The configured Toolkit executable is unavailable",
                retryable=True,
            ) from error
        except OSError as error:
            raise _Failure(
                "TOOLKIT_START_FAILED",
                "The Toolkit process could not be started",
                retryable=True,
            ) from error

    def _verify(self) -> bytes:
        try:
            with self.executable.open("rb") as executable:
                digest = file_digest(executable, "sha256").hexdigest()
        except OSError as error:
            raise _Failure(
                "EXECUTABLE_UNAVAILABLE",
                "The configured Toolkit executable is unavailable",
                retryable=True,
            ) from error
        if digest != _TOOLKIT_SHA256:
            raise _Failure(
                "EXECUTABLE_HASH_MISMATCH",
                "Toolkit executable integrity does not match the pinned installation",
            )
        try:
            data = self.schema_path.read_bytes()
        except OSError as error:
            raise _Failure(
                "SCHEMA_UNAVAILABLE",
                "The pinned compiled schema is unavailable",
                retryable=True,
            ) from error
        if sha256(data).hexdigest() != SCHEMA_SHA256:
            raise _Failure(
                "SCHEMA_HASH_MISMATCH",
                "Compiled schema integrity does not match the pinned artifact",
            )
        schema = read_json_object(data)
        if (
            schema.get("version") != SCHEMA_VERSION
            or schema.get("compile_version") != 1
        ):
            raise _Failure(
                "SCHEMA_VERSION_MISMATCH",
                "Compiled schema version differs from the pinned version",
            )
        probe = self._call([str(self.executable), "--version"], self.executable.parent)
        if (
            probe.returncode != 0
            or probe.stderr
            or probe.stdout.strip() != f"ocsf-toolkit {TOOLKIT_VERSION}".encode()
        ):
            raise _Failure(
                "TOOLKIT_VERSION_MISMATCH",
                "Toolkit did not identify itself as the pinned version",
            )
        return data

    def _process(self, events, *, enrich: bool, batch: bool):
        units = [_Unit.prepare(event) for event in events]
        inputs = {
            index: unit.original
            for index, unit in enumerate(units)
            if unit.input_failure is None
        }
        verified = False
        original, enriched, revalidated = {}, {}, {}
        if inputs:
            try:
                schema = self._verify()
            except _Failure as error:
                original = {index: _Outcome(failure=error) for index in inputs}
            else:
                verified = True
                original = self._run(inputs, schema, "validation", batch=batch)
                if enrich:
                    eligible = {
                        i: inputs[i]
                        for i, outcome in original.items()
                        if outcome.failure is None
                    }
                    enriched = self._run(eligible, schema, "enrichment", batch=batch)
                    changed = {
                        i: outcome.output
                        for i, outcome in enriched.items()
                        if outcome.output and outcome.output != inputs[i]
                    }
                    revalidated = self._run(
                        changed, schema, "post_enrichment_validation", batch=batch
                    )
        return tuple(
            self._finish(
                unit,
                original.get(i),
                enriched.get(i),
                revalidated.get(i),
                enrich=enrich,
                verified=verified,
            )
            for i, unit in enumerate(units)
        )

    def _run(
        self,
        inputs: dict[int, EventSnapshot],
        schema_bytes: bytes,
        stage: str,
        *,
        batch: bool,
    ):
        if not inputs:
            return {}
        run_id = uuid4().hex
        outcomes = {
            index: _Outcome(correlation_id=f"{run_id}/unit-{index:06d}")
            for index in inputs
        }
        enrichment = stage == "enrichment"
        try:
            with TemporaryDirectory(prefix="cdm-mp05-") as staging:
                root = Path(staging).resolve()
                source = root / "input"
                source.mkdir()
                output = root / "output"
                schema = root / "compiled-schema.json"
                schema.write_bytes(schema_bytes)
                manifest = {}
                for index, snapshot in inputs.items():
                    path = source / f"unit-{index:06d}.json"
                    try:
                        pending = root / path.name
                        pending.write_bytes(snapshot.json_bytes)
                        pending.replace(path)
                    except OSError:
                        outcomes[index].failure = _Failure(
                            "STAGING_WRITE_FAILED",
                            "Could not stage the event JSON",
                            retryable=True,
                        )
                    else:
                        manifest[index] = path
                if manifest:
                    self._invoke(
                        root,
                        source,
                        output,
                        schema,
                        run_id,
                        stage,
                        manifest,
                        inputs,
                        outcomes,
                        batch=batch,
                        enrichment=enrichment,
                    )
        except OSError:
            for outcome in outcomes.values():
                if outcome.report is None and outcome.failure is None:
                    outcome.failure = _Failure(
                        "STAGING_IO_FAILED",
                        "The Toolkit staging directory was unavailable",
                        retryable=True,
                    )
        return outcomes

    def _invoke(
        self,
        root,
        source,
        output,
        schema,
        run_id,
        stage,
        manifest,
        inputs,
        outcomes,
        *,
        batch,
        enrichment,
    ):
        selection = (
            ["--events-dir", str(source)]
            if batch
            else ["--event", str(next(iter(manifest.values())))]
        )
        action = (
            ["--observables", "add"]
            if enrichment
            else ["--validate", "--fail-on-validation-errors"]
        )
        summary = ["--summary", "-", "--summary-format", "json"] if batch else []
        argv = [
            str(self.executable),
            "--schema",
            str(schema),
            *selection,
            *action,
            "--output-dir",
            str(output),
            *summary,
        ]
        started = monotonic()
        process = None
        reported = None
        try:
            process = self._call(argv, root)
            if process.returncode != 0 and process.stderr.startswith(
                b"error: open --schema "
            ):
                raise _Failure(
                    "SCHEMA_LOAD_FAILED",
                    "Toolkit could not load the pinned compiled schema",
                    retryable=True,
                )
            expected_exits = (0,) if enrichment else (0, 1)
            if process.returncode not in expected_exits or (
                not batch and process.stderr and process.returncode != 0
            ):
                raise _Failure(
                    "TOOLKIT_PROCESS_FAILED",
                    "The Toolkit process exited unsuccessfully",
                    retryable=True,
                )
            if batch:
                if process.returncode == 1 and not process.stdout:
                    raise _Failure(
                        "TOOLKIT_PROCESS_FAILED",
                        "Toolkit exited before producing a batch summary",
                        retryable=True,
                    )
                reported = _check_summary(process.stdout, schema, len(manifest))
        except _Failure as error:
            for index in manifest:
                outcomes[index].failure = error
        execution = CLIExecution(
            run_id,
            stage,
            tuple(argv),
            str(root),
            process.returncode if process else None,
            monotonic() - started,
            len(process.stdout) if process else 0,
            len(process.stderr) if process else 0,
        )
        if all(outcomes[index].failure is None for index in manifest):
            extra = self._collect(
                output,
                manifest,
                inputs,
                outcomes,
                enrichment=enrichment,
                reported=reported,
            )
            execution = replace(execution, unassigned_reports=extra)
            if not batch and process.returncode == 1:
                outcome = outcomes[next(iter(manifest))]
                if (
                    outcome.failure is None
                    and outcome.report.validation_status
                    is not SchemaValidationStatus.INVALID
                ):
                    outcome.failure = _Failure(
                        "TOOLKIT_PROCESS_FAILED",
                        "A validation exit lacked a report with errors",
                        retryable=True,
                    )
        for index in manifest:
            outcomes[index].execution = execution

    def _collect(self, output, manifest, inputs, outcomes, *, enrichment, reported):
        reports = output / "reports"
        expected = {
            reports / f"{path.stem}.report.json": i for i, path in manifest.items()
        }
        paths = {path: i for i, path in manifest.items()}
        unassigned = 0
        try:
            for report in reports.rglob("*.json"):
                if report in expected:
                    continue
                unassigned += 1
                try:
                    extra = read_json_object(_owned_file(report, output))
                    raw_source = extra.get("event_source")
                    duplicate = (
                        paths.get(Path(raw_source))
                        if isinstance(raw_source, str)
                        else None
                    )
                except (OSError, ReportError, _Failure):
                    continue
                if duplicate is not None:
                    outcomes[duplicate].failure = _Failure(
                        "DUPLICATE_REPORT",
                        "More than one report claims this event",
                        retryable=True,
                    )
        except OSError:
            # Direct reads below still recover reports with known manifest paths.
            pass
        for report, index in expected.items():
            outcome = outcomes[index]
            if outcome.failure is None:
                self._collect_one(
                    report,
                    output,
                    manifest[index],
                    inputs[index],
                    outcome,
                    enrichment=enrichment,
                )
                if reported == 0 and outcome.failure is None:
                    outcome.failure = _Failure(
                        "UNTRUSTED_BATCH_SUMMARY",
                        "The batch summary records no reports",
                        retryable=True,
                    )
                    outcome.output = None
                    outcome.output_reference = None
        return unassigned

    def _collect_one(self, path, output, source, snapshot, outcome, *, enrichment):
        try:
            raw = _owned_file(path, output)
            report = parse_report(raw, enrichment=enrichment)
            if not _matches_path(report.event_source, source):
                raise _Failure(
                    "REPORT_CORRELATION",
                    "The report source does not match this run's staging manifest",
                    retryable=True,
                )
            outcome.report = report
            outcome.reference = ReportReference(
                f"toolkit://{outcome.correlation_id}/report",
                outcome.correlation_id,
                snapshot.sha256,
                sha256(raw).hexdigest(),
                raw,
            )
            if enrichment:
                if report.issues:
                    raise _Failure(
                        "TOOLKIT_ENRICHMENT_ISSUE",
                        "Toolkit reported issues during observable enrichment",
                    )
                destination = output / "events" / source.name
                if not _matches_path(report.event_destination, destination):
                    raise _Failure(
                        "ENRICHMENT_CORRELATION",
                        "The enriched output destination does not match this event",
                        retryable=True,
                    )
                try:
                    data = _owned_file(destination, output)
                except OSError as error:
                    raise _Failure(
                        "ENRICHED_OUTPUT_MISSING",
                        "The correlated enriched event could not be read",
                        retryable=True,
                    ) from error
                outcome.output = _check_observables(
                    snapshot, data, report.observables_added
                )
                outcome.output_reference = (
                    f"toolkit://{outcome.correlation_id}/event/{outcome.output.sha256}"
                )
            elif (
                report.issues
                and report.validation_status is not SchemaValidationStatus.INVALID
            ):
                raise _Failure(
                    "INCOMPLETE_VALIDATION",
                    "Toolkit reported processing issues without a validation error",
                    retryable=True,
                )
        except FileNotFoundError:
            outcome.failure = _Failure(
                "REPORT_MISSING",
                "Toolkit did not publish the expected report",
                retryable=True,
            )
        except OSError:
            outcome.failure = _Failure(
                "REPORT_UNREADABLE",
                "The Toolkit report could not be read",
                retryable=True,
            )
        except ReportError as error:
            outcome.failure = _Failure(error.code, str(error), retryable=True)
        except _Failure as error:
            outcome.failure = error

    @staticmethod
    def _assessment(outcome, payload):
        if outcome is None:
            return ValidationResult(SchemaValidationStatus.NOT_RUN)
        report = outcome.report
        status = (
            SchemaValidationStatus.UNAVAILABLE
            if outcome.failure
            else report.validation_status
        )
        return ValidationResult(
            status,
            payload.sha256 if payload else None,
            report.findings if report else (),
            report.issues if report else (),
            outcome.reference,
            outcome.execution,
            outcome.correlation_id,
        )

    def _finish(self, unit, original, enriched, post, *, enrich, verified):
        source = unit.source
        provenance = source.provenance
        if provenance is not None:
            provenance = replace(provenance, raw_refs=deepcopy(provenance.raw_refs))
        errors = []
        if unit.input_failure:
            errors.append(unit.input_failure.for_unit("input", provenance))
        if original and original.failure:
            stage = "validation" if original.correlation_id else "environment"
            errors.append(original.failure.for_unit(stage, provenance))
        initial = self._assessment(original, unit.original)
        assessment = initial
        final = unit.original if not unit.input_failure else None
        enrichment = EnrichmentResult(enrich, "NOT_RUN" if enrich else "NOT_REQUESTED")
        if enriched:
            enrich_errors = ()
            if enriched.failure:
                enrich_errors = (enriched.failure.for_unit("enrichment", provenance),)
                errors.extend(enrich_errors)
            status = (
                "FAILED" if enriched.failure else "ENRICHED" if post else "UNCHANGED"
            )
            if post:
                final = enriched.output
                assessment = self._assessment(post, final)
                if post.failure:
                    errors.append(
                        post.failure.for_unit("post_enrichment_validation", provenance)
                    )
            enrichment = EnrichmentResult(
                enrich,
                status,
                enriched.output,
                enriched.output_reference,
                enriched.report.issues if enriched.report else (),
                enrich_errors,
                enriched.reference,
                enriched.execution,
                assessment if post else None,
            )

        processing = "HOLD"
        if assessment.status in (
            SchemaValidationStatus.VALID,
            SchemaValidationStatus.VALID_WITH_WARNINGS,
        ):
            processing = source.processing_status
        elif (
            assessment.status is SchemaValidationStatus.UNAVAILABLE
            and errors
            and errors[-1].retryable
        ):
            processing = "RETRY"
        return ToolkitProcessingResult(
            unit.original,
            final,
            initial,
            assessment,
            enrichment,
            provenance,
            TOOLKIT_VERSION if verified else None,
            SCHEMA_VERSION,
            SCHEMA_SHA256,
            source.evidence_quality_status,
            processing,
            tuple(errors),
        )
