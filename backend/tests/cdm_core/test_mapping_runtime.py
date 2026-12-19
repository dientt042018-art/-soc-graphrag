import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from soc_graphrag.cdm_core.mapping_engine import (
    ClassificationEngine,
    ConfigPreflight,
    ConfigurationError,
    MappingInput,
    MappingRuntime,
    MappingStatus,
    RuleIndex,
)
from soc_graphrag.cdm_core.mapping_engine.models import ArrayRule, Constant, FieldRule
from soc_graphrag.cdm_core.mapping_engine.transform_executor import TransformExecutor
from soc_graphrag.cdm_core.mapping_engine.transform_registry import TransformRegistry

from ._fixtures import DRAFTS, draft, envelope, write_config


def flow(**changes):
    return envelope(
        data={
            "event_type": "flow",
            "timestamp": "2024-01-01T00:00:02.123456Z",
            "src_ip": "2001:0DB8::1",
            "dest_ip": "192.0.2.2",
            "src_port": 0,
            "dest_port": 443,
            "proto": "tcp",
            "flow_id": 123456,
            "flow": {
                "start": "2024-01-01T00:00:00Z",
                "end": "2024-01-01T00:00:03Z",
                "bytes_toserver": 1200,
                "bytes_toclient": 340,
                "pkts_toserver": 12,
                "pkts_toclient": 3,
            },
            "raw_extra": "fixture-only-value",
            **changes,
        }
    )


def ssh(*, trusted_time=True):
    payload = envelope(
        "openssh",
        "ssh_login_accepted",
        {
            "program": "sshd",
            "result": "Accepted",
            "timestamp_text": "Jan  1 07:00:01",
            "user": "fixture-user",
            "address": "2001:0DB8::2",
            "port": 2222,
            "method": "publickey",
        },
    )
    if trusted_time:
        payload["source_context"]["trusted_time_context"] = {
            "year": 2024,
            "utc_offset": "+07:00",
        }
    return payload


def facts(*, fact_time=True, system="Linux"):
    payload = envelope(
        "ansible",
        "host_facts_snapshot",
        {
            "hostname": "fixture-host",
            "default_ipv4": {
                "address": "192.0.2.3",
                "interface": "eth0",
                "macaddress": "02-00-00-00-00-0A",
            },
            "system": system,
            "distribution": "Ubuntu",
            "distribution_version": "24.04",
        },
    )
    if fact_time:
        payload["parsed_record"]["data"]["date_time"] = {
            "iso8601": "2024-01-01T00:00:04Z"
        }
    payload["source_context"]["trusted_time_context"] = {
        "snapshot_time_iso8601": "2024-01-01T00:00:05Z"
    }
    return payload


def writes(result):
    return {item.target_path: item.value for item in result.staged_writes}


def trace(result, rule_id):
    return next(item for item in result.rule_trace if item.rule_id == rule_id)


def labels(*, policy="omit"):
    return {
        "id": "labels",
        "for_each": "record#/labels",
        "to": "metadata.labels",
        "on_issue": policy,
        "fields": [{"id": "label", "inputs": ["item#"], "to": "."}],
    }


def extensions(*, policy="omit", child_policy="omit"):
    return {
        "id": "extensions",
        "for_each": "record#/extensions",
        "to": "metadata.extensions",
        "on_issue": policy,
        "fields": [
            {"id": "extension-version", "inputs": ["item#/version"], "to": "version"},
            {
                "id": "extension-name",
                "inputs": ["record#/extension_name"],
                "to": "name",
            },
            {
                "id": "extension-uid",
                "inputs": ["context#/source_id"],
                "to": "uid",
                "on_issue": child_policy,
                "when": [{"ref": "item#/add_uid", "op": "eq", "value": True}],
            },
        ],
    }


class MappingRuntimeCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.preflight = ConfigPreflight()
        cls.prepared = tuple(
            cls.preflight.load(path, allow_draft=True) for path in DRAFTS
        )

    def prepare(self, config):
        with TemporaryDirectory() as directory:
            return self.preflight.load(
                write_config(directory, config), allow_draft=True
            )

    def execute(self, payload, prepared=None, *, executor=None):
        index = RuleIndex(self.prepared if prepared is None else (prepared,))
        event = MappingInput.model_validate(payload)
        classification = ClassificationEngine(index).classify(payload)
        self.assertEqual(classification.status, "CLASSIFIED")
        return MappingRuntime(
            index, self.preflight.registry, executor=executor
        ).execute(event, classification)

    def assert_mapped(self, result):
        self.assertEqual(result.status, MappingStatus.MAPPED, result.mapping_issues)
        self.assertTrue(result.committable)
        self.assertTrue(
            all(gate.state == "PRESENT" for gate in result.required_targets)
        )


