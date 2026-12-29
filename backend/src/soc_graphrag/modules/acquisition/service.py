from contextlib import nullcontext
from datetime import datetime

from pydantic import SecretStr

from soc_graphrag.core.config import Settings
from soc_graphrag.infrastructure.kafka.coordinator import ProducerCoordinator
from soc_graphrag.infrastructure.kafka.producer import DeliveryMetadata
from soc_graphrag.modules.source_registry.service import SourceRegistryService

from .contracts import (
    ExternalMessage,
    build_envelope,
    build_partition_key,
    serialize_envelope,
)


class AcquisitionService:
    def __init__(self, settings: Settings, registry: SourceRegistryService, producer: ProducerCoordinator) -> None:
        self._topic = settings.kafka_raw_topic
        self._registry = registry
        self._producer = producer

    def ingest(self, message: ExternalMessage, credential: str | SecretStr, *, received_at: datetime, admission=nullcontext) -> DeliveryMetadata:
        context = self._registry.authorize_ingestion(credential, message.external_source_id)
        envelope = build_envelope(message, context, received_at=received_at)
        key = build_partition_key(envelope.environment_id, envelope.source_id)
        value = serialize_envelope(envelope)
        with admission():
            delivery = self._producer.submit(self._topic, key, value)
        return delivery.wait()
