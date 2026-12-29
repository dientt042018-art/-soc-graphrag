"""Read-only Event -> normalized -> raw traceability on the existing runtime.

Reuses the C bundle and the pinned projection algorithm, never applies a
projection. Verification assumes the archive/target remain stable across reads.
"""

from dataclasses import asdict
from uuid import UUID

from soc_graphrag.cdm_core.mapping_engine.toolkit_reports import parse_report
from soc_graphrag.modules.graphrag.graph_retrieval.evidence import (
    EvidenceBundle,
    EvidenceRetrievalService,
    InspectEvidence,
    Request,
    RetrievalStatus,
)
from soc_graphrag.modules.knowledge_graph import projection_v21 as p
from soc_graphrag.modules.knowledge_graph.mapping_v21 import strict_json
from soc_graphrag.modules.knowledge_graph.projection.models import (
    ProjectionContractError,
    ProjectionIntegrityError,
    ProjectionStorageError,
)
from soc_graphrag.modules.normalized_storage.models import (
    NormalizedIntegrityError,
    NormalizedStorageUnavailable,
)
from soc_graphrag.modules.raw_ingestion.errors import (
    RawIntegrityError,
    RawStorageUnavailable,
)

TRACE_VERSION = "evidence-trace-1.0.0"


class TraceabilityMismatch(RuntimeError):
    """Fixed diagnostic, never includes archived payloads."""


def _require(condition: bool) -> None:
    if not condition:
        raise TraceabilityMismatch("ARCHIVE_PROJECTION_MISMATCH")


