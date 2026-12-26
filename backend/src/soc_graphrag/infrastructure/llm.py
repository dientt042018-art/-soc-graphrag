"""Bounded text-only structured LLM calls, with sanitized failure metadata."""

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

import httpx
from google import genai
from google.genai import _interactions_errors as interaction_errors
from google.genai import types
from pydantic import ValidationError

from soc_graphrag.core.llm_config import LLMSettings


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


_PROVIDER_CODES = {
    "INVALID_ARGUMENT", "INVALID_REQUEST", "BAD_REQUEST", "FAILED_PRECONDITION",
    "RESOURCE_EXHAUSTED", "RATE_LIMIT_EXCEEDED", "TOO_MANY_REQUESTS", "UNAUTHENTICATED",
    "PERMISSION_DENIED", "NOT_FOUND", "UNAVAILABLE", "INTERNAL", "DEADLINE_EXCEEDED",
    "SAFETY", "SAFETY_BLOCKED", "PROHIBITED_CONTENT", "REFUSAL",
}


def _safe_provider_code(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    name = value.rsplit("/", 1)[-1].upper().replace("-", "_")
    return name if name in _PROVIDER_CODES else "UNRECOGNIZED"


def _http_diagnostic(exc: interaction_errors.APIStatusError) -> ProviderDiagnostic:
    body = exc.body if isinstance(exc.body, dict) else {}
    error = body.get("error", body)
    error = error if isinstance(error, dict) else {}
    code = _safe_provider_code(error.get("status")) or _safe_provider_code(error.get("code"))
    detail = error.get("message", "")
    detail = detail.casefold() if isinstance(detail, str) else ""
    message = "Gemini rejected the HTTP request."
    if exc.status_code == 400:
        if "schema" in detail and any(word in detail for word in ("too many", "complex", "states", "depth")):
            message = "Gemini reported that the structured response schema exceeds compilation limits."
        elif "schema" in detail or "response_format" in detail or "responseformat" in detail:
            message = "Gemini rejected the structured response format or schema."
        elif "generation" in detail or "max_output_tokens" in detail:
            message = "Gemini rejected a generation setting."
    elif exc.status_code == 404:
        message = "Gemini could not find the requested endpoint, model or resource."
    elif exc.status_code == 429:
        message = "Gemini reported a rate or quota limit."
    return ProviderDiagnostic("provider_http", message, type(exc).__name__, exc.status_code, code)


@dataclass(frozen=True, slots=True)
class StructuredResponse:
    text: str
    usage: TokenUsage = TokenUsage()


class StructuredClient(Protocol):
    def generate(self, system: str, text: str, schema: dict) -> StructuredResponse: ...


class GeminiClient:
    def __init__(self, settings: LLMSettings, *, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self.transport = transport

    def generate(self, system: str, text: str, schema: dict, *, minimal: bool = False,
                 timeout_seconds: float | None = None) -> StructuredResponse:
        settings = self.settings
        if not settings.gemini_api_key.get_secret_value().strip():
            raise LLMError(ErrorCode.NOT_CONFIGURED, diagnostic=ProviderDiagnostic(
                "configuration", "Gemini credentials were not configured for this process.",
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
        options = {} if minimal else {
            "system_instruction": system, "generation_config": {"max_output_tokens": settings.llm_output_tokens},
            "tools": [], "stream": False, "background": False,
        }
        try:
            with (
                httpx.Client(trust_env=False, transport=self.transport) as http,
                genai.Client(
                    vertexai=False,
                    api_key=settings.gemini_api_key.get_secret_value(),
                    http_options=types.HttpOptions(
                        base_url="https://generativelanguage.googleapis.com",
                        api_version=settings.llm_api_version,
                        timeout=round(timeout * 1000),
                        retry_options=types.HttpRetryOptions(attempts=1),
                        httpx_client=http,
                    ),
                ) as client,
            ):
                result = client.interactions.create(
                    model=settings.llm_model, input=text,
                    response_format={"type": "text", "mime_type": "application/json", "schema": schema},
                    store=False,
                    timeout=timeout, automatic_continuation=False,
                    **options,
                )
        except (interaction_errors.APITimeoutError, httpx.TimeoutException, TimeoutError) as exc:
            raise LLMError(ErrorCode.TIMEOUT, diagnostic=ProviderDiagnostic(
                "transport", "The Gemini request timed out.", type(exc).__name__,
            )) from None
        except (interaction_errors.APIResponseValidationError, json.JSONDecodeError) as exc:
            raise LLMError(ErrorCode.INVALID_RESPONSE, diagnostic=ProviderDiagnostic(
                "sdk_response_decode", "The SDK could not decode the Gemini response.",
                type(exc).__name__, getattr(exc, "status_code", None),
            )) from None
        except ValidationError as exc:
            raise LLMError(ErrorCode.API_FAILURE, diagnostic=ProviderDiagnostic(
                "sdk_request_serialization", "The SDK rejected the request configuration.", type(exc).__name__,
            )) from None
        except (interaction_errors.APIConnectionError, httpx.TransportError, OSError) as exc:
            raise LLMError(ErrorCode.CONNECTION, diagnostic=ProviderDiagnostic(
                "transport", "The SDK could not connect to Gemini.", type(exc).__name__,
            )) from None
        except interaction_errors.APIStatusError as exc:
            kind = {
                401: ErrorCode.AUTHENTICATION, 403: ErrorCode.AUTHENTICATION,
                408: ErrorCode.TIMEOUT, 429: ErrorCode.RATE_LIMIT, 504: ErrorCode.TIMEOUT,
            }.get(exc.status_code, ErrorCode.API_FAILURE)
            raise LLMError(kind, diagnostic=_http_diagnostic(exc)) from None
        except interaction_errors.APIError as exc:
            raise LLMError(ErrorCode.API_FAILURE, diagnostic=ProviderDiagnostic(
                "sdk_interaction", "The Gemini SDK failed during the interaction.",
                type(exc).__name__, exc.status_code,
            )) from None
        usage = result.usage
        metrics = TokenUsage(
            getattr(usage, "total_input_tokens", None),
            getattr(usage, "total_output_tokens", None),
            getattr(usage, "total_tokens", None),
        )
        provider_code = next((_safe_provider_code(error.code) for error in result.errors or () if error.code), None)
        refusal = any(
            word in (error.code or "").casefold()
            for error in (result.errors or ())
            for word in ("safety", "prohibited", "refusal", "blocked")
        )
        if refusal:
            raise LLMError(ErrorCode.REFUSAL, metrics, diagnostic=ProviderDiagnostic(
                "provider_result", "Gemini declined the request.", http_status=200, provider_code=provider_code,
            ))
        if result.status in {"incomplete", "requires_continuation", "budget_exceeded", "cancelled"}:
            raise LLMError(ErrorCode.INCOMPLETE, metrics, diagnostic=ProviderDiagnostic(
                "provider_result", "Gemini did not complete generation.", http_status=200, provider_code=provider_code,
            ))
        if result.status == "failed":
            raise LLMError(ErrorCode.API_FAILURE, metrics, diagnostic=ProviderDiagnostic(
                "provider_result", "Gemini reported a failed interaction.", http_status=200,
                provider_code=provider_code,
            ))
        if result.status != "completed" or not result.output_text or not result.output_text.strip():
            raise LLMError(ErrorCode.INVALID_RESPONSE, metrics, diagnostic=ProviderDiagnostic(
                "provider_result", "Gemini returned no usable text output.", http_status=200,
                provider_code=provider_code,
            ))
        if len(result.output_text.encode("utf-8")) > settings.llm_output_bytes:
            raise LLMError(ErrorCode.OUTPUT_LIMIT, metrics, diagnostic=ProviderDiagnostic(
                "response_budget", "Gemini output exceeded the configured byte limit.", http_status=200,
            ))
        return StructuredResponse(result.output_text, metrics)
