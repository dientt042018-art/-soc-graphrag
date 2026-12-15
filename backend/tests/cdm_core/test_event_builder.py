import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from soc_graphrag.cdm_core.mapping_engine import (
    ClassificationEngine,
    EventBuilder,
    EventBuildStatus,
    MappingInput,
    MappingRuntime,
    MappingStatus,
    RuleIndex,
)
from soc_graphrag.cdm_core.mapping_engine.reporting import StagedWrite

from ._fixtures import draft
from .test_mapping_runtime import (
    MappingRuntimeCase,
    extensions,
    facts,
    flow,
    labels,
    ssh,
)


class EventBuilderCase(MappingRuntimeCase):
    def run_mapping(self, payload, prepared=None):
        index = RuleIndex(self.prepared if prepared is None else (prepared,))
        classification = ClassificationEngine(index).classify(payload)
        self.assertEqual(classification.status, "CLASSIFIED")
        event = MappingInput.model_validate(payload)
        mapping = MappingRuntime(index, self.preflight.registry).execute(
            event, classification
        )
        return EventBuilder(index, self.preflight.registry), mapping

    def assert_built(self, result):
        self.assertEqual(
            result.event_build_status, EventBuildStatus.BUILT, result.event_build_issues
        )
        self.assertEqual(result.event_build_issues, ())
        self.assertEqual(result.mapping_status, MappingStatus.MAPPED)
        self.assertEqual(result.schema_validation_status, "NOT_RUN")
        self.assertEqual(result.evidence_quality_status, "NOT_ASSESSED")
        self.assertEqual(result.processing_status, "PENDING_VALIDATION")
        self.assertIsInstance(result.candidate_event, dict)
        return result.candidate_event

    def assert_rejected(self, result, code, mapping):
        self.assertIsNone(result.candidate_event)
        self.assertEqual(result.event_build_status, EventBuildStatus.REJECTED)
        self.assertEqual(result.event_build_issues[0].code, code)
        self.assertIs(result.mapping_result, mapping)
        self.assertEqual(result.processing_status, "HOLD")
        self.assertEqual(result.schema_validation_status, "NOT_RUN")
        self.assertEqual(result.evidence_quality_status, "NOT_ASSESSED")

    def owned_fields(self, result, class_key, activity, product):
        ref = result.mapping_ref
        registry = self.preflight.registry
        definition = registry.get_class_by_name(class_key)
        uid = definition["uid"]
        self.assertEqual((ref.class_uid, ref.activity_id), (uid, activity))
        self.assertIn(str(activity), registry.get_enum(uid, "activity_id"))
        self.assertIn(str(ref.type_uid), registry.get_enum(uid, "type_uid"))
        return {
            "class_uid": uid,
            "category_uid": definition["category_uid"],
            "activity_id": activity,
            "type_uid": uid * 100 + activity,
            "metadata": {"version": "1.7.0", "product": {"name": product}},
        }


