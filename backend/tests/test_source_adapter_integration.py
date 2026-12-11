import hashlib
import runpy
from pathlib import Path

from soc_graphrag.modules.normalization.decoder.models import PayloadKind
from soc_graphrag.modules.normalization.source_adapter.registry import ProfileRegistry
from soc_graphrag.modules.source_registry.provisioning import load_config

ROOT = Path(__file__).resolve().parents[2]
VERIFIER = runpy.run_path(str(ROOT / "scripts/verify-source-adapter.py"))


def test_shipped_profiles_match_development_registry():
    profile_dir = ROOT / "resources/source_profiles"
    profiles = ProfileRegistry.from_directory(profile_dir)
    registry_config = load_config(ROOT / "resources/source_registry/development.json")
    metadata = {
        item.producer_hint: item.source_type_hint for item in registry_config.sources
    }
    assert len(profiles.profiles) == 3
    expected = {
        "suricata_eve.json": (
            "suricata.eve",
            "suricata",
            PayloadKind.JSON_OBJECT,
            "structured",
        ),
        "openssh_auth.json": ("openssh.auth", "openssh", PayloadKind.TEXT, "text"),
        "ansible_facts.json": (
            "ansible.facts",
            "ansible",
            PayloadKind.JSON_OBJECT,
            "structured",
        ),
    }
    for filename, (profile_id, producer, kind, family) in expected.items():
        entry = profiles.get(profile_id)
        assert entry is not None
        profile = entry.profile
        assert profile.schema_version == 1
        assert entry.reference.version == "1.1.0"
        assert (
            entry.reference.sha256
            == hashlib.sha256((profile_dir / filename).read_bytes()).hexdigest()
        )
        assert profile.selector.producer_hint == profile.producer_candidate == producer
        assert profile.selector.source_type_hint == metadata[producer]
        assert profile.selector.payload_kind is profile.adaptation.output_kind is kind
        assert profile.adaptation.payload_pointer == ""
        assert profile.parser.family == family

    suricata = profiles.get("suricata.eve").profile.detection
    assert suricata.required_paths == ("/flow",)
    assert suricata.equals == {"/event_type": "flow"}
    for profile_id in ("openssh.auth", "ansible.facts"):
        detection = profiles.get(profile_id).profile.detection
        assert detection.required_paths == ()
        assert detection.equals == {}


def test_russellmitchell_sample_archives_decodes_selects_and_adapts(
    tmp_path, russell_sample
):
    result = VERIFIER["verify_sample"](russell_sample, tmp_path)

    assert (
        result["sample_sha256"]
        == "8d8f4a6d22185f09a3ea24bd019bb99256707370eeb53278fb6f29c81c0c964a"
    )
    assert result["unchanged_pending"] == 135
    assert result["sources"] == {
        source: {
            "archived": count,
            "DECODED": count,
            "SELECTED": count,
            "ADAPTED": count,
            "decode_errors": {},
            "selection_errors": {},
            "adaptation_errors": {},
        }
        for source, count in {
            "suricata-01": 100,
            "linux-auth-01": 29,
            "ansible-01": 6,
        }.items()
    }


def test_extending_profile_by_configuration_and_provisioning(tmp_path):
    result = VERIFIER["verify_extensibility"](tmp_path)
    assert result == {
        "before_profile": "SELECTION/PROFILE_NOT_FOUND",
        "unexpected_source_hint": "SELECTION/PROFILE_NOT_FOUND",
        "wrong_payload_kind": "SELECTION/PAYLOAD_KIND_MISMATCH",
        "detection_mismatch": "SELECTION/STRUCTURE_MISMATCH",
        "profile_ambiguity": "SELECTION/PROFILE_AMBIGUOUS",
        "missing_payload_pointer": "ADAPTATION/PAYLOAD_PATH_NOT_FOUND",
        "new_profile": "ADAPTED",
        "wrapper_and_raw": "UNCHANGED",
        "processing": "5 PENDING unchanged",
    }
