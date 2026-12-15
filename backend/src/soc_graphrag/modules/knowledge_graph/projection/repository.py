"""Single-writer Neo4j repository. Each record is one managed transaction."""

import re
from collections import defaultdict
from collections.abc import Callable

from neo4j import Driver, ManagedTransaction
from neo4j.exceptions import (
    DriverError,
    IncompleteCommit,
    Neo4jError,
    ServiceUnavailable,
    SessionExpired,
)
from neo4j.time import DateTime

from ..schema import (
    GraphNode,
    GraphRelationship,
    GraphSchemaError,
    NodeLabel,
    RelationshipType,
    validate_node,
)
from .artifacts import ProjectionArtifacts
from .builder import projection_fingerprint, validate_graph_shape, validate_unit
from .models import (
    CommitOutcomeUnknown,
    ProjectionConflict,
    ProjectionContractError,
    ProjectionIntegrityError,
    ProjectionResult,
    ProjectionStatus,
    ProjectionStorageError,
    ProjectionUnit,
)

_IDENTITY = {
    NodeLabel.NORMALIZED_RECORD: "record_id",
    NodeLabel.ENTITY_REF: "ref_id",
    NodeLabel.ENTITY: "entity_id",
    NodeLabel.OBSERVATION: "observation_id",
}
_ENDPOINTS = {
    RelationshipType.HAS_PARTICIPANT: (
        NodeLabel.NORMALIZED_RECORD,
        NodeLabel.ENTITY_REF,
    ),
    RelationshipType.HAS_OBSERVATION: (
        NodeLabel.NORMALIZED_RECORD,
        NodeLabel.OBSERVATION,
    ),
    RelationshipType.REFERS_TO: (NodeLabel.OBSERVATION, NodeLabel.ENTITY_REF),
    RelationshipType.RESOLVED_TO: (NodeLabel.ENTITY_REF, NodeLabel.ENTITY),
    RelationshipType.HAS_ADDRESS: (NodeLabel.ENTITY, NodeLabel.ENTITY),
}
_RECORD_CHANGES = frozenset(
    {
        "policy_snapshot_sha256",
        "policy_snapshot_as_of",
        "resolver_version",
        "projection_fingerprint",
    }
)
_REF_CHANGES = frozenset(
    {
        "resolution_status",
        "resolution_evidence",
        "resolution_reasons",
        "network_scope_id",
    }
)
_ROOT_LINEAGE = (
    "record_id",
    "environment_id",
    "source_id",
    "payload_sha256",
    "normalized_lineage_sha256",
    "raw_reference_pins",
)

_RECORD_GRAPH = """
MATCH (record:NormalizedRecord {record_id: $id})
OPTIONAL MATCH (ref:EntityRef {record_id: $id})
WITH record, collect(ref) AS refs
OPTIONAL MATCH (observation:Observation {record_id: $id})
WITH record, refs, collect(observation) AS observations
WITH [record] + refs + observations AS owned
CALL (owned) {
    UNWIND owned AS n
    OPTIONAL MATCH (n)-[edge]-()
    RETURN collect(DISTINCT edge) AS incident
}
CALL (incident) {
    UNWIND [edge IN incident WHERE type(edge) = 'RESOLVED_TO' AND 'Endpoint' IN labels(endNode(edge)) | endNode(edge)] AS endpoint
    OPTIONAL MATCH (endpoint)-[edge:HAS_ADDRESS]-()
    RETURN collect(DISTINCT edge) AS companions
}
WITH owned, incident + companions AS edges
RETURN owned, edges, [edge IN edges | [startNode(edge), endNode(edge)]] AS endpoints
"""

# Fixed type branches allow the relationship uniqueness indexes to serve the lookup.
_RELATIONSHIPS_BY_ID = " UNION ALL ".join(
    f"MATCH (a)-[r:{kind}]->(b) WHERE r.rel_id IN $ids RETURN a, r, b"
    for kind in RelationshipType
)


