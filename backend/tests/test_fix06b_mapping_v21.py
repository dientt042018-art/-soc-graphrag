"""Mapping fixtures plus preflight on the actual pinned compiled OCSF schema.

These are not pipeline or Neo4j integration tests.
"""

import json
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest

from soc_graphrag.modules.knowledge_graph import mapping_v21 as m
from soc_graphrag.modules.knowledge_graph import schema_v21 as s

ROOT = Path(__file__).resolve().parents[2]
ENV = UUID('0e94a8d0-f33d-4732-a903-000000000001')
SOURCE = UUID('0e94a8d0-f33d-4732-a903-000000000002')
EVENT = UUID('86a11439-1d25-59f2-8b56-c1214b0e7008')
RAW = UUID('0e94a8d0-f33d-4732-a903-000000000003')
DIGEST = 'a' * 64
SSH = 'linux_auth.ssh_login_accepted'
AUDIT = 'linux_audit.user_auth'
FLOW = 'suricata.flow'
DNS = 'suricata.dns'
ALERT = 'suricata.alert'
HTTP = 'apache_access.http_request'
TIME = 1674491446000


@pytest.fixture(scope='module')
def engine():
    return m.GraphMappingEngine(ROOT / 'resources/graph_mappings', ROOT / 'resources/ocsf/ocsf-1.7.0.compiled.json')


def scope_token(kind, host='mail'):
    return f'ds02:{ENV}:{DIGEST}:{kind}:{host}'


def item(engine, mapping=SSH, *, payload=None, status='VERIFIED_REPLAY_SCOPE', activity=None):
    cid = s.SOURCE_TYPES[mapping][0]
    cfg, _ = engine.configs[cid]
    pin = cfg['source_mappings'][mapping]
    act = activity if activity is not None else pin['activities'][0]
    obj = {'class_uid': cid, 'activity_id': act, 'type_uid': cid * 100 + act, 'time': TIME}
    obj.update(payload or {})
    raw_json = json.dumps(obj, ensure_ascii=False)
    ref = SimpleNamespace(mapping_id=mapping, mapping_version=pin['version'], config_sha256=pin['digests'][0],
                          config_format_version=1, schema_version='1.7.0', class_uid=cid,
                          activity_id=act, type_uid=cid * 100 + act)
    e = SimpleNamespace(event_id=EVENT, environment_id=ENV, source_id=SOURCE, graph_eligible=True,
                        payload_json=raw_json, payload_sha256=sha256(raw_json.encode()).hexdigest(),
                        validation_report=b'{}', validation_report_sha256=sha256(b'{}').hexdigest(),
                        validation_status='VALID', class_uid=cid, schema_version='1.7.0', schema_compile_version=1,
                        schema_sha256=engine.schema_sha256, mapping_ref=ref, event_time=TIME)
    rr = SimpleNamespace(raw_record_id=RAW, ordinal=0, reference_json=json.dumps({
        'kind':'cdm.raw.record.v1', 'raw_record_id':str(RAW), 'environment_id':str(ENV), 'source_id':str(SOURCE),
        'sha256':DIGEST}))
    verified = status == 'VERIFIED_REPLAY_SCOPE'
    proof = SimpleNamespace(raw_record_id=RAW, payload_sha256=DIGEST, source_snapshot_sha256=DIGEST,
                            dataset_record_ids=('fixture',))
    scope = SimpleNamespace(event_id=EVENT, environment_id=ENV, source_id=SOURCE, status=status,
                            reason='FIXTURE', provenance_sha256=DIGEST if verified else None,
                            sensor_scope=scope_token('sensor') if verified and cid in {4001,4003,2004} else None,
                            host_scope=scope_token('host') if verified and cid in {3002,4002} else None,
                            account_observation_scope=scope_token('host-account-label') if verified and cid == 3002 else None,
                            evidence=(proof,) if verified else ())
    return SimpleNamespace(handoff=SimpleNamespace(event=e,raw_references=(rr,)),scope=scope)