class MappingRuntimeExamples(MappingRuntimeCase):
    def test_suricata_complete_flow(self):
        result = self.execute(flow())
        self.assert_mapped(result)
        self.assertEqual(result.mapping_ref, self.prepared[0].reference)
        self.assertEqual(
            writes(result),
            {
                "severity_id": 0,
                "connection_info.direction_id": 0,
                "time": 1704067202123,
                "start_time": 1704067200000,
                "end_time": 1704067203000,
                "src_endpoint.ip": "2001:db8::1",
                "dst_endpoint.ip": "192.0.2.2",
                "src_endpoint.port": 0,
                "dst_endpoint.port": 443,
                "connection_info.protocol_num": 6,
                "cumulative_traffic.bytes": 1540,
                "cumulative_traffic.packets": 15,
            },
        )
        self.assertEqual(
            [(item.key, item.value) for item in result.unmapped_entries],
            [("suricata_flow_id", "123456")],
        )
        byte_write = next(
            write for write in result.staged_writes if write.rule_id == "S9"
        )
        self.assertEqual(
            byte_write.source_refs,
            ("record#/flow/bytes_toserver", "record#/flow/bytes_toclient"),
        )
        self.assertEqual(
            byte_write.transform_provenance[0].transform_id, "sum_integers"
        )
        self.assertEqual(result.mapping_issues, ())
        self.assertEqual(len(result.provenance.transform_revisions), 19)

    def test_suricata_skips_both_ports_for_icmp(self):
        result = self.execute(flow(proto="ICMP", src_port="wrong", dest_port="wrong"))
        self.assert_mapped(result)
        self.assertEqual(writes(result)["connection_info.protocol_num"], 1)
        self.assertNotIn("src_endpoint.port", writes(result))
        self.assertNotIn("dst_endpoint.port", writes(result))
        self.assertEqual(
            (trace(result, "S6").outcome, trace(result, "S7").outcome),
            ("SKIPPED", "SKIPPED"),
        )
        self.assertEqual(result.mapping_issues, ())

    def test_ssh_with_trusted_year_and_offset(self):
        result = self.execute(ssh())
        self.assert_mapped(result)
        self.assertEqual(
            writes(result),
            {
                "severity_id": 0,
                "status_id": 1,
                "service.name": "sshd",
                "time": 1704067201000,
                "user.name": "fixture-user",
                "src_endpoint.ip": "2001:db8::2",
                "src_endpoint.port": 2222,
            },
        )
        self.assertEqual(
            [
                (item.key, item.value, item.source_ref)
                for item in result.unmapped_entries
            ],
            [("openssh_auth_method", "publickey", "record#/method")],
        )
        self.assertEqual(
            trace(result, "L1").source_refs,
            ("record#/timestamp_text", "context#/trusted_time_context"),
        )

    def test_ssh_legacy_input_missing_new_fields_is_nonblocking(self):
        result = self.execute(ssh())
        self.assert_mapped(result)
        self.assertTrue(result.committable)
        self.assertEqual(
            [(item.key, item.value) for item in result.unmapped_entries],
            [("openssh_auth_method", "publickey")],
        )
        self.assertEqual(
            {(issue.code, issue.source_ref) for issue in result.mapping_issues},
            {("INPUT_MISSING", "record#/pid"), ("INPUT_MISSING", "record#/hostname")},
        )

    def test_ssh_missing_time_context_does_not_guess(self):
        for context, code in (
            (None, "INPUT_MISSING"),
            ({"year": 2024}, "TIME_CONTEXT_MISSING"),
        ):
            with self.subTest(context=context):
                payload = ssh(trusted_time=False)
                if context is not None:
                    payload["source_context"]["trusted_time_context"] = context
                result = self.execute(payload)
                self.assertEqual(result.status, MappingStatus.MISSING_DATA)
                self.assertFalse(result.committable)
                self.assertNotIn("time", writes(result))
                self.assertEqual(
                    {target.target_path: target.state for target in result.required_targets},
                    {"time": "MISSING", "user.name": "PRESENT", "src_endpoint.ip": "PRESENT"},
                )
                self.assertTrue(
                    any(
                        issue.rule_id == "L1" and issue.code == code
                        for issue in result.mapping_issues
                    )
                )

    def test_ansible_selects_fact_time_and_linux_fields(self):
        result = self.execute(facts())
        self.assert_mapped(result)
        self.assertEqual(
            writes(result),
            {
                "severity_id": 0,
                "device.type_id": 0,
                "time": 1704067204000,
                "device.hostname": "fixture-host",
                "device.ip": "192.0.2.3",
                "device.mac": "02:00:00:00:00:0a",
                "device.os.name": "Ubuntu",
                "device.os.type_id": 200,
                "device.os.version": "24.04",
            },
        )
        self.assertEqual(
            trace(result, "A1").provenance[0].source_ref,
            "record#/date_time/iso8601",
        )
        self.assertEqual(result.unmapped_entries, ())

    def test_ansible_falls_back_to_snapshot_and_skips_non_linux_os(self):
        result = self.execute(facts(fact_time=False, system="Darwin"))
        self.assert_mapped(result)
        self.assertEqual(writes(result)["time"], 1704067205000)
        self.assertFalse(any(path.startswith("device.os.") for path in writes(result)))
        selected = trace(result, "A1").provenance[0]
        self.assertEqual(
            (selected.input_position, selected.source_ref),
            (1, "context#/trusted_time_context/snapshot_time_iso8601"),
        )


