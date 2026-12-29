"""Short-lived local Workspace grants for explicitly opened archive evidence."""
import hashlib
import hmac
import json
import secrets
from dataclasses import asdict
from time import time

from soc_graphrag.modules.auth.models import current
from soc_graphrag.modules.graphrag.graph_retrieval.evidence import GetEvent
from soc_graphrag.modules.graphrag.graph_retrieval.inspector import EvidenceInspector

from .graph_retrieval import Authority, Retrieval

_KEY = secrets.token_bytes(32)


def _session_binding():
    principal = current()
    return hmac.new(_KEY, f"archive:{principal.user_id}:{principal.session_id}".encode(), hashlib.sha256).hexdigest()


def grant(authority, event):
    payload = json.dumps({"session_binding": _session_binding(),
                          "authority": authority, "event": {
        key: event[key] for key in ("record_id", "source_id", "payload_sha256", "projection_fingerprint")
    }, "expires": int(time()) + 900}, separators=(",", ":"))
    encoded = payload.encode().hex()
    return encoded + "." + hmac.new(_KEY, encoded.encode(), hashlib.sha256).hexdigest()


class ArchiveReader(Retrieval):
    def event(self, record_id):
        result = super().event(record_id)
        if result is None:
            return None
        props = result["event"]["props"]
        if any(props.get(key) != value for key, value in self.pin.items()):
            return None
        return result


def inspect(runtime, token, record_id, operation, ordinal):
    encoded, _, signature = token.partition(".")
    expected = hmac.new(_KEY, encoded.encode(), hashlib.sha256).hexdigest()
    if not signature.isascii() or not hmac.compare_digest(expected, signature):
        raise PermissionError("ARCHIVE_GRANT_INVALID")
    claim = json.loads(bytes.fromhex(encoded))
    if (claim["expires"] < time() or claim["event"]["record_id"] != record_id
            or not hmac.compare_digest(claim.get("session_binding", ""), _session_binding())):
        raise PermissionError("ARCHIVE_GRANT_INVALID")
    raw = claim["authority"]
    authority = Authority(**{**raw, "sources": tuple(raw["sources"]), "scopes": tuple(raw["scopes"])})
    if authority.target != str(runtime.catalog.target_id):
        raise PermissionError("ARCHIVE_GRANT_INVALID")
    environment = next((env for env in runtime.catalog.environments if str(env.id) == authority.environment), None)
    sources = {str(source.id): source for source in environment.sources} if environment else {}
    pinned_source = sources.get(claim["event"]["source_id"])
    if not pinned_source or not set(authority.scopes).intersection(pinned_source.scopes):
        raise PermissionError("ARCHIVE_GRANT_INVALID")
    reader = ArchiveReader(runtime.sync, authority)
    reader.pin = claim["event"]
    service = EvidenceInspector(reader)
    bundle = service.retrieve(GetEvent(record_id)) if operation == "GetEvent" else service.inspect(
        record_id, raw_ordinal=ordinal
    )
    if bundle.status != "FOUND":
        raise PermissionError("ARCHIVE_UNAVAILABLE")
    document = asdict(bundle)
    events = document["data"]["events"]
    document["data"]["events"] = reader._publish(events)
    for field in ("entities", "relationships", "observations", "correlations"):
        document["data"][field] = []
    return document
