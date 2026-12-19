"""Create or execute one explicitly requested graph update."""

from dataclasses import replace
from functools import partial
from threading import Event
from uuid import UUID, uuid4

from ...normalized_storage.models import (
    NormalizedIntegrityError,
    NormalizedStorageUnavailable,
)
from ...normalized_storage.repository import NormalizedEventRepository
from ...raw_ingestion.errors import RawStorageUnavailable
from ...raw_ingestion.repository import RawRepository
from ..projection import (
    CommitOutcomeUnknown,
    GraphProjectionService,
    ProjectionArtifacts,
    ProjectionConflict,
    ProjectionContractError,
    ProjectionIntegrityError,
    ProjectionResult,
    ProjectionStatus,
    ProjectionStorageError,
)
from ..resolution import PolicyError
from .models import (
    ItemStatus,
    JobStatus,
    JobSummary,
    JobType,
    RetryPhase,
    SyncBlocked,
    SyncError,
    SyncStateError,
    SyncStorageError,
    TargetIdentity,
    TargetMismatch,
    TargetVerification,
    compatibility_pin,
)
from .repository import GraphSyncRepository, policy_time
from .target import Neo4jSyncTarget, sqlite_owner_pin, target_writer_lock


class GraphSyncService:
    def __init__(
        self,
        state: GraphSyncRepository,
        projection: GraphProjectionService,
        target: Neo4jSyncTarget,
    ) -> None:
        self.state = state
        self.projection = projection
        self.target = target
        self.artifacts = projection.repository.artifacts
        self.normalized = NormalizedEventRepository(state.database)
        self.raw = RawRepository(state.database)
        if (
            target.driver is not projection.repository.driver
            or target.database != projection.repository.database
        ):
            raise TargetMismatch(
                "Target inspection and projection require the same driver and database"
            )

    def _compatibility_pin(self) -> str:
        return compatibility_pin()

    def create_job(
        self,
        target_id: UUID,
        environment_id: UUID,
        *,
        source_id: UUID | None = None,
        approved_sha256: str,
        approved_artifacts: ProjectionArtifacts | None = None,
        initialize_target: bool = False,
        job_type: JobType = JobType.INCREMENTAL,
        event_ids: tuple[UUID, ...] | None = None,
    ) -> JobSummary:
        if not isinstance(target_id, UUID) or target_id.version != 4:
            raise SyncBlocked("The target ID must be an explicit UUIDv4")
        if job_type is JobType.REPROJECT and initialize_target:
            raise SyncBlocked("Re-projection requires an initialized target")
        if event_ids is not None and (
            job_type is not JobType.REPROJECT
            or not event_ids
            or len(set(event_ids)) != len(event_ids)
            or any(
                not isinstance(value, UUID) or value.version != 5 for value in event_ids
            )
        ):
            raise SyncStateError(
                "Explicit re-projection requires distinct normalized event IDs"
            )
        try:
            snapshot = (
                self.artifacts.retain_from(approved_artifacts, approved_sha256)
                if approved_artifacts is not None
                else self.artifacts.load_snapshot(approved_sha256)
            )
        except (ProjectionIntegrityError, PolicyError):
            raise SyncBlocked(
                "Approved identity policy snapshot is unavailable or invalid"
            ) from None
        database = self.target.identity()
        with target_writer_lock(database.id):
            observed, marker, empty = self.target.inspect()
            if observed != database:
                raise TargetMismatch(
                    "Neo4j database changed while acquiring its writer lock"
                )
            owner = sqlite_owner_pin(self.state.database.path)
            binding = self.state.binding(str(target_id), database.id)
            if marker is None:
                if binding is not None:
                    raise TargetMismatch(
                        "Target marker is missing while SQLite retains a binding"
                    )
                if not initialize_target or not empty:
                    raise TargetMismatch(
                        "Target is unmanaged. Explicit initialization requires an empty database"
                    )
                marker = TargetIdentity(
                    str(target_id),
                    database.id,
                    database.name,
                    str(uuid4()),
                    str(uuid4()),
                    owner,
                )
                job = self.state.create(
                    marker,
                    environment_id,
                    source_id,
                    snapshot.reference,
                    self._compatibility_pin(),
                    initialization_pending=True,
                )
                self.target.initialize(marker)
                self.state.confirm_initialization(job.job.job_id)
                return self.state.summary(job.job.job_id)
            if (
                binding != marker
                or marker.target_id != str(target_id)
                or marker.owner_path_sha256 != owner
                or (marker.database_id, marker.database_name)
                != (database.id, database.name)
            ):
                raise TargetMismatch(
                    "Neo4j generation or SQLite ownership does not match the selected target"
                )
            return self.state.create(
                marker,
                environment_id,
                source_id,
                snapshot.reference,
                self._compatibility_pin(),
                job_type=job_type,
                event_ids=event_ids,
            )

    def run_job(
        self,
        job_id: UUID,
        stop: Event,
        *,
        resume: bool = False,
        retry_failed: bool = False,
    ) -> JobSummary:
        allowed = {JobStatus.QUEUED, JobStatus.INTERRUPTED}
        if resume:
            allowed.update(
                (JobStatus.RUNNING, JobStatus.BLOCKED, JobStatus.COMPLETED_WITH_ERRORS)
            )
        job = self.state.summary(job_id).job
        with target_writer_lock(job.target.database_id):
            job = self.state.summary(job_id).job
            if job.status not in allowed or (retry_failed and not resume):
                raise SyncBlocked("Use resume or explicit retry for a recoverable job")
            # Check other reservations even when this job has its own unresolved intent.
            initializing = self.state.pending_initialization(job_id)
            identity, marker, empty = self.target.inspect()
            if (
                job.target.owner_path_sha256
                != sqlite_owner_pin(self.state.database.path)
                or (identity.id, identity.name)
                != (job.target.database_id, job.target.database_name)
                or (
                    marker != job.target
                    and not (initializing and marker is None and empty)
                )
            ):
                if job.status is not JobStatus.COMPLETED_WITH_ERRORS:
                    self.state.block(job_id, "TARGET_MISMATCH")
                raise TargetMismatch(
                    "Neo4j target differs from the job's pinned ownership"
                )

            try:
                snapshot = self.artifacts.load_snapshot(job.policy_sha256)
            except ProjectionIntegrityError:
                self.state.block(job_id, "POLICY_UNAVAILABLE")
                return self.state.summary(job_id)
            if (
                policy_time(snapshot.reference.as_of) != job.policy_as_of
                or job.compatibility != self._compatibility_pin()
            ):
                self.state.block(job_id, "INCOMPATIBLE_JOB_PIN")
                return self.state.summary(job_id)
            if initializing:
                if not resume:
                    raise SyncBlocked(
                        "Use resume to finish the durable initialization intent"
                    )
                self.target.initialize(job.target)
                self.state.confirm_initialization(job_id)

            staged = (
                self.state.items(job_id)
                if retry_failed or job.block_reason == "SQLITE_ACK_UNCERTAIN"
                else ()
            )
            self.state.start(job_id, resume=resume, retry_failed=retry_failed)
            if job.block_reason == "SQLITE_ACK_UNCERTAIN":
                # E.1 could mark the job blocked after SQLite had already committed an acknowledgement.
                for item in staged:
                    if item.status is ItemStatus.PROJECTED and not self._process(
                        job, item, snapshot, verify_only=True
                    ):
                        return self.state.summary(job_id)
            failed = iter(
                item.event_id
                for item in staged
                if item.status is ItemStatus.FAILED and retry_failed
            )
            while not stop.is_set():
                item = self.state.inflight(job_id)
                verify_only = False
                if item is not None and item.status is ItemStatus.COMMIT_UNKNOWN:
                    if item.error_code == "COMMIT_RETRY_EXHAUSTED":
                        verify_only = True
                    else:
                        claimed = self.state.claim(job_id, unknown_event=item.event_id)
                        if claimed is None:
                            self.state.block(job_id, item.error_code)
                            return self.state.summary(job_id)
                        item = claimed
                elif item is None:
                    item = self.state.claim(job_id)
                    if item is None:
                        for event_id in failed:
                            item = self.state.claim(job_id, failed_event=event_id)
                            if item is not None:
                                break
                if item is None:
                    break
                if not self._process(job, item, snapshot, verify_only=verify_only):
                    return self.state.summary(job_id)
            if self.state.inflight(job_id) is not None:
                self.state.block(job_id, "UNRESOLVED_INTENT")
                return self.state.summary(job_id)
            return self.state.finish(job_id, stopped=stop.is_set())

    def _prepare(self, job, item, snapshot):
        handoff = self.normalized.read_graph_event(
            item.event_id, job.environment_id, job.source_id
        )
        if handoff is None:
            raise ProjectionIntegrityError(
                "Selected event is no longer in the job scope"
            )
        with self.raw.read() as reader:
            return self.projection.prepare(handoff, snapshot, reader.get_raw_record)

    def _park(self, job, reason):
        self.state.block(job.job_id, reason)
        return False

    def _process(self, job, item, snapshot, *, verify_only=False) -> bool:
        durable = item.desired_fingerprint is not None
        uncertain = durable and item.retry_phase is not RetryPhase.APPLY
        if (job.job_type is JobType.REPROJECT) != (
            item.expected_fingerprint is not None
        ):
            return self._park(job, "INVALID_EXPECTED_FINGERPRINT")
        try:
            prepared = self._prepare(job, item, snapshot)
        except (RawStorageUnavailable, NormalizedStorageUnavailable):
            if verify_only:
                return self._park(job, "EVIDENCE_STORAGE_UNAVAILABLE")
            phase = item.retry_phase or (
                RetryPhase.RECONCILE if durable else RetryPhase.PREPARE
            )
            self.state.defer(
                item, phase, "EVIDENCE_STORAGE_UNAVAILABLE", uncertain=uncertain
            )
            return not uncertain
        except (
            NormalizedIntegrityError,
            ProjectionIntegrityError,
            ProjectionContractError,
        ):
            if durable:
                return self._park(job, "DURABLE_HANDOFF_INVALID")
            self.state.fail(item, ItemStatus.FAILED, "HANDOFF_INVALID")
            return True
        if prepared.record_id != str(item.event_id):
            return self._park(job, "PREPARED_RECORD_MISMATCH")
        if isinstance(prepared, ProjectionResult):
            if durable:
                return self._park(job, "DURABLE_INTENT_DIFFERS")
            if (
                job.job_type is JobType.REPROJECT
                or prepared.status is not ProjectionStatus.SKIPPED
                or prepared.skip_reason is None
            ):
                self.state.fail(item, ItemStatus.FAILED, "PREPARE_CONTRACT")
            else:
                self.state.skip(item, prepared.skip_reason)
            return True
        if prepared.policy_snapshot_ref != snapshot.reference or (
            durable and prepared.fingerprint != item.desired_fingerprint
        ):
            return self._park(job, "DURABLE_INTENT_DIFFERS")
        if not durable:
            self.state.record_intent(item, prepared.fingerprint)
            item = replace(item, desired_fingerprint=prepared.fingerprint)

        check_target = partial(self.target.assert_in_transaction, expected=job.target)
        try:
            already_acknowledged = self.state.intent_state(item)
        except SyncStateError:
            return self._park(job, "SQLITE_PROJECTION_CONFLICT")
        if already_acknowledged or verify_only or item.retry_phase is RetryPhase.ACK:
            return self._verify_and_acknowledge(
                job, item, prepared, check_target, already_acknowledged, verify_only
            )
        try:
            result = self.projection.apply(
                prepared,
                snapshot,
                expected_current_fingerprint=item.expected_fingerprint,
                check_target=check_target,
            )
        except CommitOutcomeUnknown:
            self.state.defer(
                item, RetryPhase.RECONCILE, "NEO4J_COMMIT_UNKNOWN", uncertain=True
            )
            return False
        except (TargetMismatch, ProjectionIntegrityError):
            return self._park(job, "TARGET_OR_ARTIFACT_INTEGRITY")
        except ProjectionStorageError as exc:
            if exc.retryable:
                phase = RetryPhase.RECONCILE if uncertain else RetryPhase.APPLY
                self.state.defer(item, phase, "PROJECTION_STORAGE", uncertain=uncertain)
                return not uncertain
            if uncertain:
                return self._park(job, "RECONCILIATION_STORAGE_FAILURE")
            self.state.fail(item, ItemStatus.FAILED, "PROJECTION_STORAGE")
            return True
        except (ProjectionConflict, ProjectionContractError):
            if uncertain:
                return self._park(job, "RECONCILIATION_CONFLICT")
            self.state.fail(item, ItemStatus.FAILED, "PROJECTION_CONFLICT_OR_CONTRACT")
            return True

        allowed = {
            ProjectionStatus.UNCHANGED,
            ProjectionStatus.REPLACED
            if job.job_type is JobType.REPROJECT
            else ProjectionStatus.CREATED,
        }
        if (
            result.record_id != prepared.record_id
            or result.fingerprint != prepared.fingerprint
            or result.status not in allowed
        ):
            self.state.defer(
                item,
                RetryPhase.RECONCILE,
                "UNCONFIRMED_PROJECTION_RESULT",
                uncertain=True,
            )
            return False
        return self._acknowledge(job, item, result.status)

    def _verify_and_acknowledge(
        self, job, item, prepared, check_target, acknowledged, verify_only
    ):
        try:
            self.artifacts.verify_unit(prepared)
            self.projection.repository.verify_applied(
                prepared, check_target=check_target
            )
        except (TargetMismatch, ProjectionConflict, ProjectionIntegrityError):
            return self._park(job, "RECONCILIATION_GRAPH_CONFLICT")
        except ProjectionStorageError as exc:
            if verify_only or not exc.retryable:
                return self._park(job, "RECONCILIATION_STORAGE_FAILURE")
            self.state.defer(
                item, RetryPhase.ACK, "GRAPH_CONFIRMATION_UNAVAILABLE", uncertain=True
            )
            return False
        return acknowledged or self._acknowledge(
            job, item, ProjectionStatus.UNCHANGED, park_only=verify_only
        )

    def _acknowledge(self, job, item, outcome, *, park_only=False):
        try:
            self.state.acknowledge(item, item.desired_fingerprint, outcome)
        except SyncError:
            try:
                if self.state.intent_state(item):
                    return True
            except SyncStateError:
                return self._park(job, "SQLITE_PROJECTION_CONFLICT")
            except SyncStorageError:
                # If scheduling also fails, the prior durable intent still gates the target.
                pass
            if park_only:
                return self._park(job, "SQLITE_ACK_UNCERTAIN")
            self.state.defer(
                item, RetryPhase.ACK, "SQLITE_ACK_UNCERTAIN", uncertain=True
            )
            return False
        return True

    def verify_target(self, target_id: UUID) -> TargetVerification:
        """Audit explicitly without changing Neo4j or SQLite."""
        identity = self.target.identity()
        with target_writer_lock(identity.id):
            binding = self.state.binding(str(target_id), identity.id)
            if binding is None or (
                binding.target_id,
                binding.database_id,
                binding.database_name,
                binding.owner_path_sha256,
            ) != (
                str(target_id),
                identity.id,
                identity.name,
                sqlite_owner_pin(self.state.database.path),
            ):
                raise TargetMismatch(
                    "No matching SQLite ownership binding for this target"
                )
            confirmed, intents = self.state.audit_rows(binding.target_id)
            records, invalid = self.projection.repository.audit_records(
                check_target=partial(
                    self.target.assert_in_transaction, expected=binding
                )
            )
            expected = {
                event_id: (fingerprint, policy)
                for event_id, fingerprint, policy in confirmed
            }
            pending = {
                event_id: (old, (desired, policy))
                for event_id, old, desired, policy in intents
            }
            findings = [(record_id, "INVALID_GRAPH_SHAPE") for record_id in invalid]
            for record_id, known in expected.items():
                if record_id not in records and record_id not in invalid:
                    findings.append((record_id, "MISSING_CONFIRMED_PROJECTION"))
                elif (
                    record_id in records
                    and records[record_id] != known
                    and pending.get(record_id) != (known[0], records[record_id])
                ):
                    findings.append((record_id, "CONFIRMED_FINGERPRINT_MISMATCH"))
            for record_id in records.keys() - expected.keys():
                if pending.get(record_id) != (None, records[record_id]):
                    findings.append((record_id, "UNTRACKED_GRAPH_RECORD"))
            return TargetVerification(
                binding.target_id,
                len(expected),
                len(records),
                len(pending),
                tuple(sorted(findings)),
            )
