# FIX.07A — Kafka Topic Identity Compatibility

## Status

Implementation and local tests PASS; real Kafka on Windows NOT_RUN. KG.INT.01D remains BLOCKED until the read-only live gate below passes. Source baseline: `soc_graphrag(3).rar` (original `infrastructure/kafka/admin.py` SHA-256 `ab987706d2644aaf1233a445d12b651e5f72056eb3bfc70ded6c9e41565265a3`); subsequent KG.INT.01B–D did not replace this module. The D report shows no raw records/receipts, no committed offsets, no normalized events or graph data. Do not apply this change as an automatic identity migration to a nonempty archive.

## Diagnosis and decision

D observed `confluent-kafka 2.16.2` / `librdkafka 2.16.0` on Windows returning `ffffffff8e684fb1000000003777c315`, whereas Kafka CLI returned `b886190d8e684fb1aefbdf023777c315`. Both high 32-bit words were lost and the remaining words appear sign-extended. This is consistent with a native integer-width conversion problem; the exact upstream C line and a fixed SDK release were not independently established. Changing Base64 alphabets cannot reconstruct missing bits. Do not guess or patch the UUID, weaken the stream guard, or set an ID from a fixture. No dependency upgrade/downgrade, private C ABI, Docker subprocess inside worker, additional service or persistent data structure.

Replace only the identity extraction path in `KafkaAdmin.topic_identity()`. The new private helper `topic_metadata.py` issues a read-only Kafka Metadata v12 request (API key 3, flexible request header 2, response header 1) for the requested name with auto topic creation disabled. It obtains cluster, exact 16-byte UUID and partitions from the same response; output is canonical unpadded Base64URL, matching Kafka CLI. The existing SDK `list_topics` metadata remains an independent check of cluster and partition set; mismatch fails closed. Producer/Consumer, raw receipt coordinate contract, group, topic, offset, identity recheck frequency, worker, SQLite, Neo4j, KG and all dependency manifests stay unchanged. This does not fix the third-party `description.topic_id` accessor itself. `KafkaAdmin` no longer uses that accessor on any platform. The canonical string may differ from historical standard Base64 text even when bytes match; historical nonempty archives require an explicit compatibility review and are NOT silently rewritten. The current verified empty archive permits first-start bootstrap with the corrected canonical value after live comparison.

Protocol reference (official Apache Kafka message schemas):
- https://raw.githubusercontent.com/apache/kafka/4.1.0/clients/src/main/resources/common/message/MetadataRequest.json
- https://raw.githubusercontent.com/apache/kafka/trunk/clients/src/main/resources/common/message/MetadataResponse.json
- https://kafka.apache.org/protocol.html

The helper is limited to the current PLAINTEXT environment and brokers supporting Metadata v12, not a general Kafka client. It has no TLS/SASL, version negotiation or automatic fallback to a different UUID source. Host:port bootstrap entries (including bracketed IPv6) are tried in configured order on transport failure; protocol errors/mismatch fail closed. Frame length (8 MiB), array/tag count, response correlation, UTF-8, topic name, UUID nonzero, broker IDs, partition IDs/leaders, errors, trailing bytes and tagged fields are checked. Separate existing SDK and wire stages each use `kafka_metadata_timeout_s`; wire send/receive use a shared deadline. OS DNS lookup/multi-address connect can extend the connection deadline for hostname configurations; the verified target uses literal loopback IPv4. This change has not been benchmarked under Research-scale traffic. Retain existing exclusive topic/cluster ownership assumptions; do not alter the topic during ingestion.

## Files

- Replace `backend/src/soc_graphrag/infrastructure/kafka/admin.py` (from current archive).
- Add `backend/src/soc_graphrag/infrastructure/kafka/topic_metadata.py`.
- Add `backend/tests/test_fix07a_topic_identity.py`.
- Add this document.

## Local verification

Python 3.13.5; 20/20 FIX.07A tests PASS. Tests include the exact failing UUID, full-width boundary patterns, independent binary response fixtures, no-auto-create request, invalid response (zero UUID, wrong name/correlation, partition errors/duplicates, all truncated prefixes, trailing bytes, invalid tags), real fragmented TCP frames against a local scripted socket peer, timeout and SDK/response consistency. The peer is not a real Kafka broker. Combined A–F, B/C/D, R.3 and FIX.07A: 305 PASS (real DS.02 archive optional test enabled); `test_raw_consumer.py`: 22 PASS in a separate run. Import-only Confluent/Neo4j shims outside the deliverable were used because their native drivers are absent here. No real Kafka, Windows wheel, Docker, full regression or Ruff run. Do not claim live compatibility from these tests.

