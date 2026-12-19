"""Technical validation replaces per-mapping investigative quality gates."""
import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from soc_graphrag.cdm_core.mapping_engine.processing_decision import (
    ProcessingDecisionEngine, ProcessingStatus, schema_report_acceptable,
)
from soc_graphrag.cdm_core.mapping_engine.toolkit_reports import (
    SchemaValidationStatus, ToolkitFinding,
)
from soc_graphrag.infrastructure.migrations import MIGRATIONS_DIR, apply_migrations
from soc_graphrag.infrastructure.sqlite import SQLiteDatabase

from .test_mapping_runtime import flow
from .test_processing_decision import DecisionCase
from .test_toolkit_adapter import FakeToolkit, finding, wire


class FindingsToolkit(FakeToolkit):
    def __init__(self, findings):
        super().__init__()
        self.findings = findings

    def __call__(self, arguments, **kwargs):
        result = super().__call__(arguments, **kwargs)
        if '--output-dir' not in arguments or '--observables' in arguments:
            return result
        output = Path(arguments[arguments.index('--output-dir') + 1])
        for path in (output / 'reports').glob('*.json'):
            report = json.loads(path.read_bytes())
            report['validation']['findings'] = self.findings
            path.write_bytes(wire(report))
        result.returncode = int(any(f['level'] == 'error' for f in self.findings))
        return result


class TechnicalDecisionTests(DecisionCase):
    def test_no_evidence_policy_required(self):
        unit = self.build_input(flow())
        unit = replace(unit, source=replace(unit.source, attribution_refs=()))
        result = ProcessingDecisionEngine().decide(unit)
        self.assertEqual(result.processing_status, ProcessingStatus.READY, result.reasons)
        self.assertEqual(result.evidence_quality_status, 'NOT_ASSESSED')
        self.assertEqual(result.evidence_quality.policy_id, 'technical-integrity')

    def test_toolkit_warning_not_a_blocker(self):
        unit = self.build_input(flow(), fake=FakeToolkit('warning'))
        result = ProcessingDecisionEngine().decide(unit)
        self.assertEqual(result.processing_status, ProcessingStatus.READY, result.reasons)
        self.assertEqual(result.schema_validation_status, 'VALID_WITH_WARNINGS')
        self.assertIn('validation_class_deprecated', [x.code for x in result.non_blocking_warnings])

    def test_missing_ocsf_field_preserves_invalid_report(self):
        unit = self.build_input(flow(), fake=FindingsToolkit([
            finding('validation_attribute_required_missing', path='dst_endpoint.hostname')]))
        result = ProcessingDecisionEngine().decide(unit)
        self.assertEqual(result.processing_status, ProcessingStatus.READY, result.reasons)
        self.assertEqual(result.schema_validation_status, 'INVALID')
        self.assertEqual(result.evidence_quality_status, 'NOT_ASSESSED')
        self.assertEqual(result.toolkit_result.final, unit.toolkit.final)

    def test_wrong_type_and_core_missing_still_block(self):
        for code, path in [('validation_attribute_wrong_type', 'severity_id'),
                           ('validation_attribute_required_missing', 'time'),
                           ('validation_constraint_failed', 'dst_endpoint')]:
            with self.subTest(code=code, path=path):
                unit = self.build_input(flow(), fake=FindingsToolkit([finding(code, path=path)]))
                result = ProcessingDecisionEngine().decide(unit)
                self.assertEqual(result.processing_status, ProcessingStatus.HOLD)
                self.assertIn('SCHEMA_INVALID', result.decision_reason_codes)

    def test_conflicting_source_and_raw_reference_block(self):
        unit = self.build_input(flow())
        for source in [replace(unit.source, context=unit.source.context.model_copy(update={'producer_type':'other'})),
                       replace(unit.source, provenance=unit.source.provenance.model_copy(update={'raw_refs':['other']}))]:
            with self.subTest(source=source):
                result = ProcessingDecisionEngine().decide(replace(unit, source=source))
                self.assertEqual(result.processing_status, ProcessingStatus.HOLD)

    def test_unavailable_retry_not_ready(self):
        unit = self.build_input(flow(), fake=FakeToolkit('timeout'))
        result = ProcessingDecisionEngine().decide(unit)
        self.assertEqual(result.processing_status, ProcessingStatus.RETRY, result.reasons)

    def test_report_hash_conflict_blocks(self):
        unit = self.build_input(flow())
        validation = replace(unit.toolkit.validation, payload_sha256='0'*64)
        result = ProcessingDecisionEngine().decide(replace(unit, toolkit=replace(unit.toolkit, validation=validation)))
        self.assertEqual(result.processing_status, ProcessingStatus.HOLD)
        self.assertIn('VALIDATION_PAYLOAD_CONFLICT', result.decision_reason_codes)