def paths(result):
    return {c.field_path:c for c in result.candidates}


@pytest.mark.parametrize('mapping', sorted(s.SOURCE_TYPES))
def test_class_dispatch(engine, mapping):
    result = engine.map(item(engine, mapping))
    cid, subtype = s.SOURCE_TYPES[mapping]
    assert result.labels == s.event_labels(cid)
    assert result.event_properties['source_event_type'] == subtype
    assert result.event_properties['record_id'] == str(EVENT)
    assert result.event_properties['record_time_ms'] == TIME
    assert result.event_properties['projection_version'] == m.PREVIEW_VERSION
    assert not result.writable and not result.candidates
    s.validate_event(result.labels, result.event_properties)


def test_ssh_native_fields(engine):
    data = {'user':{'name':'jhall'},'src_endpoint':{'ip':'172.19.131.174','port':50203},
            'unmapped':{'openssh_sshd_pid':25184,'openssh_observed_hostname':'intranet-server','openssh_auth_method':'password'}}
    result=engine.map(item(engine,payload=data))
    p=result.event_properties
    c=paths(result)
    assert (p['sshd_pid'],p['observed_hostname'],p['account_label'],p['src_port']) == (25184,'intranet-server','jhall',50203)
    assert c['/user/name'].relationship_type=='HAS_ACCOUNT'
    assert c['/src_endpoint/ip'].qualifiers=={'port':50203}
    assert c['/unmapped/openssh_observed_hostname'].relationship_type=='OBSERVED_ON'
    assert all(x.identity_status=='PENDING_RESOLUTION' for x in c.values())
    assert not any(hasattr(x,'entity_id') for x in c.values())
    assert 'account_namespace' not in p and 'network_scope' not in p


@pytest.mark.parametrize('mapping', ['linux_audit.user_auth','linux_audit.user_acct','linux_audit.user_start'])
def test_audit_remote_hostname_not_device(engine,mapping):
    data={'user':{'name':'jhall'},'actor':{'process':{'pid':25184,'path':'/usr/sbin/sshd'}},
          'session':{'uid':'42'}, 'unmapped':{'audit_hostname':'remote.example','audit_serial':123,'audit_type':'USER_AUTH'}}
    result=engine.map(item(engine,mapping,payload=data))
    p=result.event_properties
    assert p['audit_pid']==25184 and p['audit_observed_hostname']=='remote.example'
    assert p['audit_serial']=='123' and p['session_uid']=='42'
    assert 'sshd_pid' not in p and 'src_ip' not in p
    assert not any(c.entity_type=='Device' for c in result.candidates)


def test_native_fields_guarded_by_subtype(engine):
    p=engine.map(item(engine,AUDIT,payload={'unmapped':{'openssh_sshd_pid':12,'openssh_observed_hostname':'fake'}})).event_properties
    assert 'sshd_pid' not in p and 'observed_hostname' not in p


@pytest.mark.parametrize('native', ['0','9007199254740993','18446744073709551615'])
def test_flow_exact_id(engine,native):
    data={'unmapped':{'suricata_flow_id':native},'connection_info':{'protocol_num':6},
          'start_time':TIME-10,'end_time':TIME+10,'src_endpoint':{'ip':'192.0.2.7'},'dst_endpoint':{'ip':'192.0.2.8'}}
    result=engine.map(item(engine,FLOW,payload=data))
    p=result.event_properties
    assert p['native_flow_id']==native and p['start_time_ms']==TIME-10 and p['end_time_ms']==TIME+10
    assert 'src_port' not in p and 'dst_port' not in p
    assert paths(result)['/src_endpoint/ip'].qualifiers=={'protocol_num':6}