def _native(value):
    if isinstance(value, DateTime):
        if value.nanosecond % 1_000_000:
            raise ProjectionIntegrityError(
                "Stored graph time has sub-millisecond precision"
            )
        return value.to_native()
    return tuple(value) if isinstance(value, list) else value


def _node(native):
    return GraphNode(
        frozenset(native.labels), {key: _native(value) for key, value in native.items()}
    )


def _edge(native, start, end):
    try:
        return GraphRelationship(
            RelationshipType(native.type),
            validate_node(start),
            validate_node(end),
            {key: _native(value) for key, value in native.items()},
        )
    except (ValueError, KeyError):
        raise ProjectionIntegrityError(
            "Stored relationship has invalid type or endpoints"
        ) from None


def _base(node):
    return next(label for label in _IDENTITY if label in node.labels)


def _properties(node, excluded=()):
    return {key: value for key, value in node.properties.items() if key not in excluded}


def _same_entity(current, desired):
    return current.labels == desired.labels and _properties(
        current, ("display_name",)
    ) == _properties(desired, ("display_name",))


def _validated_existing_node(native):
    node = _node(native)
    try:
        return validate_node(node), node
    except (GraphSchemaError, KeyError):
        raise ProjectionIntegrityError(
            "Existing graph node violates its label or identity contract"
        ) from None


def _read_current(tx, record_id):
    row = tx.run(_RECORD_GRAPH, id=record_id).single()
    if row is None:
        return None
    owned = dict(_validated_existing_node(node) for node in row["owned"])
    nodes = dict(owned)
    identities = {node.element_id for node in row["owned"]}
    edges = {}
    for native, (start, end) in zip(row["edges"], row["endpoints"], strict=True):
        start_id, start_node = _validated_existing_node(start)
        end_id, end_node = _validated_existing_node(end)
        for element, identity, node in (
            (start, start_id, start_node),
            (end, end_id, end_node),
        ):
            if element.element_id not in identities:
                if NodeLabel.ENTITY not in node.labels or identity in nodes:
                    raise ProjectionIntegrityError(
                        "Existing graph has foreign or duplicate record endpoints"
                    )
                identities.add(element.element_id)
                nodes[identity] = node
        edge = _edge(native, start_node, end_node)
        rel_id = edge.properties.get("rel_id")
        if rel_id in edges:
            raise ProjectionIntegrityError(
                "Duplicate relationship in existing record graph"
            )
        edges[rel_id] = edge
    try:
        root = validate_graph_shape(tuple(nodes.values()), tuple(edges.values()))
        actual = projection_fingerprint(tuple(nodes.values()), tuple(edges.values()))
        if root["projection_fingerprint"] != actual:
            raise ProjectionIntegrityError(
                "Stored fingerprint differs from actual record graph"
            )
    except (GraphSchemaError, KeyError, TypeError):
        raise ProjectionIntegrityError(
            "Existing record graph violates the projection contract"
        ) from None
    return root, nodes, edges


def _node_writes(tx, nodes):
    groups = defaultdict(list)
    for node in nodes:
        groups[node.labels].append(node)
    for labels, group in groups.items():
        base = _base(group[0])
        key = _IDENTITY[base]
        suffix = "".join(f":{label}" for label in sorted(labels - {base}))
        query = f"""
            UNWIND $rows AS row
            MERGE (n:{base} {{{key}: row.id}})
            ON CREATE SET n = row.props
            {f"SET n{suffix}" if suffix else ""}
            RETURN count(n) AS affected
        """
        rows = [
            {"id": node.properties[key], "props": dict(node.properties)}
            for node in group
        ]
        _require_count(tx, query, rows=rows, expected=len(rows))


