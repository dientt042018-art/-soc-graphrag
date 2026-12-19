"""FIX.05E: verify raw archive and normalized persistence in disposable SQLite.
No connection to live Kafka or Neo4j. Optional migration check uses a read-only backup.
"""
import argparse
import base64
import hashlib
import json
import os
import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from soc_graphrag.cdm_core.resources import RESOURCE_ROOT
from soc_graphrag.infrastructure.kafka.consumer import KafkaRecord
from soc_graphrag.infrastructure.migrations import apply_migrations
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase
from soc_graphrag.modules.acquisition.contracts import (
    TimeContext,
    build_envelope,
    build_partition_key,
    serialize_envelope,
    validate_external_message,
)
from soc_graphrag.modules.normalization.decoder.service import PayloadDecoder
from soc_graphrag.modules.normalization.event_builder import EventBuilderService
from soc_graphrag.modules.normalization.mapping import MappingRegistry, MappingService
from soc_graphrag.modules.normalization.mapping_input import (
    BuildContext,
    MappingInputBuilder,
)
from soc_graphrag.modules.normalization.parsers import (
    ParserConfigRegistry,
    ParserRegistry,
    ParserService,
)
from soc_graphrag.modules.normalization.source_adapter import SourceAdapterService
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry
from soc_graphrag.modules.normalization.validation import ValidationService
from soc_graphrag.modules.normalized_storage import (
    NormalizedEventRepository,
    NormalizedStorageService,
)
from soc_graphrag.modules.normalized_storage.scope_handoff import ReplayScopeReader
from soc_graphrag.modules.raw_ingestion.models import KafkaStreamIdentity
from soc_graphrag.modules.raw_ingestion.repository import RawRepository
from soc_graphrag.modules.source_registry.models import SourceMetadata
from soc_graphrag.modules.source_registry.provisioning import (
    load_config,
    provision_sources,
)
from soc_graphrag.modules.source_registry.repository import SourceRepository
from soc_graphrag.modules.source_registry.scope import (
    SCOPE_KEY,
    apply_scopes,
    load_scope_plan,
    scope_metadata,
    verify_dataset,
)
from soc_graphrag.modules.source_registry.service import SourceRegistryService


def check(ok, message):
    if not ok:
        raise AssertionError(message)


def millis(dt):
    delta = dt - datetime(1970, 1, 1, tzinfo=UTC)
    return delta.days * 86400000 + delta.seconds * 1000 + delta.microseconds // 1000


def expected_time(source, data, clock):
    if source == 'suricata':
        return millis(datetime.fromisoformat(data['timestamp']))
    if source == 'linux_audit':
        return int(Decimal(data['timestamp_text']) * 1000)
    if source == 'apache_access':
        return millis(datetime.strptime(data['timestamp_text'], '%d/%b/%Y:%H:%M:%S %z'))
    return millis(datetime.strptime(f"{clock.year} {data['timestamp_text']} {clock.utc_offset}", '%Y %b %d %H:%M:%S %z'))


