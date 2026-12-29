"""Read-only acceptance on the exact KG.INT.01D development archive."""

import argparse
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.graphrag.graph_retrieval.storage import EvidenceDataAccess


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def verify(database: SQLiteDatabase, environment_id: UUID, baseline: dict, provenance: list[dict]) -> dict:
    """Compare existing archive to a separately digest-pinned D report and DS.02 manifest."""
    records = baseline['record_ids']
    manifest = {row['record_id']: row for row in provenance}
    require(len(manifest) == len(provenance) == len(records) == 266, 'Expected exact DS.02 membership')
    require(set(manifest) == set(records) and len(set(records.values())) == 266, 'Baseline membership mismatch')
    with database.read_only() as conn:
        actual_ids = {row[0] for row in conn.execute('SELECT event_id FROM normalized_events WHERE environment_id=?', (str(environment_id),))}
        actual_raw = {row[0] for row in conn.execute('SELECT raw_record_id FROM raw_records WHERE environment_id=?', (str(environment_id),))}
    require(actual_ids == set(records.values()) and len(actual_raw) == 266, 'Archive membership differs from D')
    reader = EvidenceDataAccess(database, environment_id)
    statuses = Counter()
    raw_ids = set()
    for record_id, event_id in records.items():
        item = reader.read_normalized(UUID(event_id))
        require(item is not None and item.event.graph_eligible and len(item.raw_references) == 1, 'Missing or invalid DS.02 event')
        ref = item.raw_references[0]
        require(ref.payload_sha256 == manifest[record_id]['sha256'], 'Raw reference differs from DS.02 manifest')
        raw = reader.read_raw(ref.raw_record_id, expected_sha256=ref.payload_sha256)
        require(raw is not None and raw.payload_size_bytes == manifest[record_id]['bytes'], 'Raw evidence missing or size mismatch')
        require(raw.source_id == item.event.source_id, 'Source mismatch')
        scoped = EvidenceDataAccess(database, environment_id, source_id=item.event.source_id)
        require(scoped.read_normalized(item.event.event_id) == item, 'Source-scoped event read mismatch')
        require(scoped.read_raw(raw.raw_record_id) == raw, 'Source-scoped raw read mismatch')
        raw_ids.add(str(raw.raw_record_id))
        statuses[item.event.validation_status] += 1
    require(raw_ids == actual_raw, 'Raw reference coverage differs from archive')
    require(dict(statuses) == baseline['validation_statuses'], 'Validation status counts differ from D')
    return {'status': 'PASS', 'mode': 'read-only', 'environment_id': str(environment_id),
            'normalized_verified': len(records), 'raw_verified': len(raw_ids),
            'validation_statuses': dict(statuses), 'scope_reads_verified': len(records),
            'manifest_digest_matches': len(records)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expect-database', required=True, type=Path)
    parser.add_argument('--environment-id', required=True, type=UUID)
    parser.add_argument('--baseline', required=True, type=Path)
    parser.add_argument('--expected-baseline-sha256', required=True)
    parser.add_argument('--provenance', required=True, type=Path)
    parser.add_argument('--expected-provenance-sha256', required=True)
    args = parser.parse_args()
    path = Settings().sqlite_database
    require(path == args.expect_database.resolve(), 'Configured SQLite database differs from expected path')
    baseline_bytes = args.baseline.read_bytes()
    provenance_bytes = args.provenance.read_bytes()
    require(sha256(baseline_bytes).hexdigest() == args.expected_baseline_sha256, 'Baseline digest mismatch')
    require(sha256(provenance_bytes).hexdigest() == args.expected_provenance_sha256, 'Provenance digest mismatch')
    baseline = json.loads(baseline_bytes)
    require(baseline['status'] == 'PASS_VERIFY', 'Baseline must be accepted D final graph report')
    result = verify(SQLiteDatabase(path), args.environment_id, baseline,
                    [json.loads(line) for line in provenance_bytes.splitlines()])
    result.update({'database': str(path), 'baseline_sha256': args.expected_baseline_sha256,
                   'provenance_sha256': args.expected_provenance_sha256})
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
