from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from soc_graphrag.core.config import PROJECT_ROOT


class LLMSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SOC_", env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8",
        extra="ignore", hide_input_in_errors=True,
    )

    deepseek_api_key: SecretStr = Field(
        default=SecretStr(""), validation_alias="DEEPSEEK_API_KEY",
    )
    llm_provider: Literal["deepseek"] = Field(
        default="deepseek", validation_alias=AliasChoices("SOC_LLM_PROVIDER", "LLM_PROVIDER"),
    )
    llm_model: Literal["deepseek-flash"] = Field(
        default="deepseek-flash", validation_alias=AliasChoices("SOC_LLM_MODEL", "LLM_MODEL"),
    )
    llm_timeout_seconds: float = Field(default=30, ge=1, le=120, allow_inf_nan=False)
    llm_input_bytes: int = Field(default=24000, ge=2048, le=64000)
    llm_output_bytes: int = Field(default=24000, ge=256, le=64000)
    llm_output_tokens: int = Field(default=3072, ge=128, le=8192)