class EventBuilderIntegrationTests(EventBuilderCase):
    def test_suricata_builds_complete_event_with_siblings(self):
        builder, mapping = self.run_mapping(flow())
        result = builder.build(mapping)
        event = self.assert_built(result)
        expected = self.owned_fields(result, "network_activity", 6, "Suricata")
        self.assertEqual(
            event,
            {
                **expected,
                "time": 1704067202123,
                "start_time": 1704067200000,
                "end_time": 1704067203000,
                "severity_id": 0,
                "src_endpoint": {"ip": "2001:db8::1", "port": 0},
                "dst_endpoint": {"ip": "192.0.2.2", "port": 443},
                "connection_info": {"direction_id": 0, "protocol_num": 6},
                "cumulative_traffic": {"bytes": 1540, "packets": 15},
                "unmapped": {"suricata_flow_id": "123456"},
            },
        )
        self.assertIs(type(event["severity_id"]), int)
        self.assertEqual(result.unmapped_tracking, mapping.unmapped_tracking)
        self.assertTrue(
            any(
                use.source_ref == "record#/raw_extra" and use.retained_only_in_raw
                for use in result.unmapped_tracking
            )
        )

    def test_openssh_builds_authentication_event(self):
        builder, mapping = self.run_mapping(ssh())
        result = builder.build(mapping)
        event = self.assert_built(result)
        expected = self.owned_fields(result, "authentication", 1, "OpenSSH sshd")
        self.assertEqual(
            event,
            {
                **expected,
                "time": 1704067201000,
                "severity_id": 0,
                "status_id": 1,
                "service": {"name": "sshd"},
                "user": {"name": "fixture-user"},
                "src_endpoint": {"ip": "2001:db8::2", "port": 2222},
                "unmapped": {"openssh_auth_method": "publickey"},
            },
        )

    def test_ansible_builds_nested_linux_os_and_omits_empty_metadata(self):
        builder, mapping = self.run_mapping(facts())
        result = builder.build(mapping)
        event = self.assert_built(result)
        expected = self.owned_fields(result, "inventory_info", 2, "Ansible")
        self.assertEqual(
            event,
            {
                **expected,
                "time": 1704067204000,
                "severity_id": 0,
                "device": {
                    "type_id": 0,
                    "hostname": "fixture-host",
                    "ip": "192.0.2.3",
                    "mac": "02:00:00:00:00:0a",
                    "os": {"name": "Ubuntu", "type_id": 200, "version": "24.04"},
                },
            },
        )

    def test_ansible_skips_empty_os_parent_and_uses_snapshot_time(self):
        builder, mapping = self.run_mapping(facts(fact_time=False, system="Darwin"))
        event = self.assert_built(builder.build(mapping))
        self.assertNotIn("os", event["device"])
        self.assertNotIn("profiles", event["metadata"])
        self.assertNotIn("vendor_name", event["metadata"]["product"])
        self.assertNotIn("unmapped", event)
        self.assertEqual(event["time"], 1704067205000)

    def test_metadata_vendor_and_configured_profiles_preserve_order(self):
        config = draft()
        config["target"]["product"]["vendor_name"] = "Fixture vendor"
        config["target"]["profiles"] = ["security_control", "datetime"]
        builder, mapping = self.run_mapping(flow(), self.prepare(config))
        event = self.assert_built(builder.build(mapping))
        self.assertEqual(
            event["metadata"],
            {
                "version": "1.7.0",
                "product": {"name": "Suricata", "vendor_name": "Fixture vendor"},
                "profiles": ["security_control", "datetime"],
            },
        )

    def test_provenance_remains_outside_json_and_is_detached(self):
        builder, mapping = self.run_mapping(flow())
        result = builder.build(mapping)
        event = self.assert_built(result)
        json.dumps(event, allow_nan=False)
        expected = mapping.provenance
        provenance = result.provenance
        self.assertEqual(
            (provenance.processing_run_id, provenance.processing_unit_id),
            (expected.processing_run_id, expected.processing_unit_id),
        )
        self.assertEqual(
            (provenance.environment_id, provenance.source_id),
            (expected.environment_id, expected.source_id),
        )
        self.assertEqual(provenance.raw_refs, ("fixture:1", {"record": "fixture:2"}))
        self.assertEqual(provenance.transform_revisions, expected.transform_revisions)
        self.assertEqual(provenance.mapping_ref, mapping.mapping_ref)
        self.assertEqual(provenance.config_sha256, mapping.mapping_ref.config_sha256)
        self.assertEqual(provenance.schema_version, "1.7.0")
        self.assertTrue(
            {
                "mapping_ref",
                "processing_run_id",
                "raw_refs",
                "transform_revisions",
                "unmapped_tracking",
            }.isdisjoint(event)
        )
        provenance.raw_refs[1]["record"] = "updated"
        self.assertEqual(mapping.provenance.raw_refs[1], {"record": "fixture:2"})