def _relationship_writes(tx, edges):
    groups = defaultdict(list)
    for edge in edges:
        groups[edge.kind].append(edge)
    for kind, group in groups.items():
        start, end = _ENDPOINTS[kind]
        query = f"""
            UNWIND $rows AS row
            MATCH (a:{start} {{{_IDENTITY[start]}: row.start}})
            MATCH (b:{end} {{{_IDENTITY[end]}: row.end}})
            MERGE (a)-[r:{kind} {{rel_id: row.id}}]->(b)
            ON CREATE SET r = row.props
            RETURN count(r) AS affected
        """
        rows = [
            {
                "id": edge.properties["rel_id"],
                "start": edge.start_id,
                "end": edge.end_id,
                "props": dict(edge.properties),
            }
            for edge in group
        ]
        _require_count(tx, query, rows=rows, expected=len(rows))


def _require_count(tx, query, *, expected, **parameters):
    row = tx.run(query, **parameters).single(strict=True)
    if row["affected"] != expected:
        raise ProjectionIntegrityError(
            "A graph write did not match every expected identity"
        )


def _existing_nodes(tx, requested):
    groups = defaultdict(list)
    for identity, node in requested.items():
        groups[_base(node)].append(identity)
    return {
        identity: node
        for base, ids in groups.items()
        for row in tx.run(
            f"MATCH (n:{base}) WHERE n.{_IDENTITY[base]} IN $ids RETURN n", ids=ids
        )
        for identity, node in [_validated_existing_node(row["n"])]
    }


def _preflight(tx, desired_nodes, desired_edges, current_nodes, current_edges):
    missing = {
        key: node for key, node in desired_nodes.items() if key not in current_nodes
    }
    known = _existing_nodes(tx, missing)
    for identity, actual in known.items():
        if NodeLabel.ENTITY not in actual.labels or not _same_entity(
            actual, missing[identity]
        ):
            raise ProjectionConflict(
                "Existing node conflicts with requested identity or record ownership"
            )

    # An existing Endpoint must already have its one correct structural address.
    endpoint_ids = [
        identity
        for identity, node in known.items()
        if NodeLabel.ENDPOINT in node.labels
    ]
    if endpoint_ids:
        rows = tx.run(
            """
            MATCH (a:Entity) WHERE a.entity_id IN $ids
            OPTIONAL MATCH (a)-[r:HAS_ADDRESS]-(b)
            RETURN a.entity_id AS id, collect(r.rel_id) AS edges
        """,
            ids=endpoint_ids,
        )
        wanted = {
            edge.start_id: key
            for key, edge in desired_edges.items()
            if edge.kind is RelationshipType.HAS_ADDRESS
        }
        if any(row["edges"] != [wanted[row["id"]]] for row in rows):
            raise ProjectionIntegrityError(
                "Shared Endpoint lacks its exact address relationship"
            )

    new_edges = {
        key: edge for key, edge in desired_edges.items() if key not in current_edges
    }
    reused = set()
    for row in tx.run(_RELATIONSHIPS_BY_ID, ids=list(new_edges)) if new_edges else ():
        edge = _edge(row["r"], _node(row["a"]), _node(row["b"]))
        key = edge.properties["rel_id"]
        if (
            key in reused
            or new_edges[key] != edge
            or edge.kind is not RelationshipType.HAS_ADDRESS
        ):
            raise ProjectionConflict(
                "Existing relationship ID conflicts with requested endpoints, type or properties"
            )
        reused.add(key)
    return tuple(node for key, node in missing.items() if key not in known), reused


def _recorded_shape(nodes, edges):
    return (
        {
            key: (
                node.labels,
                _properties(
                    node,
                    _RECORD_CHANGES
                    if NodeLabel.NORMALIZED_RECORD in node.labels
                    else _REF_CHANGES,
                ),
            )
            for key, node in nodes.items()
            if NodeLabel.ENTITY not in node.labels
        },
        {
            key: edge
            for key, edge in edges.items()
            if edge.kind
            not in (RelationshipType.RESOLVED_TO, RelationshipType.HAS_ADDRESS)
        },
    )