class MappingRuntimeRules(MappingRuntimeCase):
    def test_identity_constants_and_required_false_zero_empty_string(self):
        config = draft()
        config["constants"].append(
            {"id": "not-truncated", "to": "metadata.is_truncated", "value": False}
        )
        config["field_rules"].append(
            {"id": "name", "inputs": ["record#/name"], "to": "src_endpoint.name"}
        )
        config["quality_policy"]["required_targets"] += [
            "metadata.is_truncated",
            "severity_id",
            "src_endpoint.name",
        ]
        result = self.execute(flow(name=""), self.prepare(config))
        self.assert_mapped(result)
        self.assertIs(writes(result)["metadata.is_truncated"], False)
        self.assertIs(type(writes(result)["severity_id"]), int)
        self.assertEqual(writes(result)["src_endpoint.name"], "")
        self.assertEqual(trace(result, "name").provenance[0].transform_id, "identity")
        self.assertEqual(trace(result, "not-truncated").source_refs, ())

    def test_missing_and_null_produce_distinct_issues_without_zero_fallback(self):
        payload = flow()
        data = payload["parsed_record"]["data"]
        del data["flow"]["bytes_toclient"]
        data["flow"]["pkts_toclient"] = None
        result = self.execute(payload)
        self.assert_mapped(result)
        self.assertNotIn("cumulative_traffic.bytes", writes(result))
        self.assertNotIn("cumulative_traffic.packets", writes(result))
        self.assertEqual(
            [(i.rule_id, i.code) for i in result.mapping_issues],
            [("S9", "INPUT_MISSING"), ("S10", "INPUT_NULL")],
        )

    def test_activated_invalid_field_respects_block_or_omit(self):
        for on_issue, expected in (
            ("omit", MappingStatus.MAPPED),
            ("block", MappingStatus.INVALID_DATA),
        ):
            with self.subTest(on_issue=on_issue):
                config = draft()
                config["field_rules"][5]["on_issue"] = on_issue
                result = self.execute(
                    flow(src_port="private-fixture"), self.prepare(config)
                )
                self.assertEqual(result.status, expected)
                self.assertNotIn("src_endpoint.port", writes(result))
                self.assertEqual(
                    result.mapping_issues[0].source_ref, "record#/src_port"
                )
                self.assertNotIn("private-fixture", repr(result.mapping_issues))

    def test_invalid_container_is_reported_even_when_another_condition_is_false(self):
        config = draft()
        config["field_rules"][5]["when"].append(
            {"ref": "record#/broken/path", "op": "present"}
        )
        result = self.execute(flow(proto="ICMP", broken=[]), self.prepare(config))
        self.assert_mapped(result)
        self.assertEqual(trace(result, "S6").outcome, "FAILED")
        self.assertEqual(
            [(i.stage, i.source_ref, i.code) for i in result.mapping_issues],
            [("condition", "record#/broken/path", "INVALID_CONTAINER")],
        )

    def test_conditions_use_exact_types_and_distinguish_present_from_null(self):
        config = draft()
        config["field_rules"] += [
            {
                "id": "presence",
                "inputs": ["record#/flag"],
                "to": "metadata.is_truncated",
                "when": [
                    {"ref": "record#/flag", "op": "present"},
                    {"ref": "record#/zero", "op": "present"},
                    {"ref": "record#/empty", "op": "present"},
                ],
            },
            {
                "id": "exact",
                "inputs": ["record#/flag"],
                "to": "is_src_dst_assignment_known",
                "when": [{"ref": "record#/zero", "op": "eq", "value": False}],
            },
            {
                "id": "null-skips",
                "inputs": ["record#/empty"],
                "to": "src_endpoint.name",
                "when": [{"ref": "record#/null_key", "op": "present"}],
            },
        ]
        result = self.execute(
            flow(flag=False, zero=0, empty="", null_key=None), self.prepare(config)
        )
        self.assert_mapped(result)
        self.assertIs(writes(result)["metadata.is_truncated"], False)
        self.assertEqual(trace(result, "exact").outcome, "SKIPPED")
        self.assertEqual(trace(result, "null-skips").outcome, "SKIPPED")

    def test_one_to_many_runs_once_and_rolls_back_if_one_value_is_invalid(self):
        config = draft(1)
        config["field_rules"].append(
            {
                "id": "fanout",
                "inputs": ["record#/shared"],
                "to": ["is_remote", "is_mfa"],
            }
        )
        prepared = self.prepare(config)
        executor = TransformExecutor()
        payload = ssh()
        payload["parsed_record"]["data"].update(
            pid=42, hostname="fixture-host", shared=False
        )
        with patch.object(executor, "execute", wraps=executor.execute) as calls:
            success = self.execute(payload, prepared, executor=executor)
        self.assert_mapped(success)
        self.assertIs(writes(success)["is_remote"], False)
        self.assertIs(writes(success)["is_mfa"], False)
        self.assertEqual(
            sum(c.kwargs["context"].rule_id == "fanout" for c in calls.call_args_list),
            1,
        )

        config["field_rules"][-1]["to"] = ["dst_endpoint.port", "severity_id"]
        config["constants"] = [
            item for item in config["constants"] if item["id"] != "L-C1"
        ]
        config["constants"].append(
            {
                "id": "dest-name",
                "to": "dst_endpoint.name",
                "value": "fixture-destination",
            }
        )
        payload["parsed_record"]["data"]["shared"] = 1234
        failed = self.execute(payload, self.prepare(config))
        self.assert_mapped(failed)
        self.assertNotIn("dst_endpoint.port", writes(failed))
        self.assertNotIn("severity_id", writes(failed))
        self.assertEqual(
            [(i.code, i.target_path) for i in failed.mapping_issues],
            [("INVALID_ENUM_VALUE", "severity_id")],
        )

    def test_runtime_rejects_duplicate_and_prefix_and_preserves_siblings(self):
        for conflict in ("src_endpoint.ip", "src_endpoint"):
            with self.subTest(conflict=conflict):
                original = self.prepared[0]
                config = original.config
                config.field_rules.append(
                    FieldRule(
                        id="bad-writer",
                        inputs=["record#/src_ip"],
                        to=["metadata.correlation_uid", conflict],
                    )
                )
                forged = replace(
                    original,
                    _config_snapshot=config.model_dump_json(
                        by_alias=True, exclude_unset=True
                    ),
                )
                result = self.execute(flow(), forged)
                self.assertEqual(result.status, MappingStatus.CONFLICT)
                self.assertFalse(result.committable)
                self.assertNotIn("metadata.correlation_uid", writes(result))
                self.assertEqual(writes(result)["src_endpoint.port"], 0)
                self.assertEqual(writes(result)["src_endpoint.ip"], "2001:db8::1")
                self.assertTrue(
                    any(i.code == "WRITER_CONFLICT" for i in result.mapping_issues)
                )

    def test_runtime_reserved_targets_block_as_contract_errors(self):
        for reserved in (
            "class_uid",
            "category_uid",
            "activity_id",
            "type_uid",
            "metadata.version",
            "metadata",
            "metadata.product.name",
            "metadata.profiles",
            "unmapped",
            "observables",
        ):
            with self.subTest(reserved=reserved):
                original = self.prepared[0]
                config = original.config
                config.constants.append(
                    Constant(id="bad-constant", to=reserved, value=0)
                )
                forged = replace(
                    original,
                    _config_snapshot=config.model_dump_json(
                        by_alias=True, exclude_unset=True
                    ),
                )
                result = self.execute(flow(), forged)
                self.assertEqual(result.status, MappingStatus.ERROR)
                self.assertNotIn(reserved, writes(result))
                self.assertEqual(result.mapping_issues[0].code, "RESERVED_TARGET")

    def test_status_precedence_preserves_blocking_and_optional_diagnostics(self):
        registry = TransformRegistry()

        def explode(inputs, params, context):
            raise RuntimeError("sensitive fixture text")

        standard = TransformRegistry.p0()
        for name in standard.ids:
            entry = standard.lookup(name)
            registry.register(
                name,
                explode if name == "validate_port" else entry.implementation,
                revision=entry.metadata.version,
            )

        config = self.prepared[0].config
        config.field_rules.append(
            FieldRule(id="duplicate", inputs=["record#/src_ip"], to="src_endpoint.ip")
        )
        forged = replace(
            self.prepared[0],
            _config_snapshot=config.model_dump_json(by_alias=True, exclude_unset=True),
        )
        payload = flow(dest_ip="invalid", timestamp=None)
        executor = TransformExecutor(registry)
        for variant, expected in (
            (None, MappingStatus.INVALID_DATA),
            (forged, MappingStatus.CONFLICT),
        ):
            with self.subTest(expected=expected):
                self.assertEqual(self.execute(payload, variant).status, expected)
        errored = self.execute(payload, forged, executor=executor)
        self.assertEqual(errored.status, MappingStatus.ERROR)
        self.assertFalse(errored.committable)
        self.assertTrue(
            {
                "TRANSFORM_ERROR",
                "WRITER_CONFLICT",
                "INVALID_IP",
                "INPUT_NULL",
                "REQUIRED_TARGET_MISSING",
            }
            <= {issue.code for issue in errored.mapping_issues}
        )
        self.assertNotIn("sensitive fixture text", repr(errored.mapping_issues))

    def test_staged_null_does_not_satisfy_required_target(self):
        original = self.prepared[0]
        config = original.config
        config.target.profiles.append("security_control")
        config.constants.append(Constant(id="null-data", to="policy.data", value=None))
        config.quality_policy.required_targets.append("policy.data")
        forged = replace(
            original,
            _config_snapshot=config.model_dump_json(by_alias=True, exclude_unset=True),
        )
        result = self.execute(flow(), forged)
        self.assertEqual(result.status, MappingStatus.MISSING_DATA)
        self.assertFalse(result.committable)
        self.assertIn("policy.data", writes(result))
        self.assertIsNone(writes(result)["policy.data"])
        self.assertEqual(result.required_targets[-1].state, "NULL")
        self.assertEqual(result.mapping_issues[-1].code, "REQUIRED_TARGET_NULL")

    def test_required_target_owned_by_builder_is_missing_from_staging(self):
        config = draft()
        config["quality_policy"]["required_targets"].append("activity_id")
        result = self.execute(flow(), self.prepare(config))
        self.assertEqual(result.status, MappingStatus.MISSING_DATA)
        self.assertEqual(result.mapping_ref.activity_id, 6)
        self.assertNotIn("activity_id", writes(result))
        self.assertEqual(result.required_targets[-1].state, "MISSING")

    def test_unknown_reference_or_unclassified_envelope_never_executes(self):
        index = RuleIndex(self.prepared)
        payload = flow()
        event = MappingInput.model_validate(payload)
        classification = ClassificationEngine(index).classify(payload)
        runtime = MappingRuntime(index, self.preflight.registry)
        for changes in (
            {"config_sha256": "0" * 64},
            {"mapping_version": "0.3.0"},
            {"activity_id": 1},
            {"config_format_version": 2},
            {"schema_version": "1.6.0"},
            {"type_uid": 0},
        ):
            with self.subTest(changes=changes):
                ref = classification.selected_mapping_ref.model_copy(update=changes)
                result = runtime.execute(
                    event,
                    classification.model_copy(update={"selected_mapping_ref": ref}),
                )
                self.assertEqual(result.status, MappingStatus.ERROR)
                self.assertEqual(result.staged_writes, ())
                self.assertEqual(
                    result.mapping_issues[0].code, "MAPPING_REFERENCE_MISMATCH"
                )
        for changes in ({"status": "NO_MATCH"}, {"selected_mapping_ref": None}):
            result = runtime.execute(event, classification.model_copy(update=changes))
            self.assertEqual(result.mapping_issues[0].code, "CLASSIFICATION_REQUIRED")
        different_source = MappingInput.model_validate(ssh())
        self.assertEqual(
            runtime.execute(different_source, classification).mapping_issues[0].code,
            "MAPPING_SOURCE_MISMATCH",
        )

    def test_indexed_snapshot_and_input_stay_unchanged_without_file_reads_or_reclassification(
        self,
    ):
        prepared = self.prepared[0]
        snapshot = prepared.config.model_dump()
        detached = prepared.config
        detached.field_rules.clear()
        index = RuleIndex(self.prepared)
        payload = flow()
        event = MappingInput.model_validate(payload)
        before = deepcopy(event.model_dump())
        classification = ClassificationEngine(index).classify(payload)
        runtime = MappingRuntime(index, self.preflight.registry)
        with (
            patch.object(
                Path, "open", side_effect=AssertionError("execution read a file")
            ),
            patch.object(
                ClassificationEngine,
                "classify",
                side_effect=AssertionError("execution reclassified"),
            ),
        ):
            result = runtime.execute(event, classification)
        self.assert_mapped(result)
        self.assertEqual(prepared.config.model_dump(), snapshot)
        self.assertEqual(event.model_dump(), before)
        self.assertEqual(
            result.provenance.raw_refs, tuple(before["provenance"]["raw_refs"])
        )
        self.assertIsNot(result.provenance.raw_refs[1], event.provenance.raw_refs[1])
        self.assertFalse(hasattr(result, "candidate_event"))
        with self.assertRaises(ConfigurationError) as error:
            self.preflight.load(DRAFTS[0])
        self.assertEqual(error.exception.issue.code, "DRAFT_NOT_ALLOWED")