@pytest.mark.parametrize('invalid', [True,1,'01','18446744073709551616',None])
def test_invalid_flow_id_not_coerced(engine,invalid):
    result=engine.map(item(engine,FLOW,payload={'unmapped':{'suricata_flow_id':invalid}}))
    assert 'native_flow_id' not in result.event_properties
    assert any(x['field_path']=='/unmapped/suricata_flow_id' for x in result.diagnostics)


def test_http_no_invented_endpoint_or_url(engine):
    data={'src_endpoint':{'ip':'192.0.2.1'},'unmapped':{'apache_request_target':'/login?a=1'},
          'http_request':{'http_method':'GET','url':{'path':'/login','query_string':'a=1'},'version':'1.1'},
          'http_response':{'code':200,'body_length':0}}
    result=engine.map(item(engine,HTTP,payload=data,activity=3))
    p=result.event_properties
    assert (p['request_target'],p['request_path'],p['http_version'],p['response_bytes'])==('/login?a=1','/login','1.1',0)
    assert set(paths(result))=={'/src_endpoint/ip'}
    assert 'dst_port' not in p and 'dst_ip' not in p


def test_dns_repeated_occurrences_and_invalid_type(engine):
    data={'query':{'hostname':'EXAMPLE.COM.','type':'A','packet_uid':3},'rcode':'NOERROR','rcode_id':0,
          'answers':[{'type':'A','rdata':'192.0.2.1','ttl':10},{'type':'A','rdata':'192.0.2.1','ttl':20},
                     {'type':'CNAME','rdata':'Example.NET.'},{'type':'AAAA','rdata':'192.0.2.3'},
                     {'type':'TXT','rdata':'hello'}]}
    result=engine.map(item(engine,DNS,payload=data,activity=2))
    c=paths(result)
    p=result.event_properties
    assert c['/query/hostname'].canonical_value=='example.com'
    assert c['/answers/0/rdata'].qualifiers['ttl']==10 and c['/answers/1/rdata'].qualifiers['ttl']==20
    assert c['/answers/2/rdata'].canonical_value=='example.net'
    assert '/answers/3/rdata' not in c and '/answers/4/rdata' not in c
    assert p['observed_ips']==['192.0.2.1'] and p['rcode']=='NOERROR' and p['rcode_id']==0
    assert len([x for x in json.loads(p['observations_json']) if x['role']=='DNS_ANSWER_OCCURRENCE'])==5


@pytest.mark.parametrize('count',[1,2])
def test_alert_evidence_occurrence_isolation(engine,count):
    evidence=[{'src_endpoint':{'ip':f'192.0.2.{i+1}','port':100+i},
               'dst_endpoint':{'ip':f'198.51.100.{i+1}','port':200+i}} for i in range(count)]
    result=engine.map(item(engine,ALERT,payload={'evidences':evidence,'unmapped':{'suricata_proto':'TCP','suricata_flow_id':'42'}}))
    p=result.event_properties
    c=paths(result)
    assert len(c)==2*count and p['protocol_num']==6
    assert c['/evidences/0/src_endpoint/ip'].qualifiers=={'port':100,'protocol_num':6,'occurrence_index':0}
    if count==2:
        assert 'src_ip' not in p and 'dst_ip' not in p
        assert c['/evidences/1/dst_endpoint/ip'].qualifiers['port']==201
    else:
        assert p['src_ip']=='192.0.2.1' and p['dst_port']==200


@pytest.mark.parametrize('status',['MISSING_SCOPE','REJECTED_SCOPE'])
def test_missing_scope_fallback(engine,status):
    result=engine.map(item(engine,status=status,payload={'user':{'name':'jhall'},'src_endpoint':{'ip':'192.0.2.7'}}))
    assert all(c.identity_status=='FALLBACK_ONLY' for c in result.candidates)
    assert result.event_properties['account_label']=='jhall' and 'host_scope' not in result.event_properties