class EventBuilderGateTests(EventBuilderCase):
    def test_blocked_result_with_triage_writes_stops_before_index_lookup(self):
        payload = ssh(trusted_time=False)
        del payload["parsed_record"]["data"]["user"]
        builder, mapping = self.run_mapping(payload)
        self.assertTrue(mapping.staged_writes)
        self.assertEqual(mapping.status, MappingStatus.MISSING_DATA)
        with patch.object(
            builder.index,
            "get_prepared",
            side_effect=AssertionError("gate looked up the mapping"),
        ):
            rejected = builder.build(mapping)
        self.assert_rejected(rejected, "MAPPING_NOT_COMMITTABLE", mapping)
        self.assertEqual(rejected.mapping_issues, mapping.mapping_issues)
        self.assertEqual(rejected.unmapped_tracking, mapping.unmapped_tracking)
        self.assertEqual(rejected.provenance.raw_refs, mapping.provenance.raw_refs)

    def test_missing_and_invalid_mapping_reference(self):
        builder, mapping = self.run_mapping(flow())
        for ref, expected in (
            (None, "MAPPING_REFERENCE_REQUIRED"),
            ({}, "INVALID_MAPPING_REFERENCE"),
            (
                mapping.mapping_ref.model_copy(update={"activity_id": True}),
                "INVALID_MAPPING_REFERENCE",
            ),
        ):
            with self.subTest(ref=ref):
                modified = replace(mapping, mapping_ref=ref)
                self.assert_rejected(builder.build(modified), expected, modified)

    def test_reference_must_match_full_registered_identity(self):
        builder, mapping = self.run_mapping(flow())
        for update in (
            {"mapping_id": "absent"},
            {"mapping_version": "9.0.0"},
            {"config_sha256": "0" * 64},
            {"schema_version": "1.6.0"},
            {"config_format_version": 2},
            {"class_uid": 3002},
        ):
            with self.subTest(update=update):
                modified = replace(
                    mapping, mapping_ref=mapping.mapping_ref.model_copy(update=update)
                )
                self.assert_rejected(
                    builder.build(modified), "MAPPING_REFERENCE_MISMATCH", modified
                )

    def test_invalid_class_activity_and_type_even_when_index_matches(self):
        _, mapping = self.run_mapping(flow())
        for updates, expected in (
            ({"class_uid": -1}, "UNKNOWN_CLASS"),
            ({"activity_id": -1}, "UNKNOWN_ACTIVITY"),
            ({"type_uid": 0}, "TYPE_UID_MISMATCH"),
        ):
            with self.subTest(updates=updates):
                prepared = self.prepared[0]
                config = prepared.config
                if "class_uid" in updates:
                    config.target.class_uid = updates["class_uid"]
                if "activity_id" in updates:
                    config.target.activity_id = updates["activity_id"]
                ref = prepared.reference.model_copy(update=updates)
                altered = replace(
                    prepared,
                    reference=ref,
                    _config_snapshot=config.model_dump_json(
                        by_alias=True, exclude_unset=True
                    ),
                )
                builder = EventBuilder(RuleIndex([altered]), self.preflight.registry)
                modified = replace(mapping, mapping_ref=ref)
                self.assert_rejected(builder.build(modified), expected, modified)

    def test_inconsistent_snapshot_and_unsupported_profile_are_rejected(self):
        _, mapping = self.run_mapping(flow())
        for change, expected in (
            ("version", "INVALID_PREPARED_MAPPING"),
            ("profile", "INVALID_PROFILE"),
        ):
            with self.subTest(change=change):
                prepared = self.prepared[0]
                config = prepared.config
                if change == "version":
                    config.identity.mapping_version = "9.0.0"
                else:
                    config.target.profiles = ["not-a-class-profile"]
                altered = replace(
                    prepared,
                    _config_snapshot=config.model_dump_json(
                        by_alias=True, exclude_unset=True
                    ),
                )
                builder = EventBuilder(RuleIndex([altered]), self.preflight.registry)
                self.assert_rejected(builder.build(mapping), expected, mapping)

    def test_rejects_inconsistent_category_metadata(self):
        builder, mapping = self.run_mapping(flow())
        actual = builder.registry.get_class_by_uid(mapping.mapping_ref.class_uid)
        actual["category_uid"] = -1
        with patch.object(builder.registry, "get_class_by_uid", return_value=actual):
            self.assert_rejected(
                builder.build(mapping), "INVALID_CATEGORY_UID", mapping
            )

    def test_wrong_result_type_returns_structured_failure(self):
        builder, _ = self.run_mapping(flow())
        result = builder.build({})
        self.assert_rejected(result, "INVALID_MAPPING_RESULT", None)
        self.assertEqual(result.mapping_issues, ())


