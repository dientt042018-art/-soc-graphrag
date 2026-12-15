"""Retain approved identity evidence bytes in a local content-addressed directory."""

import json
import os
import re
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

from soc_graphrag.cdm_core.mapping_engine.toolkit_reports import (
    ReportError,
    read_json_object,
)

from ..resolution import PolicyError, VerifiedPolicySnapshot, load_policy_snapshot
from ..schema import NodeLabel
from .models import ProjectionIntegrityError

_DIGEST = re.compile(r"[0-9a-f]{64}")
_MAX_ARTIFACT = 8 * 1024**2


class ProjectionArtifacts:
    """Caller-managed disk location. File I/O always precedes the graph transaction."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def _path(self, digest: str) -> Path:
        if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
            raise ProjectionIntegrityError("Invalid projection artifact digest")
        return self.directory / digest

    def read(self, digest: str) -> bytes:
        path = self._path(digest)
        try:
            with path.open("rb") as file:
                data = file.read(_MAX_ARTIFACT + 1)
        except OSError:
            raise ProjectionIntegrityError(
                "Pinned projection artifact is unavailable"
            ) from None
        if not data or len(data) > _MAX_ARTIFACT or sha256(data).hexdigest() != digest:
            raise ProjectionIntegrityError("Pinned projection artifact bytes differ")
        return data

    def _retain(self, digest: str, data: bytes) -> None:
        path = self._path(digest)
        staged = None
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            try:
                with NamedTemporaryFile(dir=self.directory, delete=False) as file:
                    staged = Path(file.name)
                    file.write(data)
                    file.flush()
                    os.fsync(file.fileno())
                if os.name == "nt":
                    # Windows rename fails when the destination already exists.
                    staged.rename(path)
                else:
                    os.link(staged, path)
            except FileExistsError:
                pass
            self.read(digest)
        except OSError:
            raise ProjectionIntegrityError(
                "Could not retain pinned projection artifact"
            ) from None
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)

    def retain_snapshot(
        self,
        manifest_bytes: bytes,
        *,
        approved_sha256: str,
        policy_documents,
        registry_documents,
        evidence_artifacts,
    ) -> VerifiedPolicySnapshot:
        """Publish the manifest last after validating and retaining all dependent bytes."""
        snapshot = load_policy_snapshot(
            manifest_bytes,
            approved_sha256=approved_sha256,
            policy_documents=policy_documents,
            registry_documents=registry_documents,
            evidence_artifacts=evidence_artifacts,
        )
        manifest = read_json_object(manifest_bytes)
        for entry in manifest["policies"]:
            self._retain(entry["sha256"], policy_documents[entry["sha256"]])
        for digest in manifest["registry_sha256"]:
            self._retain(digest, registry_documents[digest])
        for entry in manifest["artifacts"]:
            self._retain(entry["sha256"], evidence_artifacts[entry["artifact_id"]])
        self._retain(approved_sha256, manifest_bytes)
        return snapshot

    def load_snapshot(self, approved_sha256: str) -> VerifiedPolicySnapshot:
        wire, documents = self._read_bundle(approved_sha256)
        try:
            return load_policy_snapshot(
                wire, approved_sha256=approved_sha256, **documents
            )
        except PolicyError:
            raise ProjectionIntegrityError(
                "Retained policy snapshot is invalid"
            ) from None

    def retain_from(
        self, source: "ProjectionArtifacts", approved_sha256: str
    ) -> VerifiedPolicySnapshot:
        wire, documents = source._read_bundle(approved_sha256)
        return self.retain_snapshot(wire, approved_sha256=approved_sha256, **documents)

    def _read_bundle(self, approved_sha256):
        wire = self.read(approved_sha256)
        try:
            manifest = read_json_object(wire)
            return wire, {
                "policy_documents": {
                    p["sha256"]: self.read(p["sha256"]) for p in manifest["policies"]
                },
                "registry_documents": {
                    digest: self.read(digest) for digest in manifest["registry_sha256"]
                },
                "evidence_artifacts": {
                    p["artifact_id"]: self.read(p["sha256"])
                    for p in manifest["artifacts"]
                },
            }
        except (KeyError, TypeError, ReportError):
            raise ProjectionIntegrityError(
                "Retained policy snapshot is invalid"
            ) from None

    def verify_unit(self, unit, snapshot: VerifiedPolicySnapshot | None = None) -> None:
        retained = self.load_snapshot(unit.policy_snapshot_ref.sha256)
        if retained.reference != unit.policy_snapshot_ref or (
            snapshot is not None and snapshot != retained
        ):
            raise ProjectionIntegrityError(
                "Retained snapshot differs from evaluated policy"
            )
        entries = {entry.reference.sha256: entry for entry in retained.entries}
        root = next(
            node for node in unit.nodes if NodeLabel.NORMALIZED_RECORD in node.labels
        )
        try:
            pins = [
                read_json_object(pin.encode("utf-8"))
                for pin in root.properties["raw_reference_pins"]
            ]
            for ordinal, pin in enumerate(pins):
                if (
                    set(pin)
                    != {
                        "version",
                        "raw_record_id",
                        "sha256",
                        "locator_sha256",
                        "ordinal",
                    }
                    or type(pin["version"]) is not int
                    or pin["version"] != 1
                    or type(pin["ordinal"]) is not int
                    or pin["ordinal"] != ordinal
                    or UUID(pin["raw_record_id"]).version != 4
                    or any(
                        not _DIGEST.fullmatch(pin[field])
                        for field in ("sha256", "locator_sha256")
                    )
                ):
                    raise ValueError("invalid raw pin")
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ProjectionIntegrityError(
                "Projection raw lineage pins are invalid"
            ) from None
        for node in unit.nodes:
            props = node.properties
            for wire in node.properties.get("resolution_evidence", ()):
                try:
                    ref = read_json_object(wire.encode("utf-8"))
                    entry = entries[ref["policy"]["sha256"]]
                    raw = ref["raw"]
                    artifact = ref["artifact"]
                    if (
                        ref["version"] != 1
                        or ref["policy_snapshot_sha256"] != retained.reference.sha256
                        or ref["policy"] != asdict(entry.reference)
                        or ref["approval_ref"] != entry.policy.approval_ref
                        or ref["mode"] != entry.policy.evidence_mode
                        or (
                            str(entry.policy.environment_id),
                            str(entry.policy.source_id),
                            entry.policy.object_path,
                            entry.policy.candidate_kind,
                        )
                        != (
                            props["environment_id"],
                            props["source_id"],
                            props["object_path"],
                            props["candidate_kind"],
                        )
                        or type(raw["ordinal"]) is not int
                        or not any({"version": 1, **raw} == pin for pin in pins)
                        or artifact
                        not in [
                            json.loads(json.dumps(asdict(locator)))
                            for locator in entry.evidence
                        ]
                    ):
                        raise ValueError("evidence mismatch")
                except (ValueError, KeyError, TypeError):
                    raise ProjectionIntegrityError(
                        "Projection evidence is outside the retained snapshot or lineage"
                    ) from None
