"""FIX.05D acceptance through ValidationService; no SQLite/Kafka/Neo4j writes.
Toolkit uses its normal isolated scratch/report directories.
"""
import argparse
import base64
import hashlib
import json
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from soc_graphrag.cdm_core.resources import RESOURCE_ROOT
from soc_graphrag.modules.acquisition.contracts import TimeContext
from soc_graphrag.modules.normalization.decoder.service import PayloadDecoder
from soc_graphrag.modules.normalization.event_builder import EventBuilderService
from soc_graphrag.modules.normalization.mapping import MappingRegistry, MappingService
from soc_graphrag.modules.normalization.mapping_input import BuildContext, MappingInputBuilder
from soc_graphrag.modules.normalization.parsers import ParserConfigRegistry, ParserRegistry, ParserService
from soc_graphrag.modules.normalization.source_adapter import SourceAdapterService
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry
from soc_graphrag.modules.raw_ingestion.models import RawRecord, SourceSnapshot
from soc_graphrag.modules.normalization.validation import ValidationService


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
    args = ap.parse_args()
    root = args.dataset.resolve()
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
    env, client, cred = uuid4(), uuid4(), uuid4()
    source_ids, binding_ids = {}, {}
    now = datetime.now(UTC)
    classes = {'flow': 4001, 'alert': 2004, 'dns': 4003, 'http_request': 4002, 'user_auth': 3002, 'user_acct': 3002, 'user_start': 3002, 'login_success': 3002}
    for row in rows:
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
            source_key = (source, row['host'])
            source_id = source_ids.setdefault(source_key, uuid4())
            binding_id = binding_ids.setdefault(source_key, uuid4())
            raw = RawRecord(raw_record_id=uuid4(), message_id='fixture-message', contract_version='1.0', content_type='application/json' if source=='suricata' else 'text/plain', log_type_hint='ssh_login_accepted' if source=='openssh' else kind, payload_encoding='base64', raw_payload=payload, payload_size_bytes=len(payload), payload_sha256=digest, source=SourceSnapshot(environment_id=env,client_id=client,source_id=source_id,binding_id=binding_id,credential_id=cred,external_source_id='fixture-source',producer_hint=source,source_type_hint='fixture-type',source_config={},received_at=now,authorized_at=now),archived_at=now,time_context=clock)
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
    print("Validation only; no normalized persistence or graph projection executed.")
    check(ready == len(rows) and not skipped and not failures, "Full Development validation not yet accepted")


if __name__ == '__main__':
    main()
