"""FIX.06C: deterministic identity matching for checked DS.02 replay handoffs.

This is a read-only resolution stage, not a Neo4j writer. Scope authority remains
with ReplayScopeReader; never construct handoffs from untrusted caller JSON.
"""

from copy import deepcopy
from dataclasses import dataclass
from enum import Enum
from ipaddress import ip_address

from . import mapping_v21 as m
from . import schema_v21 as s

POLICY_VERSION = "replay-identity-1.0.0"


class ObservationPolicy(Enum):
    DISABLED = "disabled"
    DS02_OBSERVED_LABEL = "ds02-observed-label"


@dataclass(frozen=True)
class ResolvedEntity:
    labels: frozenset[str]
    properties: dict


@dataclass(frozen=True)
class ResolvedRelationship:
    relationship_type: str
    record_id: str
    entity_id: str
    properties: dict


@dataclass(frozen=True)
class OccurrenceDecision:
    candidate: m.EntityCandidate
    status: str
    reason: str
    entity_id: str | None = None
    rel_id: str | None = None


@dataclass(frozen=True)
class ResolutionPreview:
    mapping: m.MappingPreview
    entities: tuple[ResolvedEntity, ...]
    relationships: tuple[ResolvedRelationship, ...]
    decisions: tuple[OccurrenceDecision, ...]
    policy: str
    policy_version: str = POLICY_VERSION
    # D must validate the complete plan and assign a real projection version.
    writable: bool = False


def _identity(p, c):
    """Select only scopes allowed by the reviewed replay policy, no inference."""
    if c.entity_type == "IPAddress":
        scope = "sensor_scope" if p["class_uid"] in {2004, 4001, 4003} else "host_scope"
        value = m.normalize(c.observed_value, "ip")
        kind = f"ipv{ip_address(value).version}"
        s.require(c.identity_kind == kind, "candidate IP kind mismatch")
        return scope, f"observed_{kind}", value, {"address": value, "ip_version": ip_address(value).version}
    if c.entity_type == "Account" and c.identity_kind == "label":
        value = m.normalize(c.observed_value, "label")
        return "account_observation_scope", "observed_username", value, {"username": value}
    if c.entity_type == "Device" and c.identity_kind == "hostname":
        # The audited mapping provides exactly this emitting-host observation.
        # A PAM remote hostname or dataset directory is not an emitting device.
        if (p["source_event_type"], c.relationship_type, c.field_path) != (
            "ssh_login_accepted", "OBSERVED_ON", "/unmapped/openssh_observed_hostname"
        ):
            return None
        value = m.normalize(c.observed_value, "hostname")
        return "host_scope", "observed_hostname", value, {"hostname": value}
    if c.entity_type == "Domain" and c.identity_kind == "domain":
        value = m.normalize(c.observed_value, "domain")
        return "sensor_scope", "observed_dns_name", value, {"name": value}
    # No authoritative UID, URL namespace, or other identity is inferred.
    return None


class ScopedIdentityResolver:
    def __init__(self, engine: m.GraphMappingEngine, *, policy: ObservationPolicy = ObservationPolicy.DISABLED):
        s.require(isinstance(engine, m.GraphMappingEngine), "expected reviewed mapping engine")
        s.require(isinstance(policy, ObservationPolicy), "explicit observation policy required")
        self._engine = engine
        self._policy = policy

    def resolve(self, item) -> ResolutionPreview:
        """Resolve a trusted ScopedGraphHandoffItem, not an arbitrary preview.

        Map again via the pinned FIX.06B engine to keep its integrity checks in
        the only public resolution entry point. No database access or mutation.
        """
        preview = self._engine.map(item)
        p = preview.event_properties
        s.validate_event(preview.labels, p)
        entities, edges, decisions, occurrences = {}, {}, [], set()
        for c in preview.candidates:
            occurrence = (c.relationship_type, c.field_path)
            s.require(occurrence not in occurrences, "duplicate candidate occurrence")
            occurrences.add(occurrence)
            s.pointer(c.field_path)
            s.require(c.identity_status in {"FALLBACK_ONLY", "PENDING_RESOLUTION"}, "unknown candidate status")
            if c.identity_status == "FALLBACK_ONLY":
                decisions.append(OccurrenceDecision(c, "FALLBACK_ONLY", c.reason))
                continue
            if self._policy is ObservationPolicy.DISABLED:
                decisions.append(OccurrenceDecision(c, "FALLBACK_ONLY", "OBSERVATION_POLICY_DISABLED"))
                continue
            if p["scope_status"] != "VERIFIED_REPLAY_SCOPE":
                decisions.append(OccurrenceDecision(c, "FALLBACK_ONLY", "NO_VERIFIED_SCOPE"))
                continue
            selected = _identity(p, c)
            if selected is None or selected[0] not in p:
                decisions.append(OccurrenceDecision(c, "FALLBACK_ONLY", "NO_SUPPORTED_IDENTITY_SCOPE"))
                continue
            scope_field, kind, value, specific = selected
            s.require(value == c.canonical_value, "candidate canonical mismatch")
            try:
                s.component(value)
            except s.SchemaV21Error:
                decisions.append(OccurrenceDecision(c, "FALLBACK_ONLY", "CANONICAL_IDENTITY_PLACEHOLDER"))
                continue
            key = dict(environment_id=p["environment_id"], entity_type=c.entity_type,
                       identity_semantics="OBSERVED_LABEL", identity_scope=p[scope_field],
                       identity_kind=kind, identity_value=value)
            eid = s.entity_id(**key)
            ep = dict(key, entity_id=eid, **specific)
            entity = ResolvedEntity(frozenset({"Entity", c.entity_type}), ep)
            s.validate_entity(entity.labels, ep)
            rid = s.relationship_id(p["record_id"], c.relationship_type, c.field_path, eid)
            rp = dict(rel_id=rid, field_path=c.field_path, observed_value=c.observed_value,
                      identity_semantics="OBSERVED_LABEL", **c.qualifiers)
            s.validate_relationship(c.relationship_type, p, ep, rp)
            s.require(eid not in entities or entities[eid] == entity, "entity key collision")
            s.require(rid not in edges, "relationship key collision")
            entities[eid] = entity
            edges[rid] = ResolvedRelationship(c.relationship_type, p["record_id"], eid, rp)
            decisions.append(OccurrenceDecision(c, "RESOLVED_OBSERVED_LABEL", "VERIFIED_REPLAY_OBSERVATION", eid, rid))
        # Mapping observations retain the FIX.06B stage status. Decisions are
        # the authoritative resolution-stage outcome, including fallback.
        return ResolutionPreview(deepcopy(preview), tuple(entities[k] for k in sorted(entities)),
                                 tuple(edges[k] for k in sorted(edges)), tuple(deepcopy(decisions)),
                                 self._policy.value)