def _replace_resolution(tx, desired_nodes, current_nodes, changed_edges):
    root = next(
        node
        for node in desired_nodes.values()
        if NodeLabel.NORMALIZED_RECORD in node.labels
    )
    if changed_edges:
        _require_count(
            tx,
            """
            MATCH (:EntityRef)-[r:RESOLVED_TO]->(:Entity)
            WHERE r.rel_id IN $ids DELETE r RETURN count(*) AS affected
        """,
            ids=changed_edges,
            expected=len(changed_edges),
        )
    # SET a value to null explicitly removes a previous verified scope.
    rows = []
    for key, node in desired_nodes.items():
        if (
            NodeLabel.ENTITY_REF in node.labels
            and node.properties != current_nodes[key].properties
        ):
            rows.append(
                {
                    "id": key,
                    "changed": {
                        field: node.properties.get(field) for field in _REF_CHANGES
                    },
                }
            )
    if rows:
        _require_count(
            tx,
            """
            UNWIND $rows AS row MATCH (n:EntityRef {ref_id: row.id})
            SET n += row.changed RETURN count(n) AS affected
        """,
            rows=rows,
            expected=len(rows),
        )
    _require_count(
        tx,
        """
        MATCH (r:NormalizedRecord {record_id: $id}) SET r += $changed
        RETURN count(r) AS affected
    """,
        id=root.properties["record_id"],
        changed={field: root.properties[field] for field in _RECORD_CHANGES},
        expected=1,
    )