def main(toolkit=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--dataset', required=True, type=Path)
    ap.add_argument('--ssh-pack', type=Path, help='Digest-bound Simulator records.jsonl; needed for 266/266')
    ap.add_argument('--migration-source', type=Path, help='Optional existing v9 database; opened read-only and copied to temporary storage')
    ap.add_argument('--scope-plan', type=Path, help='Trusted DS.02 replay scope plan for temporary handoff verification')
    ap.add_argument('--correlation-output', type=Path, help='Write KG.08R.4 results from the scoped SQLite handoff')
    ap.add_argument('--graph-mapping-output', type=Path, help='Write FIX.06B mapping preview audit from the scoped SQLite handoff')
    ap.add_argument('--identity-resolution-output', type=Path, help='Write FIX.06C identity resolution audit from the scoped SQLite handoff')
    ap.add_argument('--projection-output', type=Path, help='Write FIX.06D readback audit from a dedicated Neo4j test target')
    ap.add_argument('--projection-uri', help='Explicit Bolt URI for the disposable Neo4j target')
    ap.add_argument('--projection-database', help='Name of the disposable Neo4j database')
    ap.add_argument('--projection-database-id', help='Verified ID of the disposable Neo4j database')
    ap.add_argument('--projection-user', help='User of the disposable Neo4j database')
    ap.add_argument('--allow-isolated-projection', action='store_true', help='Opt in to FIX.06D writes on the isolated target')
    ap.add_argument('--sync-output', type=Path, help='Write FIX.06E incremental sync audit from a dedicated Neo4j test target')
    ap.add_argument('--sync-journal', type=Path, help='New SQLite journal in the caller’s temporary verification directory')
    ap.add_argument('--sync-uri', help='Explicit Bolt URI for the empty disposable synchronization target')
    ap.add_argument('--sync-database', help='Name of the disposable synchronization database')
    ap.add_argument('--sync-database-id', help='Verified ID of the disposable synchronization database')
    ap.add_argument('--sync-user', help='User for the disposable synchronization database')
    ap.add_argument('--allow-isolated-sync', action='store_true', help='Opt in to FIX.06E writes on the isolated target')
    ap.add_argument('--kg-acceptance-output', type=Path, help='Write the FIX.06F query audit')
    ap.add_argument('--kg-acceptance-journal', type=Path, help='New Journal in the temporary verification directory')
    ap.add_argument('--kg-acceptance-baseline', type=Path, help='Accepted FIX.06E readback audit for comparison')
    ap.add_argument('--kg-acceptance-uri', help='Explicit Bolt URI for an empty disposable Neo4j target')
    ap.add_argument('--kg-acceptance-database', help='Name of the disposable acceptance database')
    ap.add_argument('--kg-acceptance-database-id', help='Verified ID of the disposable acceptance database')
    ap.add_argument('--kg-acceptance-user', help='Dedicated user of the disposable acceptance database')
    ap.add_argument('--allow-isolated-kg-acceptance', action='store_true', help='Opt in to FIX.06F test synchronization')
    args = ap.parse_args()
    if args.correlation_output and not args.scope_plan:
        ap.error('--correlation-output requires --scope-plan')
    if args.graph_mapping_output and not args.scope_plan:
        ap.error('--graph-mapping-output requires --scope-plan')
    if args.identity_resolution_output and not args.scope_plan:
        ap.error('--identity-resolution-output requires --scope-plan')
    if args.projection_output:
        if not all((args.scope_plan, args.projection_uri, args.projection_database,
                    args.projection_database_id, args.projection_user, args.allow_isolated_projection)):
            ap.error('--projection-output requires --scope-plan, explicit projection target options and --allow-isolated-projection')
        if not os.environ.get('SOC_FIX06D_TEST_PASSWORD'):
            ap.error('Set SOC_FIX06D_TEST_PASSWORD for the disposable Neo4j target')
    if args.sync_output or args.sync_journal:
        if not all((args.sync_output, args.sync_journal, args.scope_plan, args.sync_uri, args.sync_database,
                    args.sync_database_id, args.sync_user, args.allow_isolated_sync)):
            ap.error('FIX.06E requires --sync-output, --sync-journal, --scope-plan, explicit sync target options and --allow-isolated-sync')
        if not os.environ.get('SOC_FIX06E_TEST_PASSWORD'):
            ap.error('Set SOC_FIX06E_TEST_PASSWORD for the disposable synchronization target')
        if args.projection_output and (args.sync_uri == args.projection_uri
                                       or args.sync_database_id == args.projection_database_id):
            ap.error('FIX.06D and FIX.06E require separate Neo4j targets')
    if args.kg_acceptance_output or args.kg_acceptance_journal or args.kg_acceptance_baseline:
        if not all((args.kg_acceptance_output, args.kg_acceptance_journal, args.kg_acceptance_baseline,
                    args.scope_plan, args.kg_acceptance_uri, args.kg_acceptance_database,
                    args.kg_acceptance_database_id, args.kg_acceptance_user, args.allow_isolated_kg_acceptance)):
            ap.error('FIX.06F requires output, journal, baseline, --scope-plan and an explicit isolated target opt-in')
        if not args.kg_acceptance_baseline.is_file() or not os.environ.get('SOC_FIX06F_TEST_PASSWORD'):
            ap.error('FIX.06F requires the accepted FIX.06E audit and SOC_FIX06F_TEST_PASSWORD')
        for enabled, uri, db_id in ((args.projection_output, args.projection_uri, args.projection_database_id),
                                    (args.sync_output, args.sync_uri, args.sync_database_id)):
            if enabled and (uri == args.kg_acceptance_uri or db_id == args.kg_acceptance_database_id):
                ap.error('FIX.06F requires a target separate from FIX.06D and FIX.06E')
    outputs = [path.resolve() for path in (args.correlation_output, args.graph_mapping_output,
                                           args.identity_resolution_output, args.projection_output,
                                           args.sync_output, args.sync_journal, args.kg_acceptance_output,
                                           args.kg_acceptance_journal) if path is not None]
    if len(outputs) != len(set(outputs)):
        ap.error('Verification outputs require distinct files')
    if args.kg_acceptance_baseline and args.kg_acceptance_baseline.resolve() in outputs:
        ap.error('The accepted FIX.06E baseline must be separate from all verification outputs')
    with TemporaryDirectory(prefix='soc-fix05e-') as temp:
        directory = Path(temp)
        if args.migration_source:
            verify_upgrade(args.migration_source, directory / 'upgrade.sqlite3')
        result = run(args, directory / 'development.sqlite3', toolkit)
        if result is not None:
            print(json.dumps(result, indent=2, sort_keys=True))


def verify_database(connection):
    check(connection.execute('PRAGMA integrity_check').fetchall() == [('ok',)], 'SQLite integrity_check failed')
    check(not connection.execute('PRAGMA foreign_key_check').fetchall(), 'SQLite foreign_key_check failed')


def snapshot(connection):
    # Compare every application table, including child graph/state rows; not schema catalog.
    tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name <> 'schema_migrations' ORDER BY name")]
    result = {}
    for table in tables:
        quoted = '"' + table.replace('"', '""') + '"'
        result[table] = Counter(connection.execute('SELECT * FROM ' + quoted).fetchall())
    return result


def verify_upgrade(source, destination):
    source = source.resolve(strict=True)
    check(source.is_file(), 'Migration source must be a SQLite file')
    with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as original, closing(sqlite3.connect(destination)) as copy:
        original.backup(copy)
    database = SQLiteDatabase(destination)
    with database.connect(immediate=True) as conn:
        verify_database(conn)
        versions = [row[0] for row in conn.execute('SELECT version FROM schema_migrations ORDER BY version')]
        check(versions == list(range(1, 10)), 'Migration source must have versions 1–9 only')
        before = snapshot(conn)
        check(apply_migrations(conn) == (10,), 'Expected migration 0010 only')
        verify_database(conn)
        check(snapshot(conn) == before, 'Migration changed historical data rows')
    with database.connect(immediate=True) as conn:
        check(apply_migrations(conn) == (), 'Migration reapplication changed catalog')
        check(snapshot(conn) == before, 'Migration reapplication changed data')
    print('UPGRADE COPY: 0010 PASS; all application table rows preserved; source opened read-only')
    print('Historical row counts:', {table: sum(rows.values()) for table, rows in before.items()})


def provision_replay_registry(repository, plan):
    config = load_config(RESOURCE_ROOT / 'source_registry/development-ds02.json')
    result = provision_sources(repository, config)
    check(result.created == 36, 'Expected one environment, one client, 17 sources and 17 bindings')
    expected = len(plan.assignments)
    check(expected == 17, 'Expected 17 replay scope assignments')
    check(apply_scopes(repository, plan) == expected, 'Scope dry-run count mismatch')
    check(apply_scopes(repository, plan, dry_run=False) == expected, 'Scope application count mismatch')
    check(apply_scopes(repository, plan, dry_run=False) == 0, 'Scope reapplication must be a no-op')
    return {(a.producer, a.host_partition): a.external_source_id for a in plan.assignments}


def verify_scoped_handoff(database, plan, rows, storage, reader):
    assignments = {(a.producer, a.host_partition): a for a in plan.assignments}
    by_record = {row['record_id']: row for row in rows}
    seen, breakdown, counts, warnings = set(), Counter(), Counter(), Counter()
    warning_records = []
    archive = RawRepository(database)
    with database.read_only() as conn:
        before = snapshot(conn)
    cursor = None
    while True:
        page = reader.read_graph_events(plan.environment_id, limit=50, after_event_id=cursor)
        ordinary = storage.read_graph_events(plan.environment_id, limit=50, after_event_id=cursor)
        check(tuple(item.handoff for item in page.items) == ordinary.items and
              page.next_after_event_id == ordinary.next_after_event_id, 'Scoped read changed ordinary handoff')
        counts['pages'] += 1
        with archive.read() as raw_reader:
            for item in page.items:
                event, scope = item.handoff.event, item.scope
                key = event.processing_unit_id
                check(key not in seen, 'Duplicate scoped handoff record')
                seen.add(key)
                row = by_record[key]
                assignment = assignments[row['source'], row['host']]
                metadata = scope_metadata(plan, assignment)
                check(scope.status == 'VERIFIED_REPLAY_SCOPE' and len(scope.evidence) == 1, scope.reason)
                check((scope.event_id, scope.environment_id, scope.source_id, scope.provenance_sha256) ==
                      (event.event_id, plan.environment_id, assignment.source_id, plan.provenance_sha256), 'Scope identity mismatch')
                evidence, = scope.evidence
                raw = raw_reader.get_raw_record(evidence.raw_record_id)
                check(raw is not None and raw.source.source_config[SCOPE_KEY] == metadata and
                      (evidence.binding_id, evidence.client_id) == (assignment.binding_id, plan.client_id) and
                      raw.payload_sha256 == evidence.payload_sha256 == row['sha256'] and
                      key in evidence.dataset_record_ids, 'Scope evidence mismatch')
                for field in ('sensor_scope', 'host_scope', 'account_observation_scope'):
                    check(getattr(scope, field) == metadata.get(field), f'{field} mismatch')
                    counts[field] += bool(getattr(scope, field))
                for field in ('account_namespace', 'account_namespace_scope', 'network_scope'):
                    check(field not in metadata and getattr(scope, field, None) is None, f'Unexpected {field}')
                counts[scope.status] += 1
                breakdown[f"{row['source']}/{row['event_type']}"] += 1
                if row['source'] == 'openssh':
                    header = re.match(rb'^\w+\s+\d+ \d\d:\d\d:\d\d (\S+) sshd\[(\d+)\]:', raw.raw_payload)
                    check(header is not None, 'Unknown raw OpenSSH header')
                    fields = json.loads(event.payload_json)['unmapped']
                    pid = fields['openssh_sshd_pid']
                    check(type(pid) is int and pid == int(header[2]), 'OpenSSH PID changed')
                    check(fields['openssh_observed_hostname'] == header[1].decode('ascii'), 'OpenSSH hostname changed')
                    counts['openssh_pid'] += 1
                    counts['openssh_observed_hostname'] += 1
                if event.validation_status == 'VALID_WITH_WARNINGS':
                    warning_records.append(key)
                    for finding in json.loads(event.validation_report)['validation']['findings']:
                        warnings[finding.get('code'), finding.get('path'), finding.get('message')] += 1
        if page.next_after_event_id is None:
            break
        check(cursor != page.next_after_event_id, 'Scope cursor did not advance')
        cursor = page.next_after_event_id
    check(seen == by_record.keys(), 'Incomplete scoped handoff')
    with database.read_only() as conn:
        verify_database(conn)
        check(snapshot(conn) == before, 'Reading scope changed SQLite data')
    return {
        'scope_counts': dict(counts), 'scoped_by_group': dict(breakdown),
        'warning_records': sorted(warning_records),
        'warning_findings': [{'code': code, 'path': path, 'message': message, 'count': count}
                             for (code, path, message), count in warnings.items()],
        'handoff_and_database_unchanged': True,
    }


def run(args, db_path, toolkit):
    root = args.dataset.resolve()
    plan_path = getattr(args, 'scope_plan', None)
    plan = load_scope_plan(plan_path) if plan_path else None
    if plan is not None:
        verify_dataset(plan, root)
    rows = [json.loads(line) for line in (root / 'provenance.jsonl').read_text(encoding='utf-8').splitlines()]
    check(len(rows) == 266, 'Expected DS.02 Development dataset with 266 records')
    clocks = {}
    if args.ssh_pack:
        with args.ssh_pack.open('rb') as file:
            for line in file:
                item = json.loads(line)
                if item.get('time_context'):
                    digest = hashlib.sha256(base64.b64decode(item['payload'], validate=True)).hexdigest()
                    check(digest == item['provenance']['raw_sha256'], 'SSH time pack integrity mismatch')
                    clock = TimeContext.model_validate(item['time_context'])
                    check(digest not in clocks or clocks[digest] == clock, 'Conflicting clock metadata')
                    clocks[digest] = clock
    registry = MappingRegistry.from_directory(allow_draft=True)
    check(len(registry.mappings) == 9, 'Expected 9 mapping files after FIX.05C.2')
    decoder = PayloadDecoder()
    adapter = SourceAdapterService(ProfileRegistry.from_directory(RESOURCE_ROOT / 'source_profiles'))
    parser = ParserService(ParserRegistry.defaults(), ParserConfigRegistry.from_directory(RESOURCE_ROOT / 'parser_configs'))
    check(not parser.preflight(), 'Parser preflight failed')
    input_builder = MappingInputBuilder()
    mapping = MappingService(registry)
    event_builder = EventBuilderService(registry)
    validator = ValidationService(toolkit=toolkit)
    verdicts, schema_counts, reasons = Counter(), Counter(), Counter()
    counts, skipped, warnings, failures = Counter(), Counter(), Counter(), []
    findings = set()
    database = SQLiteDatabase(db_path)
    with database.connect(immediate=True) as conn:
        check(apply_migrations(conn) == tuple(range(1, 11)), 'Expected fresh migrations 0001–0010')
        verify_database(conn)
        repo = SourceRepository(conn)
        if plan is not None:
            env, client = plan.environment_id, plan.client_id
            external_ids = provision_replay_registry(repo, plan)
        else:
            env = repo.create_environment(name='FIX.05E isolated fixture').environment_id
            client = repo.create_client(environment_id=env, name='Fixture relay', client_type='relay').client_id
            external_ids = {}
            for source, host in sorted({(row['source'], row['host']) for row in rows}):
                external = f'fixture-{len(external_ids)}'
                data_source = repo.create_source(environment_id=env, metadata=SourceMetadata(name=external, producer_hint=source, source_type_hint='fixture-type', source_config={}))
                repo.create_binding(environment_id=env, client_id=client, source_id=data_source.source_id, external_source_id=external)
                external_ids[(source, host)] = external
    service = SourceRegistryService(database)
    credential = service.issue_credential(client)
    contexts = {key: service.authorize_ingestion(credential.api_key, external) for key, external in external_ids.items()}
    if plan is not None:
        for assignment in plan.assignments:
            context = contexts[assignment.producer, assignment.host_partition]
            check((context.environment_id, context.client_id, context.source_id, context.binding_id,
                   context.external_source_id) == (plan.environment_id, plan.client_id, assignment.source_id,
                   assignment.binding_id, assignment.external_source_id), 'Authorized registry IDs mismatch')
            check(context.source_config[SCOPE_KEY] == scope_metadata(plan, assignment), 'Scope not present before envelope')
    archive = RawRepository(database)
    storage = NormalizedStorageService(NormalizedEventRepository(database))
    stream = KafkaStreamIdentity(cluster_id='fixture', topic_incarnation='fix05e')
    stored_ids, raw_ids = set(), set()
    replay_count = 0
    classes = {'flow': 4001, 'alert': 2004, 'dns': 4003, 'http_request': 4002, 'user_auth': 3002, 'user_acct': 3002, 'user_start': 3002, 'login_success': 3002}
    for ordinal, row in enumerate(rows):
        source, kind = row['source'], row['event_type']
        group = f'{source}/{kind}'
        try:
            path = (root / row['file']).resolve()
            check(path.is_relative_to(root), 'Raw path escapes dataset')
            with path.open('rb') as f:
                f.seek(row['offset'])
                payload = f.read(row['bytes'])
            digest = hashlib.sha256(payload).hexdigest()
            check(len(payload) == row['bytes'] and digest == row['sha256'], 'Raw hash/size mismatch')
            clock = clocks.get(digest) if source == 'openssh' else None
            if source == 'openssh' and clock is None:
                check(args.ssh_pack is None, 'SSH pack missing digest-bound TimeContext')
                skipped[group] += 1
                continue
            context = contexts[(source, row['host'])]
            message = validate_external_message({
                'contract_version': '1.0', 'message_id': f'fix05e-{ordinal}',
                'external_source_id': context.external_source_id,
                'content_type': 'application/json' if source == 'suricata' else 'text/plain',
                'log_type_hint': 'ssh_login_accepted' if source == 'openssh' else kind,
                'payload_encoding': 'base64', 'payload': base64.b64encode(payload).decode('ascii'),
                'time_context': clock.model_dump() if clock is not None else None,
            })
            envelope = build_envelope(message, context, received_at=context.authorized_at)
            transport = KafkaRecord('fixture.fix05e', 0, ordinal, build_partition_key(context.environment_id, context.source_id), serialize_envelope(envelope), None)
            archived = archive.persist_validated(stream, transport, envelope)
            check(archived.status == 'ARCHIVED' and archived.durable and archived.receipt.raw_record_id is not None, 'Raw archive failed')
            raw_id = archived.receipt.raw_record_id
            check(raw_id not in raw_ids, 'Duplicate raw identity')
            raw_ids.add(raw_id)
            with archive.read() as reader:
                raw = reader.get_raw_record(raw_id)
            check(raw.raw_payload == payload and raw.payload_sha256 == digest, 'Raw read-back mismatch')
            decoded=decoder.decode(raw)
            check(decoded.status=='DECODED', f'Decoder: {decoded.error_code}')
            adapted=adapter.adapt(decoded)
            check(adapted.status=='BYPASSED', f'Adapter: {adapted.status}')
            parsed=parser.parse(adapted)
            check(parsed.status=='PARSED', f'Parser: {parsed.error_code}')
            built=input_builder.build(parsed,BuildContext(processing_run_id="fix05d-acceptance", processing_unit_id=str(row["record_id"])))
            check(built.status=='BUILT', f'Mapping Input: {built.issues}')
            mapped=mapping.map(built)
            check(mapped.classification.status=='CLASSIFIED', f'Classification: {mapped.classification.status}')
            check(mapped.execution is not None and mapped.execution.committable, f'Mapping: {mapped.execution}')
            result=event_builder.build(mapped)
            check(result.event_build_status=='BUILT', f'Event Builder: {result.event_build_issues}')
            event=result.candidate_event
            data=parsed.parsed_record.data
            check(event['class_uid']==classes[kind], 'Wrong class UID')
            check(event['type_uid']==event['class_uid']*100+event['activity_id'], 'Wrong type UID')
            check(type(event['time']) is int and event['time']==expected_time(source,data,clock), 'Timestamp mismatch')
            if kind=='alert':
                uid=event['finding_info']['uid']
                check(uid not in findings, 'Finding UID collision')
                findings.add(uid)
                check(event['finding_info']['analytic']['uid']==str(data['alert']['signature_id']), 'Wrong analytic UID')
                check(event['evidences'][0]['src_endpoint']['ip']==data['src_ip'], 'Wrong alert source IP')
                check(event['evidences'][0]['dst_endpoint']['ip']==data['dest_ip'], 'Wrong alert destination IP')
                again=event_builder.build(mapping.map(input_builder.build(parsed,BuildContext(processing_run_id='fix05c2-replay',processing_unit_id='development-probe'))))
                check(again.candidate_event['finding_info']['uid']==uid, 'Finding UID is not replay-stable')
            if kind=='dns':
                check(event['activity_id']=={'query':1,'answer':2}[data['dns']['type']], 'Wrong DNS activity')
                check(event['query']['hostname']==data['dns']['rrname'], 'DNS query changed')
                check([a['rdata'] for a in event.get('answers',[])]==[a['rdata'] for a in data['dns'].get('answers',[])], 'DNS answers changed')
            if source=='linux_audit':
                check(event['user']['name']==data['message']['acct'], 'Wrong account')
                check(event['status_id']=={'success':1,'failed':2}[data['message']['res']], 'Wrong audit outcome')
                check(event.get('session',{}).get('uid')==(None if data['ses']=='4294967295' else data['ses']), 'Wrong session UID')
            if source=='apache_access':
                check(event['http_request']['http_method']==data['method'], 'Wrong HTTP method')
                check(event['http_response']['code']==data['status_code'], 'Wrong HTTP response')
                target=data['request_target']; url=event['http_request'].get('url',{})
                if target.startswith('/'):
                    path,sep,query=target.partition('?')
                    check(url.get('path')==path and url.get('query_string')==(query if sep else None), 'Wrong HTTP URL components')
                elif target=='*':
                    check(not url, 'Asterisk target is not a URL path')
            validated = validator.validate(result)
            verdicts[(group, validated.processing_status.value)] += 1
            schema_counts[(group, validated.schema_validation_status.value)] += 1
            check(validated.evidence_quality_status == "NOT_ASSESSED", "Unexpected investigative quality assessment")
            check(validated.decision is not None, "Missing technical decision")
            for issue in validated.decision.reasons:
                reasons[(group, issue.code)] += 1
            check(validated.processing_status == 'READY', 'Validation not READY')
            saved = storage.persist(validated)
            check(saved.status == 'STORED' and saved.event is not None, 'Normalized store failed')
            stored = saved.event
            check(stored.event_id not in stored_ids, 'Duplicate event identity')
            stored_ids.add(stored.event_id)
            decision = validated.decision
            check(storage.get_event(stored.event_id) == stored, 'Normalized read-back mismatch')
            check(stored.payload_json.encode('utf-8') == decision.toolkit_result.final.json_bytes, 'Payload changed')
            check(stored.payload_sha256 == hashlib.sha256(stored.payload_json.encode('utf-8')).hexdigest() == decision.validation_payload_sha256, 'Payload hash mismatch')
            check(stored.validation_report == decision.toolkit_report_reference.report_json and stored.validation_report_sha256 == hashlib.sha256(stored.validation_report).hexdigest(), 'Report changed')
            check(stored.event_time == event['time'] and stored.class_uid == event['class_uid'], 'Stored time/class mismatch')
            check(stored.validation_status == validated.schema_validation_status.value and stored.evidence_quality_status == 'NOT_ASSESSED', 'Stored validation status mismatch')
            refs = storage.list_raw_references(stored.event_id)
            check(len(refs) == 1 and refs[0].raw_record_id == raw_id and json.loads(refs[0].reference_json) == decision.raw_refs[0], 'Lineage mismatch')
            # Revalidate and store same candidate under the same identity (not a new ingestion).
            replay = storage.persist(validator.validate(result))
            check(replay.status == 'ALREADY_STORED' and replay.event == stored, 'Idempotent replay failed')
            replay_count += 1
            counts[group]+=1
            for issue in mapped.execution.mapping_issues:
                warnings[(group,issue.code)]+=1
        except Exception as exc:
            failures.append((group,row['record_id'],str(exc)))
    print('Mapping configurations:',len(registry.mappings))
    for group,n in sorted(counts.items()): print(f'{group}: {n} BUILT')
    for group,n in sorted(skipped.items()): print(f'{group}: {n} SKIPPED (no trusted time pack)')
    for group,record,error in failures: print(f'FAIL {group} {record}: {error}')
    print('Technical verdicts:',dict(sorted(verdicts.items())))
    print('Actual Toolkit schema statuses:',dict(sorted(schema_counts.items())))
    print('Decision reason counts:',dict(sorted(reasons.items())))
    print('Nonblocking mapping diagnostics:',dict(warnings))
    print(f'TOTAL: {sum(counts.values())} BUILT, {len(failures)} FAIL, {sum(skipped.values())} SKIPPED')
    check(not failures and sum(counts.values())+sum(skipped.values())==266, 'Acceptance failed')
    check(sum(counts.values())==(266 if args.ssh_pack else 237), 'Unexpected acceptance count')
    ready = sum(n for (group, status), n in verdicts.items() if status == "READY")
    print(f"VALIDATION: {ready} READY, {sum(verdicts.values())-ready} HOLD/RETRY; {sum(skipped.values())} SKIPPED")
    with database.read_only() as conn:
        verify_database(conn)
        row_counts = {table: conn.execute('SELECT count(*) FROM ' + table).fetchone()[0] for table in ('raw_records', 'normalized_events', 'normalized_event_raw_refs', 'graph_projection_state', 'graph_sync_job_items')}
    print('SQLite row counts:', row_counts)
    expected = sum(counts.values())
    check(row_counts == {'raw_records': expected, 'normalized_events': expected, 'normalized_event_raw_refs': expected, 'graph_projection_state': 0, 'graph_sync_job_items': 0}, 'Unexpected SQLite row counts')
    check(len(stored_ids) == len(raw_ids) == replay_count == expected, 'Persistence count mismatch')
    handed_off = set()
    cursor = None
    while True:
        page = storage.read_graph_events(env, limit=50, after_event_id=cursor)
        for item in page.items:
            check(item.event.event_id not in handed_off, 'Duplicate handoff ID')
            handed_off.add(item.event.event_id)
        if page.next_after_event_id is None:
            break
        check(page.next_after_event_id != cursor, 'Handoff cursor did not advance')
        cursor = page.next_after_event_id
    check(handed_off == stored_ids, 'Graph handoff coverage mismatch')
    print(f'PERSISTENCE: {expected} STORED, {replay_count} ALREADY_STORED, {len(handed_off)} HANDOFF; integrity/FK PASS')
    print('Temporary SQLite; no live Kafka; raw worker state not advanced.')
    check(ready == len(rows) and not skipped and not failures, 'Full Development acceptance requires all 266 and trusted SSH pack')
    if plan is not None:
        reader = ReplayScopeReader(database, plan, root)
        result = verify_scoped_handoff(database, plan, rows, storage, reader)
        correlation_output = getattr(args, 'correlation_output', None)
        if correlation_output is not None:
            from kg08r4_correlation import verify_correlations

            correlation = verify_correlations(reader, plan.environment_id, root, correlation_output)
            result['correlation_status'] = correlation['status']
        graph_mapping_output = getattr(args, 'graph_mapping_output', None)
        if graph_mapping_output is not None:
            from fix06b_mapping_verification import verify_mappings

            verify_mappings(reader, plan.environment_id, root, graph_mapping_output,
                            repo_root=Path(__file__).resolve().parents[1])
        identity_resolution_output = getattr(args, 'identity_resolution_output', None)
        if identity_resolution_output is not None:
            from fix06c_resolution_verification import verify_resolution

            verify_resolution(reader, plan.environment_id, root, identity_resolution_output,
                              repo_root=Path(__file__).resolve().parents[1])
        projection_output = getattr(args, 'projection_output', None)
        if projection_output is not None:
            from neo4j import GraphDatabase

            from fix06d_projection_verification import verify_projection
            from soc_graphrag.modules.knowledge_graph.projection_v21 import IsolatedReplayTarget

            target = IsolatedReplayTarget(
                database=args.projection_database, database_id=args.projection_database_id,
                environment_id=str(plan.environment_id), provenance_sha256=plan.provenance_sha256,
                allow_isolated_replay=args.allow_isolated_projection,
            )
            with database.read_only() as conn:
                before_projection = snapshot(conn)
            with GraphDatabase.driver(args.projection_uri, auth=(args.projection_user,
                                                                 os.environ['SOC_FIX06D_TEST_PASSWORD'])) as driver:
                projection = verify_projection(reader, plan.environment_id, root, projection_output,
                                               repo_root=Path(__file__).resolve().parents[1], driver=driver, target=target)
            with database.read_only() as conn:
                verify_database(conn)
                check(snapshot(conn) == before_projection, 'Projection changed temporary SQLite data')
            result['projection_status'] = projection['status']
            result['projection_sqlite_unchanged'] = True
        sync_output = getattr(args, 'sync_output', None)
        if sync_output is not None:
            from neo4j import GraphDatabase

            from fix06e_sync_verification import verify_sync
            from soc_graphrag.modules.knowledge_graph.projection_v21 import IsolatedReplayTarget

            target = IsolatedReplayTarget(
                database=args.sync_database, database_id=args.sync_database_id,
                environment_id=str(plan.environment_id), provenance_sha256=plan.provenance_sha256,
                allow_isolated_replay=args.allow_isolated_sync,
            )
            with database.read_only() as conn:
                before_sync = snapshot(conn)
            auth = (args.sync_user, os.environ['SOC_FIX06E_TEST_PASSWORD'])
            with GraphDatabase.driver(args.sync_uri, auth=auth) as driver:
                synced = verify_sync(reader, plan.environment_id, root, sync_output,
                                     repo_root=Path(__file__).resolve().parents[1], driver=driver,
                                     target=target, journal=args.sync_journal, subprocess_connection=(args.sync_uri, auth))
            with database.read_only() as conn:
                verify_database(conn)
                check(snapshot(conn) == before_sync, 'Synchronization changed temporary normalized SQLite data')
            result['sync_status'] = synced['status']
            result['sync_normalized_sqlite_unchanged'] = True
        kg_output = getattr(args, 'kg_acceptance_output', None)
        if kg_output is not None:
            from neo4j import GraphDatabase

            from fix06f_kg_acceptance import verify_kg
            from soc_graphrag.modules.knowledge_graph.projection_v21 import IsolatedReplayTarget

            target = IsolatedReplayTarget(
                database=args.kg_acceptance_database, database_id=args.kg_acceptance_database_id,
                environment_id=str(plan.environment_id), provenance_sha256=plan.provenance_sha256,
                allow_isolated_replay=args.allow_isolated_kg_acceptance,
            )
            with database.read_only() as conn:
                before_kg = snapshot(conn)
            auth = (args.kg_acceptance_user, os.environ['SOC_FIX06F_TEST_PASSWORD'])
            with GraphDatabase.driver(args.kg_acceptance_uri, auth=auth) as driver:
                kg_result = verify_kg(reader, plan.environment_id, root, kg_output,
                                      repo_root=Path(__file__).resolve().parents[1], driver=driver,
                                      target=target, journal=args.kg_acceptance_journal,
                                      baseline=args.kg_acceptance_baseline)
            with database.read_only() as conn:
                verify_database(conn)
                check(snapshot(conn) == before_kg, 'Knowledge Graph acceptance changed temporary normalized SQLite data')
            result['kg_acceptance_status'] = kg_result['status']
            result['kg_acceptance_normalized_sqlite_unchanged'] = True
        return {
            **result, 'source_bindings_verified': len(contexts), 'scope_applied_before_envelope': True,
            'environment_id': str(env), 'client_id': str(client), 'provenance_sha256': plan.provenance_sha256,
            'assignments': [a.model_dump(mode='json') for a in plan.assignments],
            'ready': ready, 'stored': expected, 'handoff': len(handed_off),
            'replay_already_stored': replay_count, 'sqlite_counts': row_counts,
            'sqlite_integrity': 'PASS', 'sqlite_foreign_keys': 'PASS',
            'schema_statuses': {status: sum(n for (_, outcome), n in schema_counts.items() if outcome == status)
                                for status in {outcome for _, outcome in schema_counts}},
        }
    return None


if __name__ == '__main__':
    main()