@pytest.mark.parametrize('ip', ['127.0.0.1','::','fe80::1','224.0.0.1','::ffff:127.0.0.1','fe80::1%eth0'])
def test_special_ips_fallback(engine,ip):
    result=engine.map(item(engine,payload={'src_endpoint':{'ip':ip}}))
    assert result.candidates[0].identity_status=='FALLBACK_ONLY'
    assert result.candidates[0].observed_value==ip


def test_mapped_ipv6_not_flattened(engine):
    result=engine.map(item(engine,payload={'src_endpoint':{'ip':'::ffff:192.0.2.1'}}))
    assert result.event_properties['src_ip']=='::ffff:c000:201'
    assert result.candidates[0].identity_kind=='ipv6'


@pytest.mark.parametrize('label',['?','(unknown)','-','unknown',''])
def test_sentinel_account(engine,label):
    result=engine.map(item(engine,payload={'user':{'name':label}}))
    assert 'account_label' not in result.event_properties
    assert not any(c.identity_status=='PENDING_RESOLUTION' for c in result.candidates)


@pytest.mark.parametrize('target,field,value', [
    ('event','payload_sha256','b'*64), ('event','graph_eligible',False),
    ('event','event_time',0),('event','schema_sha256','b'*64),('event','validation_report_sha256','b'*64),
    ('event','validation_status','INVALID'),('ref','config_sha256','b'*64),('ref','mapping_version','999'),
    ('ref','class_uid',4001),('scope','event_id',RAW),('scope','reason','RAW_REFERENCE_INTEGRITY_MISMATCH'),
    ('scope','host_scope','bad-token'),('scope','evidence',()),('raw','ordinal',1)])
def test_tampered_input_fails_closed(engine,target,field,value):
    i=item(engine)
    e=i.handoff.event
    obj={'event':e,'ref':e.mapping_ref,'scope':i.scope,'raw':i.handoff.raw_references[0]}[target]
    setattr(obj,field,value)
    with pytest.raises((m.GraphMappingError,s.SchemaV21Error)):
        engine.map(i)


def test_unknown_time_not_fabricated(engine):
    i=item(engine)
    e=i.handoff.event
    obj=json.loads(e.payload_json)
    del obj['time']
    e.payload_json=json.dumps(obj)
    e.payload_sha256=sha256(e.payload_json.encode()).hexdigest()
    e.event_time=None
    p=engine.map(i).event_properties
    assert p['time_kind']=='unknown' and 'record_time' not in p and 'record_time_ms' not in p


def test_scope_conflict_not_repaired(engine):
    i=item(engine,status='REJECTED_SCOPE')
    i.scope.host_scope=scope_token('host')
    with pytest.raises(m.GraphMappingError):
        engine.map(i)


def test_array_malformed_rejected(engine):
    with pytest.raises(m.GraphMappingError):
        engine.map(item(engine,ALERT,payload={'evidences':{'src_endpoint':{'ip':'192.0.2.1'}}}))


def test_replay_determinism_and_input_unchanged(engine):
    i=item(engine,payload={'user':{'name':'jhall'}})
    original=deepcopy(i)
    assert engine.map(i)==engine.map(i) and i==original


def test_config_tamper_rejected(tmp_path):
    for p in (ROOT/'resources/graph_mappings').glob('*.yaml'):
        (tmp_path/p.name).write_bytes(p.read_bytes())
    p=tmp_path/'authentication.yaml'
    p.write_bytes(p.read_bytes()+b' ')
    with pytest.raises(m.GraphMappingError,match='digest mismatch'):
        m.GraphMappingEngine(tmp_path, ROOT/'resources/ocsf/ocsf-1.7.0.compiled.json')


def test_exact_observation_pointer(engine):
    i=item(engine,DNS,payload={'answers':[{'type':'A','rdata':'192.0.2.1'}]})
    c=engine.map(i).candidates[0]
    assert m.get(json.loads(i.handoff.event.payload_json),c.field_path)==c.observed_value