class EvidenceInspector(EvidenceRetrievalService):
    """C-compatible retrieval with stronger, opt-in Event inspection.

    Use inspect() or retrieve(InspectEvidence(...)). Other C operations are
    unchanged; their results are not implicitly full-lineage verified.
    """

    def inspect(self, record_id: str, *, raw_ordinal: int | None = None) -> EvidenceBundle:
        return self.retrieve(InspectEvidence(record_id, raw_ordinal=raw_ordinal))

    def retrieve(self, req: Request) -> EvidenceBundle:
        try:
            return super().retrieve(req)
        except TraceabilityMismatch:
            return self._bundle(req, RetrievalStatus.ERROR, "TRACEABILITY_MISMATCH")
        except (NormalizedIntegrityError, RawIntegrityError, ProjectionContractError):
            return self._bundle(req, RetrievalStatus.ERROR, "ARCHIVED_LINEAGE_INVALID")
        except ProjectionIntegrityError:
            return self._bundle(req, RetrievalStatus.ERROR, "GRAPH_CONTRACT_OR_INTEGRITY_ERROR")
        except (NormalizedStorageUnavailable, RawStorageUnavailable, ProjectionStorageError):
            return self._bundle(req, RetrievalStatus.ERROR, "STORAGE_OR_SYNC_ERROR")

    def _inspect(self, req, result, data, provenance):
        # C checks ACK/graph (before this call), archive digests, report validity,
        # mapping/schema pins and all raw references. This also enforces its
        # per-request reference/byte budgets before rebuilding the projection.
        status, reason = super()._inspect(req, result, data, provenance)
        props = result["event"]["props"]
        rid = props["record_id"]
        runtime = self.graph.service

        try:
            scoped = runtime.scope_reader.read_graph_event(
                UUID(rid), UUID(self.graph.environment_id), UUID(props["source_id"])
            )
            _require(scoped is not None)
            event, scope = scoped.handoff.event, scoped.scope
            # Match precisely what C read, not just another event with the same ID.
            normal = data["normalized"]
            _require(
                event.payload_json == normal["payload_json"]
                and event.payload_sha256 == normal["payload_sha256"]
                and event.validation_report_sha256 == normal["validation_report_sha256"]
                and event.validation_status == normal["validation_status"]
            )
            refs = []
            _require(len(scoped.handoff.raw_references) == len(scope.evidence))
            for ref, proof in zip(scoped.handoff.raw_references, scope.evidence, strict=True):
                meta = strict_json(ref.reference_json)
                _require(ref.raw_record_id == proof.raw_record_id and meta["sha256"] == proof.payload_sha256)
                refs.append({
                    "ordinal": ref.ordinal, "raw_record_id": str(ref.raw_record_id),
                    "payload_sha256": proof.payload_sha256, "adaptation_pointer": meta["adaptation_pointer"],
                })
            _require(refs == normal["raw_references"])

            # Pure existing runtime mapping/resolution/fingerprint algorithm.
            # No CREATE/MERGE, sync job, apply, or ACK update.
            prepared = runtime.projection.prepare_item(scoped)
            expected = prepared.snapshot
            _require(prepared.record_id == rid and prepared.fingerprint == props["projection_fingerprint"])
            _require(expected.events[0]["props"]["normalized_lineage_sha256"] == props["normalized_lineage_sha256"])

            # Compare actual returned graph content, not just copied digest strings.
            actual = (
                (result["event"],),
                sorted(
                    (node | {"labels": sorted(node["labels"])} for node in data["entities"]),
                    key=lambda n: n["props"]["entity_id"],
                ),
                sorted(data["relationships"], key=lambda e: e["props"]["rel_id"]),
            )
            _require(
                p._canonical(actual)
                == p._canonical((expected.events, expected.entities, expected.relationships))
            )
            _require(result["observations"] == strict_json(expected.events[0]["props"]["observations_json"]))
            # Optional raw display belongs to this exact checked chain.
            if data["raw"] is not None:
                raw = data["raw"]
                proof = scope.evidence[req.raw_ordinal]
                _require(
                    raw["raw_record_id"] == str(proof.raw_record_id)
                    and raw["payload_sha256"] == proof.payload_sha256
                    and raw["binding_id"] == str(proof.binding_id)
                    and raw["source_id"] == str(event.source_id)
                )
            report = parse_report(event.validation_report)
            _require(report.validation_status == event.validation_status)
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            # Malformed archive/handoff fields; don't expose unexpected payloads.
            raise TraceabilityMismatch("ARCHIVE_PROJECTION_MISMATCH") from None

        # Expose replay provenance without exporting source_config/credential
        # snapshots or untrusted Toolkit messages. The digest is not a signature.
        data["traceability"] = {
            "version": TRACE_VERSION,
            "status": "VERIFIED",
            "record_id": rid,
            "checks": {
                "graph_ack_and_fingerprint": True,
                "normalized_and_report_digests": True,
                "all_raw_reference_digests": True,
                "archived_scope_rechecked": True,
                "normalized_lineage_recomputed": True,
                "projection_recomputed": True,
                "graph_content_matched": True,
            },
            "normalized_lineage_sha256": props["normalized_lineage_sha256"],
            "projection_fingerprint": prepared.fingerprint,
            "validation": {
                "status": event.validation_status,
                "report_sha256": event.validation_report_sha256,
                "findings": [asdict(finding) for finding in report.findings],
                "issues": [asdict(issue) for issue in report.issues],
            },
            "scope": {
                "status": scope.status, "reason": scope.reason,
                "provenance_sha256": scope.provenance_sha256,
                "sensor_scope": scope.sensor_scope, "host_scope": scope.host_scope,
                "account_observation_scope": scope.account_observation_scope,
            },
            "raw_references": [
                ref | {
                    "source_snapshot_sha256": proof.source_snapshot_sha256,
                    "dataset_record_ids": list(proof.dataset_record_ids),
                    "binding_id": str(proof.binding_id), "client_id": str(proof.client_id),
                }
                for ref, proof in zip(refs, scope.evidence, strict=True)
            ],
            "coverage": "ONE_EVENT_AND_ITS_REFERENCED_ARCHIVE",
            "normalization_reexecuted": False,
            "toolkit_reexecuted": False,
            "raw_field_lineage_proven": False,
            "authenticity_proven": False,
            "causal_proof": False,
        }
        # A nonexistent raw ordinal remains UNAVAILABLE even if the chain itself
        # is verified; C's output budget is enforced after this extension.
        return status, "TRACEABILITY_VERIFIED" if status == RetrievalStatus.FOUND else reason
