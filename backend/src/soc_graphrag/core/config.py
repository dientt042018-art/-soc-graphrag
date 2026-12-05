from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, StringConstraints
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
    api_port: int = Field(default=8000, ge=1, le=65535)
    data_dir: Path = Path("data")
    sqlite_path: Path = Path("metadata/soc-graphrag.sqlite3")
    neo4j_uri: str = "bolt://127.0.0.1:7687"
    neo4j_username: str = "neo4j"
    neo4j_password: SecretStr = SecretStr("")
    kafka_bootstrap_servers: KafkaIdentifier = "127.0.0.1:9092"
    kafka_raw_topic: KafkaIdentifier = "soc.raw.logs.v1"
    kafka_producer_client_id: KafkaIdentifier = "soc-graphrag-producer"
    kafka_consumer_group_id: KafkaIdentifier = "soc-raw-ingestion-v1"
    kafka_delivery_timeout_ms: int = Field(default=10_000, ge=100, le=300_000)
    kafka_metadata_timeout_s: float = Field(default=3.0, ge=0.1, le=60, allow_inf_nan=False)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @property
    def sqlite_database(self) -> Path:
        data_root = PROJECT_ROOT / self.data_dir
        return (data_root / self.sqlite_path).resolve()
