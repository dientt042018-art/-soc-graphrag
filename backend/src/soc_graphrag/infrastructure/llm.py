"""Bounded text-only DeepSeek Responses calls with sanitized diagnostics."""

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

import httpx
from openai import (
    APIConnectionError,
    APIResponseValidationError,
    APIStatusError,
    APITimeoutError,
    OpenAI,
)

from soc_graphrag.core.llm_config import LLMSettings

DEEPSEEK_BASE_URL = "https://api.deepseek.com"


class ErrorCode(StrEnum):
    NOT_CONFIGURED = "NOT_CONFIGURED"
    INPUT_LIMIT = "INPUT_LIMIT"
    OUTPUT_LIMIT = "OUTPUT_LIMIT"
    TIMEOUT = "TIMEOUT"
    CONNECTION = "CONNECTION"
    RATE_LIMIT = "RATE_LIMIT"
    AUTHENTICATION = "AUTHENTICATION"
    API_FAILURE = "API_FAILURE"
    REFUSAL = "REFUSAL"
    INCOMPLETE = "INCOMPLETE"
    INVALID_RESPONSE = "INVALID_RESPONSE"


@dataclass(frozen=True, slots=True)
class TokenUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    reasoning_tokens: int | None = None
    cached_input_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class ProviderDiagnostic:
    stage: str
    message: str
    exception_class: str | None = None
    http_status: int | None = None
    provider_code: str | None = None


class LLMError(RuntimeError):
    def __init__(self, code: ErrorCode, usage: TokenUsage = TokenUsage(), *,
                 diagnostic: ProviderDiagnostic | None = None):
        super().__init__(code.value)
        self.code = code
        self.usage = usage
        self.diagnostic = diagnostic


@dataclass(frozen=True, slots=True)
class StructuredResponse:
    text: str
    usage: TokenUsage = TokenUsage()


class StructuredClient(Protocol):
    def generate(self, system: str, text: str, schema: dict) -> StructuredResponse: ...


def token_usage(response):
    usage = getattr(response, "usage", None)
    return TokenUsage(
        getattr(usage, "input_tokens", None),
        getattr(usage, "output_tokens", None),
        getattr(usage, "total_tokens", None),
        getattr(getattr(usage, "output_tokens_details", None), "reasoning_tokens", None),
        getattr(getattr(usage, "input_tokens_details", None), "cached_tokens", None),
    )


class DeepSeekClient:
    def __init__(self, settings: LLMSettings, *, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self.transport = transport

    def generate(self, system: str, text: str, schema: dict, *,
                 timeout_seconds: float | None = None) -> StructuredResponse:
        settings = self.settings
        key = settings.deepseek_api_key.get_secret_value().strip()
        if not key:
            raise LLMError(ErrorCode.NOT_CONFIGURED, diagnostic=ProviderDiagnostic(
                "configuration", "DeepSeek credentials were not configured.",
            ))
        if sum(len(part.encode("utf-8")) for part in (system, text, json.dumps(schema))) > settings.llm_input_bytes:
            raise LLMError(ErrorCode.INPUT_LIMIT, diagnostic=ProviderDiagnostic(
                "request_budget", "Request exceeded the configured input byte limit.",
            ))
        timeout = settings.llm_timeout_seconds if timeout_seconds is None else min(
            settings.llm_timeout_seconds, timeout_seconds
        )
        if timeout < 0.001:
            raise LLMError(ErrorCode.TIMEOUT, diagnostic=ProviderDiagnostic(
                "request_budget", "The request deadline has elapsed.",
            ))
        try:
            with (
                httpx.Client(trust_env=False, transport=self.transport) as http,
                OpenAI(api_key=key, base_url=DEEPSEEK_BASE_URL, timeout=timeout,
                       max_retries=0, http_client=http) as client,
            ):
                response = client.responses.create(
                    model=settings.llm_model, instructions=system, input=text,
                    reasoning={"effort": "high"}, max_output_tokens=settings.llm_output_tokens,
                    text={"format": {"type": "json_schema", "name": "graphrag_output", "schema": schema}},
                    store=False,
                )
        except APITimeoutError as exc:
            raise LLMError(ErrorCode.TIMEOUT, diagnostic=ProviderDiagnostic(
                "transport", "The DeepSeek request timed out.", type(exc).__name__,
            )) from None
        except APIConnectionError as exc:
            raise LLMError(ErrorCode.CONNECTION, diagnostic=ProviderDiagnostic(
                "transport", "The SDK could not connect to DeepSeek.", type(exc).__name__,
            )) from None
        except APIStatusError as exc:
            status = exc.status_code
            code = (ErrorCode.AUTHENTICATION if status in (401, 403) else
                    ErrorCode.RATE_LIMIT if status == 429 else ErrorCode.API_FAILURE)
            raise LLMError(code, diagnostic=ProviderDiagnostic(
                "provider_http", "DeepSeek rejected the request.", type(exc).__name__, status,
            )) from None
        except APIResponseValidationError as exc:
            raise LLMError(ErrorCode.INVALID_RESPONSE, diagnostic=ProviderDiagnostic(
                "sdk_response_decode", "The SDK could not decode the response.", type(exc).__name__,
            )) from None

        usage = token_usage(response)
        status = getattr(response, "status", None)
        details = getattr(response, "incomplete_details", None)
        if getattr(details, "reason", None) == "content_filter":
            raise LLMError(ErrorCode.REFUSAL, usage, diagnostic=ProviderDiagnostic(
                "provider_result", "DeepSeek filtered the response.", http_status=200,
            ))
        if status == "incomplete":
            raise LLMError(ErrorCode.INCOMPLETE, usage, diagnostic=ProviderDiagnostic(
                "provider_result", "DeepSeek returned an incomplete response.", http_status=200,
            ))
        if status != "completed":
            raise LLMError(ErrorCode.API_FAILURE, usage, diagnostic=ProviderDiagnostic(
                "provider_result", "DeepSeek did not complete the response.", http_status=200,
            ))
        if any(getattr(part, "type", None) == "refusal"
               for item in (getattr(response, "output", None) or ())
               for part in (getattr(item, "content", None) or ())):
            raise LLMError(ErrorCode.REFUSAL, usage, diagnostic=ProviderDiagnostic(
                "provider_result", "DeepSeek declined the response.", http_status=200,
            ))
        try:
            output = getattr(response, "output_text", None)
        except (AttributeError, TypeError):
            output = None
        if not output or not output.strip():
            raise LLMError(ErrorCode.INVALID_RESPONSE, usage, diagnostic=ProviderDiagnostic(
                "provider_result", "DeepSeek returned no usable text.", http_status=200,
            ))
        if len(output.encode("utf-8")) > settings.llm_output_bytes:
            raise LLMError(ErrorCode.OUTPUT_LIMIT, usage, diagnostic=ProviderDiagnostic(
                "response_budget", "Response exceeded the configured output byte limit.", http_status=200,
            ))
        return StructuredResponse(output, usage)
