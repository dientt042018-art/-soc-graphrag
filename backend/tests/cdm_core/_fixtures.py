import json
from pathlib import Path

from soc_graphrag.cdm_core.resources import MAPPING_DIRECTORY as CONFIGS

DRAFTS = (
    CONFIGS / "suricata/flow.yaml",
    CONFIGS / "linux_auth/ssh_login_accepted.yaml",
    CONFIGS / "ansible/host_facts.yaml",
)


def draft(index=0):
    return json.loads(DRAFTS[index].read_text(encoding="utf-8"))


def write_config(directory, config, name="mapping.yaml"):
    path = Path(directory) / name
    path.write_text(
        json.dumps(config) if isinstance(config, dict) else config, encoding="utf-8"
    )
    return path


def envelope(producer="suricata", event_type="flow", data=None):
    return {
        "parsed_record": {
            "kind": "logical_event",
            "data": {"event_type": "flow"} if data is None else data,
        },
        "source_context": {
            "environment_id": "fixture-environment",
            "source_id": "fixture-source",
            "source_type": "fixture-stream",
            "producer_type": producer,
            "original_event_type": event_type,
        },
        "provenance": {
            "processing_run_id": "fixture-run",
            "processing_unit_id": "fixture-unit",
            "raw_refs": ["fixture:1", {"record": "fixture:2"}],
        },
    }