## Live acceptance: stop before replay if any check fails

1. Extract complete files into `D:\soc-graphrag`. Stop all Python Gateway/worker processes if running; keep existing Docker. Do not overwrite any other sources or change requirements. Run 20 new tests, existing `test_kafka.py` and `test_raw_consumer.py`, focused prior 285 tests (actual DS.02 enabled) and Ruff/git diff check. Full regression compare D's exact prior 122 failures/errors (1571 PASS before this change; expected +20 new PASS, 61 FAIL, 61 ERROR, 13 SKIP, 803 subtests unchanged). Record actual results. No forced PASS or change of old baseline tests.
2. Verify SQLite and Neo4j still match D preflight; no raw receipts, normalized records or jobs. Verify Kafka topic/group remain empty, no offsets reset. With existing `compose.yaml` and actual settings, run the following PowerShell 5.1 block. `broker` calls the same `KafkaAdmin.topic_identity()` used by Raw Consumer. Compare exact canonical identity to independent broker CLI, not SDK-versus-SDK. Do not run the original D `send` on failure.

```powershell
cd D:\soc-graphrag
$py = 'backend\.venv\Scripts\python.exe'
docker compose ps
$desc = docker compose exec -T kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server kafka:29092 --describe --topic soc.raw.logs.v1
if ($LASTEXITCODE -ne 0) { throw 'Kafka CLI failed' }
$desc
$ids = [regex]::Matches(($desc -join "`n"), 'TopicId:\s*([A-Za-z0-9_-]{22})(?:\s|$)')
if ($ids.Count -ne 1) { throw 'Expected one Kafka CLI TopicId' }
$cliId = $ids[0].Groups[1].Value
$raw = & $py scripts/verify-kg-runtime.py broker
if ($LASTEXITCODE -ne 0) { throw 'Runtime broker verification failed' }
$broker = ($raw -join "`n") | ConvertFrom-Json
$broker | ConvertTo-Json -Depth 8
if ($broker.topic -cne 'soc.raw.logs.v1' -or $broker.topic_incarnation -cne $cliId) { throw 'Topic identity mismatch' }
if ($broker.cluster_id -cne 'iUyD7dyN3UOAXB2QC3B_QA') { throw 'Cluster differs from preflight' }
$parts = @($broker.partitions.PSObject.Properties)
if ($parts.Count -ne 3 -or (Compare-Object @('0','1','2') @($parts.Name))) { throw 'Unexpected partition set' }
foreach ($part in $parts) {
    if ($part.Value.low -ne 0 -or $part.Value.high -ne 0 -or $null -ne $part.Value.committed) { throw 'Partition not at original empty preflight state' }
}
Write-Host "PASS Kafka CLI and runtime full 128-bit identity: $cliId"
& $py scripts/audit-kg-integration.py --database neo4j
if ($LASTEXITCODE -ne 0) { throw 'SQLite/Neo4j inventory failed' }
```

Expected only if topic unchanged: `uIYZDY5oT7Gu-98CN3fDFQ`. The runtime code contains no hardcoded ID; the above comparison uses live CLI result, not the expected historical value. If the broker's actual topic identity changed since D's recorded preflight, stop and reconcile before bootstrap, even if both current paths agree. Repeat the comparison in a fresh Python process. If the fixed path fails, collect actual error/traceback; do not bypass or substitute the old SDK ID. A successful wire read plus exact CLI equality is the required live gate. No SDK accessor equality required (it can still be defective).

3. Return `docs/fix07a_kafka_topic_identity_compatibility_report.md` and `docs/fix07a_kafka_topic_identity_compatibility_verification.json`: exact code hashes, live CLI and runtime IDs and their decoded 16 bytes, cluster, partitions, offsets, unchanged DB inventory, focused/full test results and any differences. Mark live gate PASS only with evidence. No writes or replay are required in FIX.07A. Do not commit.
4. After PASS, continue KG.INT.01D from its preflight and follow its existing runbook. Raw worker's `SOC_RAW_WORKER_TOPIC_ID` must be the newly verified canonical ID, not the earlier corrupted value; set it in the worker process as D directs (do not reveal `.env` or credentials). Keep bootstrap subject to D's verified empty state. The runtime must still reject a configured wrong ID or a changed incarnation. Do not modify the KG code, policy pins, topic, group, offsets, database or Docker volume to force progress. D's actual ingestion, projection, recovery and retrieval are separate acceptance steps.
