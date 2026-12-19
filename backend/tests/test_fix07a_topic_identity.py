import socket
import struct
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.kafka import admin, topic_metadata
from soc_graphrag.infrastructure.kafka.errors import (
    BrokerUnavailable,
    KafkaTimeout,
    TopicUnavailable,
)

TOPIC = "soc.raw.logs.v1"
CLUSTER = "iUyD7dyN3UOAXB2QC3B_QA"
UUID_BYTES = bytes.fromhex("b886190d8e684fb1aefbdf023777c315")
CLI_ID = "uIYZDY5oT7Gu-98CN3fDFQ"
BAD_SDK_ID = "/////45oT7EAAAAAN3fDFQ"


def _compact(value):
    data = value.encode("utf-8")
    assert len(data) < 127
    return bytes([len(data) + 1]) + data


def _response(correlation=31, *, name=TOPIC, uuid=UUID_BYTES, cluster=CLUSTER,
              partitions=(0, 1, 2), error=0, partition_error=0, tags=b"\x00"):
    # Independent wire fixture: response header v1, MetadataResponse v12.
    result = struct.pack(">i", correlation) + b"\x00" + struct.pack(">i", 0)
    result += b"\x02" + struct.pack(">i", 1) + _compact("localhost") + struct.pack(">i", 9092) + b"\x00\x00"
    result += _compact(cluster) + struct.pack(">i", 1) + b"\x02"
    result += struct.pack(">h", error) + _compact(name) + uuid + b"\x00" + bytes([len(partitions) + 1])
    for index in partitions:
        result += struct.pack(">hiii", partition_error, index, 1, 0)
        result += b"\x02\x00\x00\x00\x01\x02\x00\x00\x00\x01\x01\x00"
    return result + struct.pack(">i", -2147483648) + b"\x00" + tags


def test_exact_reported_uuid_and_canonical_encoding():
    assert topic_metadata._decode(_response(), TOPIC, 31) == (CLUSTER, CLI_ID, frozenset({0, 1, 2}))
    assert CLI_ID != BAD_SDK_ID


@pytest.mark.parametrize("uuid,expected", [
    (bytes.fromhex("ffffffffffffffffffffffffffffffff"), "_____________________w"),
    (bytes.fromhex("00000000000000010000000000000002"), "AAAAAAAAAAEAAAAAAAAAAg"),
])
def test_uuid_high_bits_not_truncated(uuid, expected):
    assert topic_metadata._decode(_response(uuid=uuid), TOPIC, 31)[1] == expected


def test_request_is_v12_no_auto_creation():
    data = topic_metadata._request(TOPIC, 31)
    size, key, version, corr, length = struct.unpack(">ihhih", data[:14])
    assert (size, key, version, corr) == (len(data) - 4, 3, 12, 31)
    assert data[14:14 + length] == b"soc-topic-identity"
    assert data[14 + length:] == b"\x00\x02" + bytes(16) + _compact(TOPIC) + b"\x00\x00\x00\x00"


@pytest.mark.parametrize("kwargs", [
    {"uuid": bytes(16)}, {"name": "another"}, {"error": 3},
    {"partitions": (0, 0)}, {"partition_error": 5},
])
def test_rejects_unverified_topic(kwargs):
    with pytest.raises(TopicUnavailable):
        topic_metadata._decode(_response(**kwargs), TOPIC, 31)


def test_rejects_wrong_correlation_and_every_truncated_prefix():
    data = _response()
    with pytest.raises(ValueError):
        topic_metadata._decode(data, TOPIC, 32)
    for length in range(len(data)):
        with pytest.raises((ValueError, TopicUnavailable)):
            topic_metadata._decode(data[:length], TOPIC, 31)
    with pytest.raises(ValueError):
        topic_metadata._decode(data + b"\x00", TOPIC, 31)


def test_flexible_tags_skipped_but_invalid_tags_rejected():
    assert topic_metadata._decode(_response(tags=b"\x01\x07\x02\x12\x34"), TOPIC, 31)[1] == CLI_ID
    with pytest.raises(ValueError):
        topic_metadata._decode(_response(tags=b"\x02\x07\x00\x07\x00"), TOPIC, 31)


