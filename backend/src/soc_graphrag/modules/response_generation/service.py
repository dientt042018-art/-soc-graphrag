from dataclasses import asdict
from itertools import count
from time import perf_counter

from soc_graphrag.core.llm_config import LLMSettings
from soc_graphrag.infrastructure.llm import (
    ErrorCode,
    GeminiClient,
    LLMError,
    StructuredClient,
)
from soc_graphrag.modules.evidence_reasoning.models import (
    ReasoningResult,
    StageEvidenceRef,
)
from soc_graphrag.modules.query_understanding.models import Output, State
from soc_graphrag.modules.retrieval_execution.models import ExecutionStatus, Existence

from .context_builder import ContextError, build_context, coverage_of
from .models import (
    MAX_FINDING_CITATIONS,
    Citation,
    Finding,
    GenerationMetadata,
    ResponseResult,
)
from .prompts import build_prompt
from .result_formatter import format_results
from .validator import ResponseValidationError, validate_response


class ResponseService:
    def __init__(
        self,
        client: StructuredClient,
        *,
        provider: str,
        model: str,
        max_input_bytes: int = 24_000,
        max_output_bytes: int = 24_000,
    ):
        self.client, self.provider, self.model = client, provider, model
        self.max_input_bytes, self.max_output_bytes = max_input_bytes, max_output_bytes

    @classmethod
    def from_settings(cls, settings: LLMSettings) -> "ResponseService":
        return cls(
            GeminiClient(settings),
            provider=settings.llm_provider,
            model=settings.llm_model,
            max_input_bytes=settings.llm_input_bytes,
            max_output_bytes=settings.llm_output_bytes,
        )

    def _metadata(self, state="NOT_RUN", **details) -> GenerationMetadata:
        return GenerationMetadata(
            provider=self.provider, model=self.model, llm_status=state, **details
        )

    def generate(self, reasoning: ReasoningResult) -> ResponseResult:
        query = reasoning.query
        if query.status is State.NEEDS_CLARIFICATION:
            return ResponseResult(
                mode=query.mode,
                status="CLARIFICATION",
                retrieval_status=reasoning.status,
                answer=query.clarification or "Cần làm rõ yêu cầu trước khi truy xuất.",
                generation=self._metadata(),
            )
        if query.status is not State.READY or reasoning.status in ("FAILED", "BLOCKED"):
            return ResponseResult(
                mode=query.mode,
                status="BLOCKED",
                retrieval_status=reasoning.status,
                answer="Chưa có kết quả truy xuất đủ tin cậy để trả lời.",
                coverage=coverage_of(reasoning),
                generation=self._metadata(),
                limitations=("UPSTREAM_NOT_USABLE",),
            )
        try:
            context = build_context(reasoning, max_input_bytes=self.max_input_bytes)
            by_ref = {c.reference: c for c in context.citations}
            local_citations: dict[str, Citation] = {}
            next_number = count(len(context.citations) + 1)

            def cite(ref: StageEvidenceRef) -> str:
                citation = by_ref.get(ref)
                if citation is None:
                    citation = Citation(code=f"E{next(next_number)}", reference=ref)
                    by_ref[ref] = citation
                local_citations[citation.code] = citation
                return citation.code

            objective_results, http_list = format_results(
                reasoning, context.coverage, cite
            )
        except ContextError as exc:
            return ResponseResult(
                mode=query.mode,
                status="BLOCKED",
                retrieval_status=reasoning.status,
                answer="Không thể xác minh được tham chiếu bằng chứng.",
                generation=self._metadata(),
                limitations=(str(exc),),
            )

        def citations_for(used):
            return tuple(
                {
                    c.code: c
                    for c in (
                        *(c for c in context.citations if c.code in used),
                        *local_citations.values(),
                    )
                }.values()
            )

        common = dict(
            mode=query.mode,
            retrieval_status=reasoning.status,
            coverage=context.coverage,
            objective_results=objective_results,
            hypotheses=reasoning.hypotheses,
            assessments=reasoning.assessments,
            http_activities=http_list,
            limitations=tuple(
                dict.fromkeys(
                    (
                        *context.limitations,
                        *(
                            limit
                            for a in reasoning.assessments
                            for limit in a.limitations
                        ),
                    )
                )
            ),
        )

        def fallback(reason, generation=None):
            findings = []
            for row, presentation in zip(
                context.coverage, objective_results, strict=True
            ):
                prefix = f"Giai đoạn {row.stage}, mục tiêu {row.objective_id}."
                if row.exact_count is not None:
                    detail = f"Số đếm chính xác trong phạm vi là {row.exact_count}."
                    if row.groups:
                        detail += " Xem phân nhóm trong kết quả có cấu trúc."
                elif row.exists in (Existence.TRUE, Existence.FALSE):
                    detail = (
                        "Đã xác minh có kết quả phù hợp."
                        if row.exists is Existence.TRUE
                        else "Đã xác minh không có kết quả phù hợp."
                    )
                elif row.exists is Existence.UNKNOWN:
                    detail = "Chưa xác định được có kết quả phù hợp hay không."
                elif presentation.retrieved_count:
                    detail = f"Đã truy xuất {presentation.retrieved_count} bằng chứng."
                elif row.status is ExecutionStatus.COMPLETE:
                    detail = "Không có bằng chứng được ghi nhận cho mục tiêu này."
                else:
                    detail = "Chưa có kết quả đã xác minh cho mục tiêu này."
                if row.status is ExecutionStatus.PARTIAL:
                    detail += " Truy xuất chưa đầy đủ."
                findings.append(
                    Finding(
                        text=f"{prefix} {detail}",
                        citations=presentation.citations[:MAX_FINDING_CITATIONS],
                    )
                )
            for assessment in reasoning.assessments:
                identifier = assessment.hypothesis_id
                unresolved = sum(
                    condition.met is None for condition in assessment.conditions
                )
                findings.append(
                    Finding(
                        text=f"{identifier}: {assessment.status}. Điều kiện chưa xác định: {unresolved}.",
                        citations=(),
                        hypothesis=identifier,
                    )
                )
                for label, refs in (
                    ("hỗ trợ", assessment.supporting_evidence),
                    ("phản bác", assessment.contradicting_evidence),
                ):
                    if refs:
                        findings.append(
                            Finding(
                                text=f"Bằng chứng {label} cho {identifier}.",
                                citations=tuple(
                                    cite(ref)
                                    for ref in tuple(dict.fromkeys(refs))[
                                        :MAX_FINDING_CITATIONS
                                    ]
                                ),
                                hypothesis=identifier,
                            )
                        )
            if reason == "NO_MATCHING_EVIDENCE":
                answer = "Không tìm thấy kết quả phù hợp trong phạm vi đã kiểm tra."
            elif reason == "NO_VERIFIED_RESULTS":
                answer = "Chưa có kết quả đã xác minh để trình bày."
            elif reason == "CONTEXT_BUDGET_EXCEEDED":
                answer = "Ngữ cảnh vượt giới hạn gửi Gemini. Dưới đây là kết quả đã xác minh tại hệ thống."
            elif reason == "QUESTION_WITHHELD":
                answer = "Câu hỏi được giữ lại trong hệ thống. Dưới đây là kết quả đã xác minh."
            elif generation and generation.llm_status == "INVALID_OUTPUT":
                answer = "Phản hồi của Gemini không hợp lệ. Dưới đây là kết quả đã xác minh tại hệ thống."
            else:
                answer = "Gemini không thể tạo câu trả lời. Dưới đây là kết quả đã xác minh tại hệ thống."
            if "RETRIEVAL_INCOMPLETE" in context.limitations:
                answer += " Truy xuất chưa đầy đủ."
            referenced = {c for f in findings for c in f.citations}
            return ResponseResult(
                status="FALLBACK",
                answer=answer,
                findings=tuple(findings),
                citations=citations_for(referenced),
                generation=generation or self._metadata(),
                fallback_reason=reason,
                **common,
            )

        if "QUESTION_WITHHELD" in context.limitations:
            return fallback("QUESTION_WITHHELD")
        executions = tuple(s.execution for s in reasoning.stages if s.execution)
        if (
            reasoning.status == "COMPLETE"
            and context.coverage
            and not (reasoning.hypotheses or reasoning.assessments)
            and all(o.status is ExecutionStatus.COMPLETE for o in context.coverage)
            and all(
                o.exact_count in (None, 0)
                and o.exists not in (Existence.TRUE, Existence.UNKNOWN)
                for o in context.coverage
            )
            and all(
                not any(
                    ref.kind != "aggregations"
                    and (
                        ref.kind != "provenance" or o.output is Output.EVIDENCE_DETAILS
                    )
                    for o in e.objectives
                    for ref in o.evidence
                )
                for e in executions
            )
        ):
            return fallback("NO_MATCHING_EVIDENCE")
        if not context.payload:
            return fallback("CONTEXT_BUDGET_EXCEEDED")
        if not context.coverage and not context.citations:
            return fallback("NO_VERIFIED_RESULTS")
        started = perf_counter()
        try:
            output = self.client.generate(*build_prompt(context))
        except LLMError as exc:
            return fallback(
                exc.code.value,
                self._metadata(
                    "PROVIDER_ERROR",
                    calls=0
                    if exc.code in (ErrorCode.NOT_CONFIGURED, ErrorCode.INPUT_LIMIT)
                    else 1,
                    latency_ms=round((perf_counter() - started) * 1000),
                    error=exc.code.value,
                    **asdict(exc.usage),
                ),
            )
        elapsed = round((perf_counter() - started) * 1000)
        details = dict(calls=1, latency_ms=elapsed, **asdict(output.usage))
        try:
            answer, used = validate_response(
                output.text, context, max_output_bytes=self.max_output_bytes
            )
        except ResponseValidationError as exc:
            return fallback(
                str(exc),
                self._metadata(
                    "INVALID_OUTPUT",
                    error=str(exc),
                    validation=exc.diagnostic,
                    **details,
                ),
            )
        return ResponseResult(
            status="GENERATED",
            answer=answer.answer,
            findings=answer.findings,
            citations=citations_for(used),
            generation=self._metadata("SUCCESS", **details),
            **common,
        )