def test_unknown_missing_field_path_is_not_accepted():
    assert not schema_report_acceptable(SchemaValidationStatus.INVALID, (
        ToolkitFinding('validation_attribute_required_missing', 'error', None, 'missing'),))


def test_migration_upgrade_preserves_old_rows_and_accepts_current_policy():
    import sqlite3
    import shutil
    import pytest
    with TemporaryDirectory() as folder:
        directory = Path(folder) / 'migrations'
        directory.mkdir()
        for path in MIGRATIONS_DIR.glob('*.sql'):
            if not path.name.startswith('0010_'):
                shutil.copy2(path, directory / path.name)
        db = SQLiteDatabase(Path(folder) / 'soc.sqlite3')
        stamp = '2026-01-01T00:00:00.000Z'
        payload = '{"time":123}'
        report = wire({'report_version':1,'event_source':'fixture.json','validation':{'findings':[]}})
        mapping = '{"mapping_id":"suricata.flow"}'
        old_id = '11111111-1111-5111-8111-111111111111'
        with db.connect(immediate=True) as connection:
            assert apply_migrations(connection, directory) == tuple(range(1,10))
            connection.execute('INSERT INTO environments VALUES (?,?,?,?,?,?)',('env','env',None,'ACTIVE',stamp,stamp))
            connection.execute('INSERT INTO data_sources VALUES (?,?,?,?,?,?,?,?,?)',('source','env','source',None,None,'{}','ACTIVE',stamp,stamp))
            row = (old_id,'run','unit','env','source',4001,123,payload,sha256(payload.encode()).hexdigest(),mapping,'1.7.0',1,'a'*64,'[]',report,sha256(report).hexdigest(),'run/unit','VALID','v0.9.0','SATISFIED','suricata.flow','1.1.0','1.2.0',1,stamp)
            sql = 'INSERT INTO normalized_events VALUES ('+','.join('?' for _ in row)+')'
            connection.execute(sql,row)
            before = connection.execute('SELECT * FROM normalized_events').fetchall()
        shutil.copy2(MIGRATIONS_DIR/'0010_validation_simplification.sql', directory)
        with db.connect(immediate=True) as connection:
            assert apply_migrations(connection,directory)==(10,)
            assert connection.execute('SELECT * FROM normalized_events').fetchall()==before
            assert not connection.execute('PRAGMA foreign_key_check').fetchall()
            new = list(row); new[0]='22222222-2222-5222-8222-222222222222'; new[2]='unit2'; new[19:23]=['NOT_ASSESSED','technical-integrity','1.0.0','2.0.0']
            connection.execute(sql,new)
            bad=list(new); bad[0]='33333333-3333-5333-8333-333333333333'; bad[2]='unit3'; bad[17]='INVALID'
            with pytest.raises(sqlite3.IntegrityError): connection.execute(sql,bad)
            bad[14]=wire({'report_version':1,'event_source':'fixture.json','validation':{'findings':[finding('validation_attribute_wrong_type')]}})
            bad[15]=sha256(bad[14]).hexdigest()
            with pytest.raises(sqlite3.IntegrityError): connection.execute(sql,bad)
            bad[14]=wire({'report_version':1,'event_source':'fixture.json','validation':{'findings':[finding('validation_attribute_required_missing',path='dst_endpoint.hostname')]}})
            bad[15]=sha256(bad[14]).hexdigest(); connection.execute(sql,bad)
            assert connection.execute('SELECT count(*) FROM normalized_events').fetchone()==(3,)
