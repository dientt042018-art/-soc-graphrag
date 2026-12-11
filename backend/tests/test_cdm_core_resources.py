import os
import subprocess
import sys
from hashlib import sha256

import pytest

from soc_graphrag.cdm_core import schema_snapshot
from soc_graphrag.cdm_core.resources import SCHEMA_PATH, SCHEMA_SHA256
from soc_graphrag.cdm_core.schema_registry import SchemaRegistry


def test_standard_import_and_schema_load_from_other_working_directory(tmp_path):
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env.pop("SOC_CDM5_ROOT", None)
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            "from soc_graphrag.cdm_core.schema_snapshot import load_schema; "
            "from soc_graphrag.cdm_core.schema_registry import SchemaRegistry; "
            "from soc_graphrag.modules.normalization.mapping_input import MappingInputBuilder; "
            "assert type(load_schema().registry) is SchemaRegistry; MappingInputBuilder(); assert not {'mapping_engine','schema_registry'}.intersection(__import__('sys').modules)",
        ],
        cwd=tmp_path,
        env=env,
        check=True,
        timeout=15,
    )


def test_runtime_uses_one_internal_contract_identity():
    from soc_graphrag.cdm_core import contracts
    from soc_graphrag.cdm_core.mapping_engine.evidence_quality import SourceEvidence
    from soc_graphrag.cdm_core.mapping_engine.models import (
        MappingInput,
        MappingReference,
    )

    assert contracts.SchemaRegistry is SchemaRegistry
    assert contracts.SourceEvidence is SourceEvidence
    assert contracts.MappingInput is MappingInput
    assert contracts.MappingReference is MappingReference
    assert MappingInput.__module__.startswith("soc_graphrag.cdm_core.")


def test_schema_snapshot_checks_version_digest_and_paths():
    snapshot = schema_snapshot.load_schema()
    registry = snapshot.registry
    assert snapshot.version == "1.7.0"
    assert snapshot.compile_version == 1
    assert snapshot.sha256 == sha256(snapshot.path.read_bytes()).hexdigest()
    assert snapshot.path == SCHEMA_PATH
    assert snapshot.sha256 == SCHEMA_SHA256

    targets = (
        (4001, 6, "src_endpoint.ip", "network_endpoint"),
        (3002, 1, "user.name", "user"),
        (5001, 2, "device.os.name", "os"),
    )
    for uid, activity, leaf, object_name in targets:
        assert registry.get_class_by_uid(uid)["uid"] == uid
        assert str(activity) in registry.get_enum(uid, "activity_id")
        assert str(uid * 100 + activity) in registry.get_enum(uid, "type_uid")
        assert registry.resolve_path(uid, leaf)["path"] == leaf
        assert registry.get_object(object_name)["attributes"]
    assert "200" in registry.get_enum(5001, "device.os.type_id")


@pytest.mark.parametrize(
    "raw", [None, b"{}", b'{"version":"1.6.0","compile_version":1}']
)
def test_bad_schema_resource_fails_before_runtime_use(tmp_path, monkeypatch, raw):
    path = tmp_path / SCHEMA_PATH.name
    if raw is not None:
        path.write_bytes(raw)
        if b"version" in raw:
            monkeypatch.setattr(
                schema_snapshot, "SCHEMA_SHA256", sha256(raw).hexdigest()
            )

    expected = "Unexpected SHA-256" if raw == b"{}" else "Unable to load"
    with pytest.raises(schema_snapshot.SchemaResourceError, match=expected):
        schema_snapshot.load_schema(path)
