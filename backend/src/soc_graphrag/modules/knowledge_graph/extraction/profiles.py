"""Fixed OCSF-inspired CDM profiles with reviewed field paths and mapping references."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from ipaddress import ip_address
from string import hexdigits

from soc_graphrag.cdm_core.contracts import MappingReference
from soc_graphrag.cdm_core.resources import SCHEMA_VERSION

from ...normalization.source_adapter.json_pointer import PointerResult, resolve_pointer
from ..schema import EntityKind, ParticipantRole, entity_ref_id, observation_id
from .models import (
    DiagnosticCode,
    EntityCandidate,
    ExtractionDiagnostic,
    HintKind,
    IdentityHint,
    InventoryObservationData,
    ProfileReference,
    SourceDestinationAssignment,
)

_MISSING = PointerResult.MISSING
_TRANSPORTS = frozenset((6, 17, 132))
_ENDPOINT_ROLES = (
    ("/src_endpoint", ParticipantRole.SOURCE_ENDPOINT),
    ("/dst_endpoint", ParticipantRole.DESTINATION_ENDPOINT),
)
_INVENTORY_PATH = "/device"
_INVENTORY_KIND = "device_inventory"


@dataclass(frozen=True, slots=True)
class _ProfileData:
    candidates: tuple[EntityCandidate, ...]
    diagnostics: tuple[ExtractionDiagnostic, ...]
    observation: InventoryObservationData | None = None
    assignment: SourceDestinationAssignment | None = None


@dataclass(frozen=True, slots=True)
class ExtractionProfile:
    reference: ProfileReference
    class_uid: int
    activity_id: int
    compatible_mappings: tuple[tuple[str, str, str], ...]
    extract: Callable[[dict, str, str, datetime | None], _ProfileData]


def _text(value: object) -> str | None:
    if isinstance(value, str) and value and value == value.strip():
        return value
    return None


def _ip(value: object) -> str | None:
    if _text(value) is None or "%" in value:
        return None
    try:
        return ip_address(value).compressed
    except ValueError:
        return None


def _mac(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    octets = value.split(":")
    if len(octets) == 6 and all(
        len(octet) == 2 and all(char in hexdigits for char in octet) for octet in octets
    ):
        return value
    return None


def _port(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= 65535 else None


def _protocol(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= 255 else None


def _uint(value: object) -> int | None:
    return value if type(value) is int and 0 <= value < 2**63 else None


def _boolean(value: object) -> bool | None:
    return value if type(value) is bool else None


_SCOPE_CAPTIONS = {0: "Unknown", 1: "Internal", 2: "External", 99: "Other"}


def _scope_enum(value: object) -> int | None:
    return value if type(value) is int and value in _SCOPE_CAPTIONS else None


def _scope_hints(payload, path, diagnostics):
    enum_path = path + "/network_scope_id"
    caption_path = path + "/network_scope"
    enum = _field(payload, enum_path, _scope_enum, diagnostics)
    caption = _field(payload, caption_path, _text, diagnostics)
    if enum is not None:
        yield IdentityHint(HintKind.OCSF_NETWORK_SCOPE_ID, enum, enum_path)
    if caption is not None:
        if enum not in (None, 99) and caption != _SCOPE_CAPTIONS[enum]:
            diagnostics.append(
                ExtractionDiagnostic(DiagnosticCode.INVALID_FIELD, caption_path)
            )
        yield IdentityHint(HintKind.OCSF_NETWORK_SCOPE, caption, caption_path)


def _field[T](
    payload: dict,
    path: str,
    parse: Callable[[object], T | None],
    diagnostics: list[ExtractionDiagnostic],
    *,
    required: bool = False,
) -> T | None:
    raw = resolve_pointer(payload, path)
    if raw is _MISSING:
        if required:
            diagnostics.append(ExtractionDiagnostic(DiagnosticCode.MISSING_FIELD, path))
        return None
    value = parse(raw)
    if value is None:
        diagnostics.append(ExtractionDiagnostic(DiagnosticCode.INVALID_FIELD, path))
    return value


def _participant_exists(
    payload: dict,
    path: str,
    diagnostics: list[ExtractionDiagnostic],
) -> bool:
    value = resolve_pointer(payload, path)
    if isinstance(value, dict):
        return True
    code = (
        DiagnosticCode.MISSING_PARTICIPANT
        if value is _MISSING
        else DiagnosticCode.INVALID_PARTICIPANT
    )
    diagnostics.append(ExtractionDiagnostic(code, path))
    return False


_OBSERVED_HINTS = (
    (HintKind.UID, _text),
    (HintKind.HOSTNAME, _text),
    (HintKind.IP, _ip),
    (HintKind.MAC, _mac),
    (HintKind.DOMAIN, _text),
    (HintKind.INTERFACE_UID, _text),
)
_PROTOCOL_PATH = "/connection_info/protocol_num"
_ASSIGNMENT_PATH = "/is_src_dst_assignment_known"


def _network_activity(
    payload: dict, environment_id: str, record_id: str, _observed_at: datetime | None
) -> _ProfileData:
    diagnostics: list[ExtractionDiagnostic] = []
    candidates = []
    protocol = _field(payload, _PROTOCOL_PATH, _protocol, diagnostics, required=True)
    assignment = _field(payload, _ASSIGNMENT_PATH, _boolean, diagnostics)
    for path, role in _ENDPOINT_ROLES:
        if not _participant_exists(payload, path, diagnostics):
            continue
        ip = _field(payload, path + "/ip", _ip, diagnostics, required=True)
        port = _field(
            payload,
            path + "/port",
            _port,
            diagnostics,
            required=protocol in _TRANSPORTS,
        )
        if ip is None:
            continue
        is_endpoint = port is not None and protocol in _TRANSPORTS
        hints = [IdentityHint(HintKind.IP, ip, path + "/ip", is_endpoint)]
        if port is not None:
            hints.append(IdentityHint(HintKind.PORT, port, path + "/port", is_endpoint))
        if protocol is not None:
            hints.append(
                IdentityHint(
                    HintKind.PROTOCOL_NUM, protocol, _PROTOCOL_PATH, is_endpoint
                )
            )
        for kind, parse in _OBSERVED_HINTS:
            if kind is HintKind.IP:
                continue
            field_path = f"{path}/{kind}"
            value = _field(payload, field_path, parse, diagnostics)
            if value is not None:
                hints.append(IdentityHint(kind, value, field_path))
        hints.extend(_scope_hints(payload, path, diagnostics))
        candidates.append(
            EntityCandidate(
                entity_ref_id(environment_id, record_id, path, 0),
                EntityKind.ENDPOINT if is_endpoint else EntityKind.IP_ADDRESS,
                role,
                path,
                0,
                tuple(hints),
            )
        )
    return _ProfileData(
        tuple(candidates),
        tuple(diagnostics),
        assignment=SourceDestinationAssignment(assignment)
        if assignment is not None
        else None,
    )


def _inventory(
    payload: dict, environment_id: str, record_id: str, observed_at: datetime | None
) -> _ProfileData:
    if observed_at is None:
        raise ValueError("Inventory requires an observation time")
    diagnostics: list[ExtractionDiagnostic] = []
    path = _INVENTORY_PATH
    if not _participant_exists(payload, path, diagnostics):
        return _ProfileData((), tuple(diagnostics))

    hints = []
    for kind, parse in _OBSERVED_HINTS:
        field_path = f"{path}/{kind}"
        value = _field(payload, field_path, parse, diagnostics)
        if value is not None:
            hints.append(IdentityHint(kind, value, field_path))
    if not hints:
        diagnostics.append(ExtractionDiagnostic(DiagnosticCode.NO_IDENTITY_HINTS, path))
        return _ProfileData((), tuple(diagnostics))

    subject = EntityCandidate(
        entity_ref_id(environment_id, record_id, path, 0),
        EntityKind.DEVICE,
        ParticipantRole.INVENTORY_SUBJECT,
        path,
        0,
        tuple(hints),
    )
    candidates = [subject]
    values = {}
    locators = []
    for hint in hints:
        if hint.kind in (HintKind.HOSTNAME, HintKind.IP, HintKind.MAC):
            values[f"observed_{hint.kind}"] = hint.value
            locators.append(hint.path)
        if hint.kind is HintKind.IP:
            candidates.append(
                EntityCandidate(
                    entity_ref_id(environment_id, record_id, hint.path, 0),
                    EntityKind.IP_ADDRESS,
                    ParticipantRole.INVENTORY_ADDRESS,
                    hint.path,
                    0,
                    (hint,),
                )
            )
    os_path = path + "/os"
    os_object = resolve_pointer(payload, os_path)
    if isinstance(os_object, dict):
        for name, parse in (("name", _text), ("version", _text), ("type_id", _uint)):
            field_path = f"{os_path}/{name}"
            value = _field(payload, field_path, parse, diagnostics)
            if value is not None:
                values[f"os_{name}"] = value
                locators.append(field_path)
    elif os_object is not _MISSING:
        diagnostics.append(ExtractionDiagnostic(DiagnosticCode.INVALID_FIELD, os_path))
    if not values:
        diagnostics.append(
            ExtractionDiagnostic(DiagnosticCode.NO_OBSERVATION_DATA, path)
        )
        return _ProfileData(tuple(candidates), tuple(diagnostics))
    observation = InventoryObservationData(
        observation_id(environment_id, record_id, _INVENTORY_KIND, path, 0),
        subject.ref_id,
        path,
        0,
        observed_at,
        tuple(locators),
        **values,
    )
    return _ProfileData(tuple(candidates), tuple(diagnostics), observation=observation)


def _authentication(
    payload: dict, environment_id: str, record_id: str, _observed_at: datetime | None
) -> _ProfileData:
    diagnostics: list[ExtractionDiagnostic] = []
    candidates = []
    # A name is an occurrence, not proof of a globally unique account.
    for path, role, kind, field, hint_kind, parse in (
        ("/user", ParticipantRole.AUTHENTICATED_USER, EntityKind.ACCOUNT,
         "/name", HintKind.USERNAME, _text),
        ("/src_endpoint", ParticipantRole.SOURCE_ENDPOINT, EntityKind.IP_ADDRESS,
         "/ip", HintKind.IP, _ip),
    ):
        if not _participant_exists(payload, path, diagnostics):
            continue
        value = _field(payload, path + field, parse, diagnostics, required=True)
        if value is not None:
            candidates.append(EntityCandidate(
                entity_ref_id(environment_id, record_id, path, 0),
                kind, role, path, 0, (IdentityHint(hint_kind, value, path + field),),
            ))
    return _ProfileData(tuple(candidates), tuple(diagnostics))


# Each reviewed mapping is pinned in both Git checkout line-ending forms.
_PROFILES = (
    ExtractionProfile(
        ProfileReference("ocsf.network_activity.traffic", "1.1.0"),
        4001,
        6,
        (
            (
                "suricata.flow",
                "0.2.0",
                "302ccf1bcb6234d5ed05a8ae22aebdacccbdd5188d6e8a3dfa3ba08c53a773c7",
            ),
            (
                "suricata.flow",
                "0.2.0",
                "01b7f62b641f7680595d13c212b1df5030fbe91611b4b7f64e1c33fd6428ce51",
            ),
        ),
        _network_activity,
    ),
    ExtractionProfile(
        ProfileReference("ocsf.device_inventory.collect", "1.1.0"),
        5001,
        2,
        (
            (
                "ansible.host_facts",
                "0.1.0",
                "c91a5d5a91555746e3edfed1cfa28457c3dbd97d42392fbf0db0a2143d014a4a",
            ),
            (
                "ansible.host_facts",
                "0.1.0",
                "c690efcb4a978afec9a41c71f5fea7f7ff425c00c8384c9ff84880afa18dfedd",
            ),
            (
                "ansible.host_facts",
                "0.1.1",
                "97e8e0da11f698fc7e4d143f40e68a17160b41b955c4a8e00f5dd53c0f39d193",
            ),
            (
                "ansible.host_facts",
                "0.1.1",
                "1ac10b1a65f61837a8009a19db7de5b6e37b7cb14e3174764ef1bcfc37618f57",
            ),
        ),
        _inventory,
    ),
    ExtractionProfile(
        ProfileReference("ocsf.authentication.logon", "1.1.0"),
        3002,
        1,
        (
            (
                "linux_auth.ssh_login_accepted",
                "0.1.3",
                "665c38b790317d0a35dab9df69f0d4e2c20d2729f6b6d1177ec31b62aff70780",
            ),
            (
                "linux_auth.ssh_login_accepted",
                "0.1.3",
                "4d762b437651f1f359967d189c8d661d36da791d541cfc7b639d7ba8b2cdcb8f",
            ),
            ("linux_auth.ssh_login_accepted", "0.1.2", "0d91cd0af49d570156a726f9f00f134b1b1d864a9ac5a85240ea0195ea49bc81"),
            ("linux_auth.ssh_login_accepted", "0.1.2", "d7974208052ef2334350cd90a9578fd7a7df73eeb9c75a661cc2ef4e7fc4907f"),
            ("linux_auth.ssh_login_accepted", "0.1.1", "0405f018f95be35f8cff17d3e668a8eef98ea3797746eddd9350192faaf04d96"),
            ("linux_auth.ssh_login_accepted", "0.1.1", "cf09e02756bfbf1a52ca69769a8f2f24660f2b67bbf7a01b2d83e7f0801e70f4"),
        ),
        _authentication,
    ),
)


def profile_references() -> tuple[ProfileReference, ...]:
    return tuple(profile.reference for profile in _PROFILES)


def select_profile(
    schema_version: str, ref: MappingReference
) -> ExtractionProfile | None:
    if schema_version != SCHEMA_VERSION:
        return None
    target = (ref.class_uid, ref.activity_id)
    identity = (ref.mapping_id, ref.mapping_version, ref.config_sha256)
    return next(
        (
            profile
            for profile in _PROFILES
            if target == (profile.class_uid, profile.activity_id)
            and identity in profile.compatible_mappings
        ),
        None,
    )
