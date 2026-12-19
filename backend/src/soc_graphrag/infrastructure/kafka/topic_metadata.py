"""Read one topic UUID directly from Kafka Metadata v12 (PLAINTEXT).

The Windows confluent-kafka UUID conversion can lose the high 32 bits of
both 64-bit halves. Never derive an incarnation from those accessors.
This is deliberately not a producer/consumer or a general Kafka client.
"""

import base64
import secrets
import socket
import struct
from time import monotonic

from .errors import BrokerUnavailable, KafkaTimeout, TopicUnavailable

_MAX_FRAME = 8 * 1024 * 1024
_MAX_ITEMS = 100_000


class _InvalidMetadata(ValueError):
    pass


def _varint(value: int) -> bytes:
    out = bytearray()
    while value >= 128:
        out.append((value & 127) | 128)
        value >>= 7
    out.append(value)
    return bytes(out)


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def take(self, size: int) -> bytes:
        if size < 0 or self.pos + size > len(self.data):
            raise _InvalidMetadata("Truncated metadata response")
        start = self.pos
        self.pos += size
        return self.data[start:self.pos]

    def int16(self) -> int:
        return struct.unpack(">h", self.take(2))[0]

    def int32(self) -> int:
        return struct.unpack(">i", self.take(4))[0]

    def varint(self) -> int:
        value = 0
        for shift in range(0, 35, 7):
            byte = self.take(1)[0]
            if shift == 28 and byte > 15:
                raise _InvalidMetadata("Invalid unsigned varint")
            value |= (byte & 127) << shift
            if not byte & 128:
                return value
        raise _InvalidMetadata("Invalid unsigned varint")

    def count(self) -> int:
        count = self.varint() - 1
        if not 0 <= count <= _MAX_ITEMS:
            raise _InvalidMetadata("Invalid compact array length")
        return count

    def string(self, *, nullable: bool = False) -> str | None:
        size = self.varint() - 1
        if nullable and size == -1:
            return None
        return self.take(size).decode("utf-8")

    def boolean(self) -> bool:
        value = self.take(1)[0]
        if value not in (0, 1):
            raise _InvalidMetadata("Invalid boolean")
        return bool(value)

    def tags(self) -> None:
        count = self.varint()
        if count > _MAX_ITEMS:
            raise _InvalidMetadata("Too many tagged fields")
        last = -1
        for _ in range(count):
            tag = self.varint()
            if tag <= last:
                raise _InvalidMetadata("Invalid tagged field order")
            last = tag
            self.take(self.varint())


def _request(topic: str, correlation: int) -> bytes:
    name = topic.encode("utf-8")
    if not name or len(name) > 249:
        raise TopicUnavailable("Invalid Kafka topic name length")
    # Flexible request header v2: key/version/correlation, nullable STRING
    # client ID, tagged fields. One topic by name, zero UUID, no auto-create.
    client_id = b"soc-topic-identity"
    header = struct.pack(">hhih", 3, 12, correlation, len(client_id)) + client_id + b"\x00"
    body = b"\x02" + bytes(16) + _varint(len(name) + 1) + name + b"\x00\x00\x00\x00"
    return struct.pack(">i", len(header) + len(body)) + header + body


def _decode(data: bytes, topic: str, correlation: int) -> tuple[str, str, frozenset[int]]:
    reader = _Reader(data)
    if reader.int32() != correlation:
        raise _InvalidMetadata("Wrong metadata correlation ID")
    reader.tags()  # response header v1
    reader.int32()  # throttle time
    brokers = set()
    for _ in range(reader.count()):
        node = reader.int32()
        host = reader.string()
        port = reader.int32()
        reader.string(nullable=True)  # rack
        reader.tags()
        if node < 0 or node in brokers or not host or not 1 <= port <= 65535:
            raise _InvalidMetadata("Invalid broker metadata")
        brokers.add(node)
    cluster_id = reader.string(nullable=True)
    reader.int32()  # controller
    if not cluster_id or not brokers or reader.count() != 1:
        raise _InvalidMetadata("Expected one topic and verified cluster")
    error = reader.int16()
    name = reader.string(nullable=True)
    topic_id = reader.take(16)
    internal = reader.boolean()
    if error or name != topic or topic_id == bytes(16) or internal:
        raise TopicUnavailable(f"Broker did not verify topic {topic!r} (metadata error {error})")
    partitions = set()
    for _ in range(reader.count()):
        partition_error = reader.int16()
        partition = reader.int32()
        leader = reader.int32()
        reader.int32()  # leader epoch
        for _ in range(3):  # replicas, ISR, offline replicas
            reader.take(4 * reader.count())
        reader.tags()
        if partition_error or partition < 0 or partition in partitions or leader not in brokers:
            raise TopicUnavailable("Broker did not verify topic partition metadata")
        partitions.add(partition)
    reader.int32()  # topic authorized operations
    reader.tags()  # topic tags
    reader.tags()  # response tags
    if not partitions or reader.pos != len(data):
        raise _InvalidMetadata("Empty partition set or unexpected trailing metadata")
    # Kafka's canonical unpadded base64url spelling, identical to Kafka CLI.
    return cluster_id, base64.urlsafe_b64encode(topic_id).decode("ascii").rstrip("="), frozenset(partitions)


def _address(endpoint: str) -> tuple[str, int]:
    # Existing Settings use a PLAINTEXT bootstrap list host:port.
    host, separator, port = endpoint.strip().rpartition(":")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    elif ":" in host:
        raise ValueError("IPv6 bootstrap addresses require brackets")
    if not separator or not host or any(c.isspace() for c in host) or "/" in host:
        raise ValueError("Expected PLAINTEXT bootstrap host:port")
    number = int(port)
    if not 1 <= number <= 65535:
        raise ValueError("Invalid bootstrap port")
    return host, number


def _remaining(deadline: float) -> float:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError("Kafka metadata deadline elapsed")
    return remaining


def _receive(sock: socket.socket, count: int, deadline: float) -> bytes:
    data = bytearray()
    while len(data) < count:
        sock.settimeout(_remaining(deadline))
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise OSError("Kafka closed metadata connection")
        data.extend(chunk)
    return bytes(data)


def read_topic_metadata(bootstrap: str, topic: str, timeout: float) -> tuple[str, str, frozenset[int]]:
    """Read a fresh broker response; never fall back to truncated SDK UUIDs."""
    try:
        endpoints = [_address(entry) for entry in bootstrap.split(",")]
    except ValueError as exc:
        raise BrokerUnavailable("Invalid PLAINTEXT Kafka bootstrap address") from exc
    deadline = monotonic() + timeout
    correlation = secrets.randbelow(2**31)
    request = _request(topic, correlation)
    last: OSError | None = None
    for address in endpoints:
        try:
            with socket.create_connection(address, timeout=_remaining(deadline)) as sock:
                sock.settimeout(_remaining(deadline))
                sock.sendall(request)
                size = struct.unpack(">i", _receive(sock, 4, deadline))[0]
                if not 0 < size <= _MAX_FRAME:
                    raise _InvalidMetadata("Invalid metadata frame size")
                return _decode(_receive(sock, size, deadline), topic, correlation)
        except ValueError as exc:
            raise TopicUnavailable("Invalid Kafka Metadata v12 identity response") from exc
        except OSError as exc:
            last = exc
    if isinstance(last, TimeoutError) or monotonic() >= deadline:
        raise KafkaTimeout("Kafka topic identity deadline elapsed") from last
    raise BrokerUnavailable("Kafka topic identity transport unavailable") from last