class GraphProjectionRepository:
    """The caller must serialize graph writers per database, including maintenance."""

    def __init__(
        self, driver: Driver, artifacts: ProjectionArtifacts, *, database="neo4j"
    ) -> None:
        self.driver = driver
        self.artifacts = artifacts
        self.database = database

    def _read(self, callback):
        try:
            with self.driver.session(database=self.database) as session:
                return session.execute_read(callback)
        except (ServiceUnavailable, SessionExpired, OSError):
            raise ProjectionStorageError(
                "Graph storage is unavailable", retryable=True
            ) from None
        except (DriverError, Neo4jError) as exc:
            raise ProjectionStorageError(
                "Neo4j rejected graph verification", retryable=exc.is_retryable()
            ) from None

    def verify_applied(self, unit: ProjectionUnit, *, check_target) -> None:
        """Verify a committed desired projection without executing any write."""
        validate_unit(unit)
        desired = next(
            node.properties
            for node in unit.nodes
            if NodeLabel.NORMALIZED_RECORD in node.labels
        )

        def verify(tx):
            check_target(tx)
            current = _read_current(tx, unit.record_id)
            if current is None:
                raise ProjectionConflict("Desired graph projection is missing")
            root = current[0]
            if (
                any(root[key] != desired[key] for key in _ROOT_LINEAGE)
                or root["projection_fingerprint"] != unit.fingerprint
            ):
                raise ProjectionConflict(
                    "Desired graph projection no longer matches the confirmed intent"
                )

        self._read(verify)

    def audit_records(self, *, check_target):
        """Check stored graph shape for every record in one explicit target audit."""

        def verify(tx):
            check_target(tx)
            ids = [
                row["id"]
                for row in tx.run(
                    "MATCH (n:NormalizedRecord) RETURN n.record_id AS id ORDER BY id"
                )
            ]
            records = {}
            invalid = set()
            for record_id in ids:
                if not isinstance(record_id, str) or record_id in records:
                    invalid.add(
                        record_id
                        if isinstance(record_id, str)
                        else "<missing-record-id>"
                    )
                    continue
                try:
                    current = _read_current(tx, record_id)
                    if current is None:
                        raise ProjectionIntegrityError(
                            "Graph record disappeared during verification"
                        )
                    root = current[0]
                    records[record_id] = (
                        root["projection_fingerprint"],
                        root["policy_snapshot_sha256"],
                    )
                except (ProjectionIntegrityError, KeyError):
                    invalid.add(record_id)
            return records, invalid

        return self._read(verify)

    def write(
        self,
        unit: ProjectionUnit,
        *,
        expected_current_fingerprint: str | None = None,
        snapshot=None,
        check_target: Callable[[ManagedTransaction], None] | None = None,
    ) -> ProjectionResult:
        if expected_current_fingerprint is not None and (
            not isinstance(expected_current_fingerprint, str)
            or not re.fullmatch(r"[0-9a-f]{64}", expected_current_fingerprint)
        ):
            raise ProjectionContractError(
                "Expected fingerprint must be a SHA-256 digest"
            )
        validate_unit(unit)
        self.artifacts.verify_unit(unit, snapshot)
        callback_completed = False

        def run(tx):
            nonlocal callback_completed
            if check_target is not None:
                check_target(tx)
            status = self._write_transaction(tx, unit, expected_current_fingerprint)
            callback_completed = True
            return status

        try:
            with self.driver.session(database=self.database) as session:
                status = session.execute_write(run)
        except IncompleteCommit:
            raise CommitOutcomeUnknown(
                "Graph commit acknowledgement is unknown", retryable=True
            ) from None
        except (ServiceUnavailable, SessionExpired, OSError):
            if callback_completed:
                raise CommitOutcomeUnknown(
                    "Graph commit acknowledgement is unknown", retryable=True
                ) from None
            raise ProjectionStorageError(
                "Graph storage is unavailable", retryable=True
            ) from None
        except (DriverError, Neo4jError) as exc:
            raise ProjectionStorageError(
                "Neo4j rejected the projection transaction",
                retryable=exc.is_retryable(),
            ) from None
        return ProjectionResult(
            unit.record_id, status, unit.fingerprint, diagnostics=unit.diagnostics
        )

    def _write_transaction(
        self, tx: ManagedTransaction, unit: ProjectionUnit, expected: str | None
    ) -> ProjectionStatus:
        nodes = {validate_node(node): node for node in unit.nodes}
        edges = {edge.properties["rel_id"]: edge for edge in unit.relationships}
        existing = _read_current(tx, unit.record_id)
        old_nodes, old_edges = {}, {}
        if existing is None:
            if expected is not None:
                raise ProjectionConflict("Expected projection does not exist")
            status = ProjectionStatus.CREATED
        else:
            root, old_nodes, old_edges = existing
            desired = nodes[unit.record_id].properties
            if any(root[key] != desired[key] for key in _ROOT_LINEAGE):
                raise ProjectionConflict("Immutable normalized record lineage differs")
            current = root["projection_fingerprint"]
            if current == unit.fingerprint:
                return ProjectionStatus.UNCHANGED
            if current != expected:
                raise ProjectionConflict(
                    "Current projection fingerprint differs from the expected state"
                )
            if _recorded_shape(old_nodes, old_edges) != _recorded_shape(nodes, edges):
                raise ProjectionConflict("Replacement would modify recorded evidence")
            status = ProjectionStatus.REPLACED

        for key in old_nodes.keys() & nodes.keys():
            if NodeLabel.ENTITY in nodes[key].labels and not _same_entity(
                old_nodes[key], nodes[key]
            ):
                raise ProjectionConflict("Shared canonical identity differs")
        creates, reused = _preflight(tx, nodes, edges, old_nodes, old_edges)
        changed = [
            key
            for key, edge in old_edges.items()
            if edge.kind is RelationshipType.RESOLVED_TO and edge != edges.get(key)
        ]
        if status is ProjectionStatus.REPLACED:
            _replace_resolution(tx, nodes, old_nodes, changed)
        _node_writes(tx, creates)
        _relationship_writes(
            tx,
            [
                edge
                for key, edge in edges.items()
                if key not in reused and (key not in old_edges or key in changed)
            ],
        )
        verified = _read_current(tx, unit.record_id)
        if (
            verified is None
            or verified[0]["projection_fingerprint"] != unit.fingerprint
        ):
            raise ProjectionIntegrityError(
                "Written graph differs from the expected projection"
            )
        return status