def _recv(sock, count):
    data = b""
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        assert chunk
        data += chunk
    return data


def _serve(listener, reply):
    with listener.accept()[0] as conn:
        conn.settimeout(2)
        size = struct.unpack(">i", _recv(conn, 4))[0]
        request = _recv(conn, size)
        assert struct.unpack(">hh", request[:4]) == (3, 12)
        correlation = struct.unpack(">i", request[4:8])[0]
        payload = reply(correlation)
        for start in range(0, len(payload), 7):
            conn.sendall(payload[start:start + 7])


def _frame(data):
    return struct.pack(">i", len(data)) + data


@pytest.mark.parametrize("mode", ["valid", "oversize", "wrong_correlation", "closed"])
def test_real_tcp_exchange_with_fragmented_frames(mode):
    def reply(correlation):
        if mode == "oversize":
            return struct.pack(">i", 8 * 1024 * 1024 + 1)
        if mode == "closed":
            return b""
        return _frame(_response(correlation + (1 if mode == "wrong_correlation" else 0)))

    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as executor:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(3)
        port = listener.getsockname()[1]
        future = executor.submit(_serve, listener, reply)
        if mode == "valid":
            assert topic_metadata.read_topic_metadata(f"127.0.0.1:{port}", TOPIC, 2) == (
                CLUSTER, CLI_ID, frozenset({0, 1, 2}),
            )
        else:
            with pytest.raises(BrokerUnavailable if mode == "closed" else TopicUnavailable):
                topic_metadata.read_topic_metadata(f"127.0.0.1:{port}", TOPIC, 2)
        future.result(timeout=3)


def test_timeout_no_sdk_fallback(monkeypatch):
    monkeypatch.setattr(topic_metadata.socket, "create_connection", Mock(side_effect=TimeoutError))
    with pytest.raises(KafkaTimeout):
        topic_metadata.read_topic_metadata("127.0.0.1:9092", TOPIC, 1)


@pytest.mark.parametrize("cluster,partitions", [
    (CLUSTER, frozenset({0, 1, 2})), ("wrong", frozenset({0, 1, 2})),
    (CLUSTER, frozenset({0})),
])
def test_admin_uses_raw_uuid_and_checks_sdk_cluster_and_partitions(monkeypatch, cluster, partitions):
    native = Mock()
    native.list_topics.return_value = SimpleNamespace(
        cluster_id=CLUSTER, brokers={1: object()},
        topics={TOPIC: SimpleNamespace(error=None, partitions={0: object(), 1: object(), 2: object()})},
    )
    native.describe_topics.return_value = {TOPIC: Mock(result=Mock(return_value=SimpleNamespace(topic_id=BAD_SDK_ID)))}
    monkeypatch.setattr(admin, "AdminClient", Mock(return_value=native))
    reader = Mock(return_value=(cluster, CLI_ID, partitions))
    monkeypatch.setattr(admin, "read_topic_metadata", reader)
    client = admin.KafkaAdmin(Settings(_env_file=None))
    if cluster == CLUSTER and partitions == frozenset({0, 1, 2}):
        assert client.topic_identity(TOPIC) == admin.TopicIdentity(CLUSTER, CLI_ID, partitions)
    else:
        with pytest.raises(TopicUnavailable):
            client.topic_identity(TOPIC)
    native.describe_topics.assert_not_called()
    reader.assert_called_once_with("127.0.0.1:9092", TOPIC, 3.0)


def test_admin_wire_error_not_downgraded_to_sdk(monkeypatch):
    native = Mock()
    native.list_topics.return_value = SimpleNamespace(cluster_id=CLUSTER, brokers={1: object()},
        topics={TOPIC: SimpleNamespace(error=None, partitions={0: object()})})
    monkeypatch.setattr(admin, "AdminClient", Mock(return_value=native))
    monkeypatch.setattr(admin, "read_topic_metadata", Mock(side_effect=TopicUnavailable("bad metadata")))
    with pytest.raises(TopicUnavailable):
        admin.KafkaAdmin(Settings(_env_file=None)).topic_identity(TOPIC)
    native.describe_topics.assert_not_called()
