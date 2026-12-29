from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, StringConstraints, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[4]
KafkaIdentifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SOC_",
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_env: str = "development"
    api_host: str = "127.0.0.1"
    auth_session_seconds: int = Field(default=28800, ge=60, le=604800)
    auth_idle_seconds: int = Field(default=1800, ge=10, le=86400)
    auth_secure_cookie: bool = False
    api_port: int = Field(default=8000, ge=1, le=65535)
    data_dir: Path = Path("data")
    sqlite_path: Path = Path("metadata/soc-graphrag.sqlite3")
    neo4j_uri: str = "bolt://127.0.0.1:7687"
    neo4j_username: str = "neo4j"
    neo4j_password: SecretStr = SecretStr("")
    graphrag_replay_plan: Path | None = None
    graphrag_replay_dataset: Path | None = None
    graphrag_allow_cloud: bool = False
    kafka_bootstrap_servers: KafkaIdentifier = "127.0.0.1:9092"
    kafka_raw_topic: KafkaIdentifier = "soc.raw.logs.v1"
    kafka_producer_client_id: KafkaIdentifier = "soc-graphrag-producer"
    kafka_consumer_group_id: KafkaIdentifier = "soc-raw-ingestion-v1"
    kafka_delivery_timeout_ms: int = Field(default=10_000, ge=100, le=300_000)
    kafka_metadata_timeout_s: float = Field(default=3.0, ge=0.1, le=60, allow_inf_nan=False)
    kafka_producer_outstanding_capacity: int = Field(default=32, ge=1)
    kafka_producer_in_flight_capacity: int = Field(default=16, ge=1)
    kafka_producer_poll_interval_s: float = Field(default=0.02, gt=0, le=1, allow_inf_nan=False)
    kafka_producer_caller_wait_timeout_s: float = Field(default=12.0, gt=0, le=300, allow_inf_nan=False)
    kafka_producer_shutdown_budget_s: float = Field(default=15.0, gt=0, le=300, allow_inf_nan=False)
    acquisition_request_capacity: int = Field(default=32, ge=1)
    acquisition_body_timeout_s: float = Field(default=10.0, gt=0, le=300, allow_inf_nan=False)
    raw_worker_cluster_id: KafkaIdentifier | None = None
    raw_worker_topic_id: KafkaIdentifier | None = None
    raw_worker_allow_bootstrap: bool = False
    raw_worker_batch_size: int = Field(default=100, ge=1, le=100)
    raw_worker_batch_window_ms: int = Field(default=200, ge=1, le=200)
    raw_worker_batch_bytes: int = Field(default=8_388_608, ge=1, le=104_857_600)
    raw_worker_identity_interval_s: float = Field(default=5.0, ge=0.2, le=30, allow_inf_nan=False)
    raw_worker_max_poll_interval_ms: int = Field(default=300_000, ge=30_000, le=900_000)
    raw_worker_shutdown_warning_s: float = Field(default=15.0, gt=0, le=300, allow_inf_nan=False)
    normalization_batch_size: int = Field(default=50, ge=1, le=100)
    normalization_idle_ms: int = Field(default=200, ge=1)
    normalization_retry_limit: int = Field(default=5, ge=0, le=30)
    normalization_initial_retry_s: float = Field(default=2, gt=0, allow_inf_nan=False)
    normalization_max_retry_s: float = Field(default=60, gt=0, allow_inf_nan=False)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @model_validator(mode="after")
    def _check_producer_capacity(self) -> "Settings":
        if self.kafka_producer_in_flight_capacity > self.kafka_producer_outstanding_capacity:
            raise ValueError("Kafka in-flight capacity cannot exceed outstanding capacity")
        return self

    @model_validator(mode="after")
    def _check_normalization_retry_window(self) -> "Settings":
        if self.normalization_initial_retry_s > self.normalization_max_retry_s:
            raise ValueError("Normalization initial retry delay exceeds its maximum")
        return self

    @property
    def sqlite_database(self) -> Path:
        data_root = PROJECT_ROOT / self.data_dir
        return (data_root / self.sqlite_path).resolve()