class EventBuilderStructureTests(EventBuilderCase):
    def test_object_and_primitive_arrays_keep_owner_order_and_empty_values(self):
        config = draft()
        config["field_rules"] += [extensions(), labels()]
        prepared = self.prepare(config)
        payload = flow(
            extensions=[{"version": "2", "add_uid": True}, {"version": "1"}],
            extension_name="fixture",
            labels=["b", "", "a"],
        )
        builder, mapping = self.run_mapping(payload, prepared)
        event = self.assert_built(builder.build(mapping))
        self.assertEqual(
            event["metadata"]["extensions"],
            [
                {"version": "2", "name": "fixture", "uid": "fixture-source"},
                {"version": "1", "name": "fixture"},
            ],
        )
        self.assertEqual(event["metadata"]["labels"], ["b", "", "a"])
        self.assertTrue({"extensions", "labels", "version", "name"}.isdisjoint(event))
        builder, empty = self.run_mapping(flow(extensions=[], labels=[]), prepared)
        empty_event = self.assert_built(builder.build(empty))
        self.assertEqual(empty_event["metadata"]["extensions"], [])
        self.assertEqual(empty_event["metadata"]["labels"], [])

    def test_invalid_array_shape_and_item_paths_return_no_candidate(self):
        config = draft()
        config["field_rules"] += [extensions(), labels()]
        builder, mapping = self.run_mapping(
            flow(extensions=[], labels=[]), self.prepare(config)
        )
        for rule_id, value, expected, index in (
            ("labels", "not-a-list", "ARRAY_TYPE", None),
            ("labels", ["one", ["nested"]], "TARGET_TYPE", 1),
            ("extensions", ["not-an-object"], "OBJECT_TYPE", 0),
            ("extensions", [{"name": "missing-version"}], "REQUIRED_EVENT_FIELD", 0),
            (
                "extensions",
                [{"version": "1", "unexpected": "x"}],
                "UNKNOWN_TARGET_PATH",
                0,
            ),
        ):
            with self.subTest(rule=rule_id, expected=expected):
                staged = tuple(
                    replace(write, value=value) if write.rule_id == rule_id else write
                    for write in mapping.staged_writes
                )
                modified = replace(mapping, staged_writes=staged)
                rejected = builder.build(modified)
                self.assert_rejected(rejected, expected, modified)
                self.assertEqual(rejected.event_build_issues[0].item_index, index)

    def test_known_schema_item_field_without_prepared_writer_is_rejected(self):
        config = draft()
        array = extensions()
        array["fields"].pop()
        config["field_rules"].append(array)
        builder, mapping = self.run_mapping(flow(extensions=[]), self.prepare(config))
        staged = tuple(
            replace(write, value=[{"version": "1", "uid": "unplanned"}])
            if write.rule_id == "extensions"
            else write
            for write in mapping.staged_writes
        )
        modified = replace(mapping, staged_writes=staged)
        result = builder.build(modified)
        self.assert_rejected(result, "UNPLANNED_TARGET", modified)
        self.assertEqual(
            result.event_build_issues[0].target_path, "metadata.extensions.uid"
        )

    def test_preserves_nested_objects_inside_array_items(self):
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
                        "id": "device-type",
                        "inputs": ["item#/device/type"],
                        "to": "device.type_id",
                    },
                    {
                        "id": "device-name",
                        "inputs": ["item#/device/name"],
                        "to": "device.hostname",
                    },
                ],
            }
        )
        payload = ssh()
        payload["parsed_record"]["data"]["factors"] = [
            {"type": 0, "device": {"type": 0, "name": "fixture"}}
        ]
        builder, mapping = self.run_mapping(payload, self.prepare(config))
        event = self.assert_built(builder.build(mapping))
        self.assertEqual(
            event["auth_factors"],
            [{"factor_type_id": 0, "device": {"type_id": 0, "hostname": "fixture"}}],
        )
        self.assertNotIn("device", event)

    def test_null_false_and_zero_remain_distinct_in_ocsf_event(self):
        config = draft()
        config["target"]["profiles"] = ["security_control"]
        config["constants"] += [
            {"id": "policy-name", "to": "policy.name", "value": "Fixture policy"},
            {"id": "data-null", "to": "policy.data", "value": None},
            {"id": "not-truncated", "to": "metadata.is_truncated", "value": False},
        ]
        builder, mapping = self.run_mapping(flow(), self.prepare(config))
        event = self.assert_built(builder.build(mapping))
        self.assertIn("data", event["policy"])
        self.assertIsNone(event["policy"]["data"])
        self.assertIs(event["metadata"]["is_truncated"], False)
        self.assertIs(type(event["src_endpoint"]["port"]), int)
        self.assertEqual(event["src_endpoint"]["port"], 0)

    def test_unmapped_scalar_types_and_null_are_preserved(self):
        config = draft()
        fields = {
            "flag": False,
            "zero": 0,
            "ratio": 2.5,
            "empty": "",
            "explicit_null": None,
        }
        for key in fields:
            config["unmapped_policy"]["allow"].append(
                {"id": f"u-{key}", "from": f"record#/{key}", "key": key}
            )
        builder, mapping = self.run_mapping(flow(**fields), self.prepare(config))
        event = self.assert_built(builder.build(mapping))
        self.assertEqual(event["unmapped"], {"suricata_flow_id": "123456", **fields})
        for key, value in fields.items():
            self.assertIs(type(event["unmapped"][key]), type(value))
        self.assertNotIn("raw_extra", event["unmapped"])

    def test_omitted_optional_write_keeps_mapping_issues_outside_candidate(self):
        builder, mapping = self.run_mapping(flow(src_port="bad"))
        result = builder.build(mapping)
        event = self.assert_built(result)
        self.assertEqual(event["src_endpoint"], {"ip": "2001:db8::1"})
        self.assertEqual(result.mapping_issues, mapping.mapping_issues)
        self.assertEqual(result.mapping_issues[0].rule_id, "S6")
        self.assertNotIn("mapping_issues", event)

    def test_rejects_duplicate_unmapped_keys_unknown_entries_and_non_scalars(self):
        builder, mapping = self.run_mapping(flow())
        entry = mapping.unmapped_entries[0]
        cases = (
            ((entry, entry), "UNMAPPED_KEY_CONFLICT"),
            ((replace(entry, key="not-selected"),), "UNPLANNED_UNMAPPED_ENTRY"),
            (
                (replace(entry, source_ref="record#/raw_extra"),),
                "UNPLANNED_UNMAPPED_ENTRY",
            ),
            ((replace(entry, value={"raw": "unapproved"}),), "UNMAPPED_TYPE"),
            ((replace(entry, value=["raw"]),), "UNMAPPED_TYPE"),
            ((replace(entry, value=float("nan")),), "UNMAPPED_TYPE"),
        )
        for entries, expected in cases:
            with self.subTest(expected=expected):
                modified = replace(mapping, unmapped_entries=entries)
                rejected = builder.build(modified)
                self.assert_rejected(rejected, expected, modified)
                self.assertNotIn("unapproved", repr(rejected))

    def test_reserved_paths_block_even_when_the_parent_is_written(self):
        builder, mapping = self.run_mapping(flow())
        for path in (
            "class_uid",
            "category_uid",
            "activity_id",
            "type_uid",
            "metadata.version",
            "metadata.product",
            "metadata.product.vendor_name",
            "metadata.profiles",
            "metadata",
            "observables",
            "unmapped",
        ):
            with self.subTest(path=path):
                modified = replace(
                    mapping,
                    staged_writes=(
                        *mapping.staged_writes,
                        StagedWrite(path, 0, "injected"),
                    ),
                )
                self.assert_rejected(
                    builder.build(modified), "RESERVED_TARGET", modified
                )

    def test_rejects_duplicate_and_prefix_target_collisions_in_either_order(self):
        builder, mapping = self.run_mapping(flow())
        for path in ("src_endpoint.ip", "src_endpoint"):
            for first in (True, False):
                with self.subTest(path=path, first=first):
                    injected = StagedWrite(path, "not-a-value", "injected")
                    staged = (
                        (injected, *mapping.staged_writes)
                        if first
                        else (*mapping.staged_writes, injected)
                    )
                    modified = replace(mapping, staged_writes=staged)
                    self.assert_rejected(
                        builder.build(modified), "WRITER_CONFLICT", modified
                    )

    def test_rejects_unplanned_schema_fields_and_unsupported_path_syntax(self):
        builder, mapping = self.run_mapping(flow())
        for path, expected in (
            ("metadata.correlation_uid", "UNPLANNED_TARGET"),
            ("metadata.labels[0]", "INVALID_TARGET_PATH"),
            ("src_endpoint.*", "INVALID_TARGET_PATH"),
        ):
            with self.subTest(path=path):
                modified = replace(
                    mapping,
                    staged_writes=(
                        *mapping.staged_writes,
                        StagedWrite(path, "unplanned", "S4"),
                    ),
                )
                self.assert_rejected(builder.build(modified), expected, modified)

    def test_validates_required_paths_and_shape_before_exposing_candidate(self):
        builder, mapping = self.run_mapping(facts())
        for target, expected in (
            ("time", "time"),
            ("device.os.type_id", "device.os.type_id"),
        ):
            with self.subTest(target=target):
                modified = replace(
                    mapping,
                    staged_writes=tuple(
                        write
                        for write in mapping.staged_writes
                        if write.target_path != target
                    ),
                )
                rejected = builder.build(modified)
                self.assert_rejected(rejected, "REQUIRED_EVENT_FIELD", modified)
                self.assertEqual(rejected.event_build_issues[0].target_path, expected)

        modified = replace(
            mapping,
            staged_writes=tuple(
                replace(write, value=False)
                if write.target_path == "severity_id"
                else write
                for write in mapping.staged_writes
            ),
        )
        result = builder.build(modified)
        self.assert_rejected(result, "TARGET_TYPE", modified)
        self.assertEqual(result.event_build_issues[0].target_path, "severity_id")

    def test_build_does_not_reexecute_read_files_or_mutate_mapping(self):
        config = draft()
        config["field_rules"].append(extensions())
        prepared = self.prepare(config)
        snapshot = prepared.config.model_dump()
        builder, mapping = self.run_mapping(
            flow(extensions=[{"version": "1"}], extension_name="fixture"), prepared
        )
        original = deepcopy(mapping)
        with (
            patch.object(
                Path, "open", side_effect=AssertionError("Builder opened a file")
            ),
            patch.object(
                ClassificationEngine,
                "classify",
                side_effect=AssertionError("Builder classified again"),
            ),
            patch.object(
                MappingRuntime,
                "execute",
                side_effect=AssertionError("Builder ran mapping rules"),
            ),
        ):
            event = self.assert_built(builder.build(mapping))
        event["metadata"]["extensions"][0]["version"] = "changed"
        event["src_endpoint"]["port"] = -1
        self.assertEqual(mapping, original)
        self.assertEqual(prepared.config.model_dump(), snapshot)
