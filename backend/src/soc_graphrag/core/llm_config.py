from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from soc_graphrag.core.config import PROJECT_ROOT


class LLMSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SOC_", env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8",
        extra="ignore", hide_input_in_errors=True,
    )

    gemini_api_key: SecretStr = Field(
        default=SecretStr(""), validation_alias=AliasChoices("GEMINI_API_KEY", "SOC_GEMINI_API_KEY"),
    )
    llm_provider: Literal["gemini"] = Field(
        default="gemini", validation_alias=AliasChoices("SOC_LLM_PROVIDER", "LLM_PROVIDER"),
    )
    llm_model: str = Field(
        default="gemini-3.5-flash-lite", min_length=1, max_length=100,
        pattern=r"^[a-zA-Z0-9._-]+$", validation_alias=AliasChoices("SOC_LLM_MODEL", "LLM_MODEL"),
    )
    llm_api_version: Literal["v1beta", "v1"] = "v1beta"
    llm_timeout_seconds: float = Field(default=30, ge=1, le=120, allow_inf_nan=False)
    llm_input_bytes: int = Field(default=24000, ge=2048, le=64000)
    llm_output_bytes: int = Field(default=24000, ge=256, le=64000)
    llm_output_tokens: int = Field(default=3072, ge=128, le=8192)
