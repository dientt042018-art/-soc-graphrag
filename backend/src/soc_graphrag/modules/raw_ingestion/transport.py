import base64
import hashlib
import json
from struct import pack

from soc_graphrag.infrastructure.kafka.consumer import KafkaRecord

from .models import KafkaHeaders


def record_fingerprint(record: KafkaRecord) -> str:
    """SHA-256 of tagged, length-framed transport evidence. Coordinates are indexed separately."""
    digest = hashlib.sha256(b"soc.raw.kafka.record.v1\0")

    def add(value: bytes | None) -> None:
        if value is None:
            digest.update(b"\0")
            return
        if not isinstance(value, bytes):
            raise TypeError("Kafka evidence must be bytes")
        digest.update(b"\1")
        digest.update(pack(">Q", len(value)))
        digest.update(value)

    add(record.key)
    add(record.value)
    if record.headers is None:
        digest.update(b"\0")
    else:
        if not isinstance(record.headers, tuple):
            raise TypeError("Kafka headers must be an ordered tuple")
        digest.update(b"\1")
        digest.update(pack(">Q", len(record.headers)))
        for header in record.headers:
            if not isinstance(header, tuple) or len(header) != 2 or not isinstance(header[0], str):
                raise TypeError("Kafka header must contain a text name and nullable bytes")
            name, value = header
            add(name.encode("utf-8"))
            add(value)
    return digest.hexdigest()


def encode_headers(headers: KafkaHeaders | None) -> str | None:
    if headers is None:
        return None
    return json.dumps(
        [(name, None if value is None else base64.b64encode(value).decode("ascii")) for name, value in headers],
        ensure_ascii=False, separators=(",", ":"),
    )


def decode_headers(encoded: str | None) -> KafkaHeaders | None:
    if encoded is None:
        return None
    return tuple(
        (name, None if value is None else base64.b64decode(value, validate=True)) for name, value in json.loads(encoded)
    )