class MappingRuntimeArraysAndUnmapped(MappingRuntimeCase):
    def test_object_array_is_ordered_and_contains_item_provenance(self):
        config = draft()
        config["field_rules"].append(extensions())
        config["quality_policy"]["required_targets"].append(
            "metadata.extensions.version"
        )
        result = self.execute(
            flow(
                extensions=[
                    {"version": "2", "add_uid": True, "raw": "a"},
                    {"version": "1", "add_uid": False},
                ],
                extension_name="fixture",
            ),
            self.prepare(config),
        )
        self.assert_mapped(result)
        self.assertEqual(
            writes(result)["metadata.extensions"],
            [
                {"version": "2", "name": "fixture", "uid": "fixture-source"},
                {"version": "1", "name": "fixture"},
            ],
        )
        owner = next(w for w in result.staged_writes if w.rule_id == "extensions")
        self.assertEqual([t.item_index for t in owner.item_traces], [0, 0, 0, 1, 1, 1])
        self.assertEqual(owner.item_traces[0].provenance[0].source_ref, "item#/version")
        self.assertEqual(owner.item_traces[-1].outcome, "SKIPPED")
        self.assertIn("record#/extensions", owner.source_refs)
        self.assertTrue(
            any(
                use.source_ref == "item#/raw" and use.retained_only_in_raw
                for use in result.unmapped_tracking
            )
        )

    def test_primitive_array_keeps_order_and_empty_array(self):
        config = draft()
        config["field_rules"].append(labels())
        prepared = self.prepare(config)
        for items in (["b", "", "a"], []):
            with self.subTest(items=items):
                result = self.execute(flow(labels=items), prepared)
                self.assert_mapped(result)
                self.assertEqual(writes(result)["metadata.labels"], items)
                self.assertEqual(result.mapping_issues, ())

    def test_quality_array_owner_accepts_empty_but_required_item_leaf_is_missing(self):
        config = draft()
        config["field_rules"].append(extensions())
        config["quality_policy"]["required_targets"].extend(
            ["metadata.extensions", "metadata.extensions.version"]
        )
        result = self.execute(flow(extensions=[]), self.prepare(config))
        self.assertEqual(result.status, MappingStatus.MISSING_DATA)
        self.assertEqual(writes(result)["metadata.extensions"], [])
        self.assertEqual(
            [(gate.target_path, gate.state) for gate in result.required_targets[-2:]],
            [
                ("metadata.extensions", "PRESENT"),
                ("metadata.extensions.version", "MISSING"),
            ],
        )

    def test_bad_item_discards_whole_array_and_keeps_index(self):
        for policy, expected in (
            ("omit", MappingStatus.MAPPED),
            ("block", MappingStatus.INVALID_DATA),
        ):
            with self.subTest(policy=policy):
                config = draft()
                config["field_rules"].append(labels(policy=policy))
                result = self.execute(
                    flow(labels=["first", 123, "last"]), self.prepare(config)
                )
                self.assertEqual(result.status, expected)
                self.assertNotIn("metadata.labels", writes(result))
                self.assertEqual(
                    [
                        (
                            issue.rule_id,
                            issue.array_rule_id,
                            issue.item_index,
                            issue.code,
                        )
                        for issue in result.mapping_issues
                    ],
                    [
                        ("label", "labels", 1, "TARGET_TYPE"),
                        ("labels", "labels", 1, "ARRAY_ITEM_EMPTY"),
                        ("labels", "labels", 1, "ARRAY_ITEM_FAILED"),
                    ],
                )
                self.assertFalse(
                    any(
                        use.consumed_by_mapping
                        for use in result.unmapped_tracking
                        if use.source_ref == "item#"
                    )
                )

    def test_object_item_missing_required_field_discards_array(self):
        config = draft()
        config["field_rules"].append(extensions())
        result = self.execute(
            flow(extensions=[{"version": "1"}, {}], extension_name="fixture"),
            self.prepare(config),
        )
        self.assert_mapped(result)
        self.assertNotIn("metadata.extensions", writes(result))
        self.assertTrue(
            any(
                i.code == "ARRAY_ITEM_REQUIRED" and i.item_index == 1
                for i in result.mapping_issues
            )
        )

    def test_child_omit_keeps_valid_item_and_child_block_defers_to_owner(self):
        for child_policy in ("omit", "block"):
            for owner_policy in ("omit", "block"):
                with self.subTest(child=child_policy, owner=owner_policy):
                    config = draft()
                    array = extensions(policy=owner_policy, child_policy=child_policy)
                    array["fields"][2]["inputs"] = ["item#/uid"]
                    config["field_rules"].append(array)
                    payload = flow(
                        extensions=[{"version": "1", "add_uid": True}],
                        extension_name="fixture",
                    )
                    result = self.execute(payload, self.prepare(config))
                    expected = (
                        MappingStatus.MISSING_DATA
                        if child_policy == owner_policy == "block"
                        else MappingStatus.MAPPED
                    )
                    self.assertEqual(result.status, expected)
                    self.assertEqual(
                        "metadata.extensions" in writes(result), child_policy == "omit"
                    )
                    self.assertTrue(
                        any(
                            i.rule_id == "extension-uid" and i.code == "INPUT_MISSING"
                            for i in result.mapping_issues
                        )
                    )

    def test_nested_source_array_and_invalid_for_each_are_rejected(self):
        config = draft()
        config["field_rules"].append(labels(policy="block"))
        prepared = self.prepare(config)
        for source, code in (
            ([["nested"]], "NESTED_ARRAY_SOURCE"),
            ({"value": "scalar"}, "INVALID_ARRAY_SOURCE"),
        ):
            with self.subTest(code=code):
                result = self.execute(flow(labels=source), prepared)
                self.assertEqual(result.status, MappingStatus.INVALID_DATA)
                self.assertNotIn("metadata.labels", writes(result))
                self.assertEqual(result.mapping_issues[0].code, code)

    def test_array_item_runtime_conflict_blocks_even_when_owner_omits(self):
        config = draft()
        config["field_rules"].append(extensions())
        prepared = self.prepare(config)
        model = prepared.config
        rule = model.field_rules[-1]
        self.assertIsInstance(rule, ArrayRule)
        rule.fields.append(
            FieldRule(id="duplicate-child", inputs=["item#/version"], to="version")
        )
        forged = replace(
            prepared,
            _config_snapshot=model.model_dump_json(by_alias=True, exclude_unset=True),
        )
        result = self.execute(
            flow(extensions=[{"version": "1"}], extension_name="fixture"), forged
        )
        self.assertEqual(result.status, MappingStatus.CONFLICT)
        self.assertNotIn("metadata.extensions", writes(result))
        self.assertTrue(
            any(
                i.code == "WRITER_CONFLICT" and i.item_index == 0
                for i in result.mapping_issues
            )
        )

    def test_second_schema_array_dimension_is_rejected_at_runtime(self):
        config = draft(1)
        config["field_rules"].append(
            {
                "id": "factors",
                "for_each": "record#/factors",
                "to": "auth_factors",
                "fields": [
                    {
                        "id": "factor-type",
                        "inputs": ["item#/type"],
                        "to": "factor_type_id",
                    },
                    {
                        "id": "factor-device-type",
                        "inputs": ["item#/device/type"],
                        "to": "device.type_id",
                    },
                    {
                        "id": "factor-device-name",
                        "inputs": ["item#/device/name"],
                        "to": "device.hostname",
                    },
                ],
            }
        )
        prepared = self.prepare(config)
        payload = ssh()
        payload["parsed_record"]["data"]["factors"] = [
            {"type": 0, "device": {"type": 0, "name": "fixture"}}
        ]
        valid = self.execute(payload, prepared)
        self.assert_mapped(valid)
        self.assertEqual(
            writes(valid)["auth_factors"],
            [{"factor_type_id": 0, "device": {"type_id": 0, "hostname": "fixture"}}],
        )

        model = prepared.config
        model.field_rules[-1].fields.append(
            FieldRule(
                id="another-array",
                inputs=["item#/device/name"],
                to="device.network_interfaces.name",
            )
        )
        forged = replace(
            prepared,
            _config_snapshot=model.model_dump_json(by_alias=True, exclude_unset=True),
        )
        result = self.execute(payload, forged)
        self.assertEqual(result.status, MappingStatus.ERROR)
        self.assertNotIn("auth_factors", writes(result))
        self.assertTrue(
            any(
                issue.code == "INVALID_ARRAY_TARGET" and issue.item_index == 0
                for issue in result.mapping_issues
            )
        )

    def test_array_transform_error_blocks_even_when_owner_omits(self):
        standard = TransformRegistry.p0()
        registry = TransformRegistry()

        def fail_invalid_item(inputs, params, context):
            if context.rule_id == "label" and inputs[0].value == "broken":
                raise RuntimeError("private diagnostic text")
            return standard.lookup("identity").implementation(inputs, params, context)

        for name in standard.ids:
            entry = standard.lookup(name)
            registry.register(
                name,
                fail_invalid_item if name == "identity" else entry.implementation,
                revision=entry.metadata.version,
            )
        config = draft()
        config["field_rules"].append(labels())
        result = self.execute(
            flow(labels=["valid", "broken"]),
            self.prepare(config),
            executor=TransformExecutor(registry),
        )
        self.assertEqual(result.status, MappingStatus.ERROR)
        self.assertFalse(result.committable)
        self.assertNotIn("metadata.labels", writes(result))
        self.assertTrue(
            any(
                i.code == "TRANSFORM_ERROR"
                and i.rule_id == "label"
                and i.item_index == 1
                for i in result.mapping_issues
            )
        )
        self.assertNotIn("private diagnostic text", repr(result.mapping_issues))

    def test_allowlist_only_accepts_scalars_including_null_and_tracks_raw(self):
        config = draft()
        config["unmapped_policy"]["allow"] += [
            {"id": "null", "from": "record#/null_value", "key": "null-out"},
            {"id": "object", "from": "record#/private", "key": "object-out"},
            {"id": "array", "from": "record#/list_value", "key": "array-out"},
            {"id": "absent", "from": "record#/absent", "key": "absent-out"},
        ]
        result = self.execute(
            flow(
                null_value=None,
                private={"secret": "sensitive-value"},
                list_value=[0],
                src_port="bad",
            ),
            self.prepare(config),
        )
        self.assert_mapped(result)
        self.assertEqual(
            [(entry.key, entry.value) for entry in result.unmapped_entries],
            [("suricata_flow_id", "123456"), ("null-out", None)],
        )
        self.assertNotIn("unmapped", writes(result))
        self.assertEqual(
            [
                issue.code
                for issue in result.mapping_issues
                if issue.stage == "unmapped"
            ],
            ["UNMAPPED_TYPE", "UNMAPPED_TYPE", "INPUT_MISSING"],
        )
        usage = {use.source_ref: use for use in result.unmapped_tracking}
        self.assertFalse(usage["record#/event_type"].read_for_classification)
        self.assertTrue(usage["record#/event_type"].retained_only_in_raw)
        self.assertTrue(
            usage["record#/flow_id"].read_for_mapping
            and usage["record#/flow_id"].consumed_by_mapping
        )
        self.assertTrue(
            usage["record#/src_port"].failed_during_mapping
            and usage["record#/src_port"].retained_only_in_raw
        )
        self.assertTrue(usage["record#/raw_extra"].retained_only_in_raw)
        self.assertTrue(usage["record#/private/secret"].retained_only_in_raw)
        self.assertNotIn(
            "sensitive-value",
            repr(result.mapping_issues) + repr(result.unmapped_tracking),
        )

    def test_raw_only_policy_with_no_allowlist(self):
        config = draft()
        config["unmapped_policy"]["allow"] = []
        result = self.execute(flow(), self.prepare(config))
        self.assert_mapped(result)
        self.assertEqual(result.unmapped_entries, ())
        usage = next(
            use
            for use in result.unmapped_tracking
            if use.source_ref == "record#/flow_id"
        )
        self.assertTrue(usage.retained_only_in_raw)
        self.assertFalse(usage.read_for_mapping)
