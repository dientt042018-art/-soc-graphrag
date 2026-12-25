from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, model_validator

from soc_graphrag.core.config import PROJECT_ROOT
from soc_graphrag.modules.graphrag.query_models import (
    LiteralSubject,
    Model,
    Objective,
    QueryResult,
    Text,
)
from soc_graphrag.modules.graphrag.query_understanding import _strict_object

from .models import Fact, FactCode, HypothesisId, PlaybookId, Task


class AmbiguousPlaybookAnchor(ValueError):
    """The query contains more than one eligible investigation anchor."""

# Meanings and limits reflect the existing evaluator; policy values stay in the catalog.
FACT_CATALOG: dict[FactCode, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "APPROVED_ALERT_SIGNATURE": (
        "Có cảnh báo của đối tượng khớp chữ ký đã duyệt trong catalog.",
        ("IP",),
        ("Chữ ký chưa chứng minh hành vi dò quét hoặc xâm nhập.",),
    ),
    "EC01_MATCHING_FLOW": (
        "Có kết quả tương quan EC.01 từ cảnh báo mang chữ ký đã duyệt tới một luồng mạng.",
        ("IP",),
        ("Đây là tương quan tính toán và chưa chứng minh quan hệ nhân quả.",),
    ),
    "DISTINCT_HTTP_404_PATHS_IN_SCOPED_WINDOW": (
        "Có đủ yêu cầu từ IP nguồn trả 404 trên các đường dẫn khác nhau, với bằng chứng gốc độc lập, trong cùng nguồn, host scope và cửa sổ chính sách.",
        ("IP",),
        ("404 cũng có thể do truy cập thông thường hoặc trình thu thập dữ liệu.",),
    ),
    "INDEPENDENT_AUTH_FAILURES_IN_SCOPED_WINDOW": (
        "Có đủ lần USER_AUTH thất bại độc lập trong cùng ngữ cảnh tài khoản, host, nguồn và dịch vụ đã xác minh, trong cửa sổ chính sách.",
        ("USERNAME",),
        ("Có thể do nhập sai thông tin hoặc tự động hóa lỗi thời.",),
    ),
    "LINKED_LATER_SUCCESS": (
        "Có USER_AUTH hoặc OpenSSH thành công sau chuỗi thất bại, trong cùng ngữ cảnh xác thực đã xác minh và cửa sổ liên kết, với bằng chứng gốc độc lập.",
        ("USERNAME",),
        (
            "Liên kết chưa chứng minh tài khoản bị xâm nhập hoặc ý định của người đăng nhập.",
        ),
    ),
}

FACT_TASKS: dict[FactCode, tuple[Task, ...]] = {
    "APPROVED_ALERT_SIGNATURE": ("alert",),
    "EC01_MATCHING_FLOW": ("alert", "alert_flow"),
    "DISTINCT_HTTP_404_PATHS_IN_SCOPED_WINDOW": ("http_request",),
    "INDEPENDENT_AUTH_FAILURES_IN_SCOPED_WINDOW": ("user_auth",),
    "LINKED_LATER_SUCCESS": ("user_auth", "ssh_login_accepted"),
}

_CLAIMS: dict[HypothesisId, tuple[str, tuple[FactCode, ...]]] = {
    "H01": (
        "Có cảnh báo mang chữ ký đã duyệt và có luồng mạng khớp theo quy tắc EC.01.",
        ("APPROVED_ALERT_SIGNATURE", "EC01_MATCHING_FLOW"),
    ),
    "H02": (
        "Có đủ yêu cầu HTTP trả 404 trên các đường dẫn khác nhau trong cùng phạm vi và cửa sổ thời gian.",
        ("DISTINCT_HTTP_404_PATHS_IN_SCOPED_WINDOW",),
    ),
    "H03": (
        "Có đủ lần xác thực thất bại độc lập trong cùng ngữ cảnh và cửa sổ thời gian.",
        ("INDEPENDENT_AUTH_FAILURES_IN_SCOPED_WINDOW",),
    ),
    "H04": (
        "Có chuỗi xác thực thất bại được tiếp nối bởi xác thực thành công trong cùng ngữ cảnh xác thực.",
        ("INDEPENDENT_AUTH_FAILURES_IN_SCOPED_WINDOW", "LINKED_LATER_SUCCESS"),
    ),
}


class Playbook(Model):
    id: PlaybookId
    document: Literal["network_web.md", "account_authentication.md"]
    subject_type: Literal["IP", "USERNAME"]
    survey: tuple[Task, ...] = Field(min_length=1, max_length=6)


class HypothesisTemplate(Model):
    id: HypothesisId
    playbook: PlaybookId
    title: Text
    keywords: tuple[Text, ...] = Field(min_length=1, max_length=20)
    requirements: tuple[Task, ...]
    limitations: tuple[Text, ...] = Field(min_length=1, max_length=8)
    signature_ids: tuple[Text, ...] = ()
    minimum: Annotated[int, Field(strict=True, ge=2, le=100)] | None = None
    window_seconds: Annotated[int, Field(strict=True, ge=1, le=3600)] | None = None

    @property
    def statement(self) -> str:
        return _CLAIMS[self.id][0]

    @property
    def facts(self) -> tuple[Fact, ...]:
        return tuple(
            Fact(predicate=code, expected=True) for code in _CLAIMS[self.id][1]
        )


class Catalog(Model):
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    playbooks: tuple[Playbook, ...] = Field(min_length=2, max_length=2)
    hypotheses: tuple[HypothesisTemplate, ...] = Field(min_length=4, max_length=4)

    @model_validator(mode="after")
    def check_catalog(self):
        playbooks = {p.id: p for p in self.playbooks}
        if set(playbooks) != {"PB.01", "PB.02"}:
            raise ValueError("Missing or duplicate playbook")
        for key, subject, file in (
            ("PB.01", "IP", "network_web.md"),
            ("PB.02", "USERNAME", "account_authentication.md"),
        ):
            p = playbooks[key]
            permitted = (
                {"alert", "http_request", "flow", "dns"}
                if key == "PB.01"
                else {"user_auth", "ssh_login_accepted", "user_acct", "user_start"}
            )
            if (
                p.subject_type != subject
                or p.document != file
                or len(set(p.survey)) != len(p.survey)
                or not set(p.survey) <= permitted
            ):
                raise ValueError("Invalid playbook contract")
        definitions = {
            "H01": ("PB.01", ("alert", "alert_flow"), True, False, False),
            "H02": ("PB.01", ("http_request",), False, True, True),
            "H03": ("PB.02", ("user_auth",), False, True, True),
            "H04": ("PB.02", ("user_auth", "ssh_login_accepted"), False, False, True),
        }
        if {h.id for h in self.hypotheses} != definitions.keys():
            raise ValueError("Missing or duplicate hypothesis")
        for h in self.hypotheses:
            if (
                h.playbook,
                h.requirements,
                bool(h.signature_ids),
                h.minimum is not None,
                h.window_seconds is not None,
            ) != definitions[h.id]:
                raise ValueError("Invalid hypothesis requirements")
            if len(set(h.signature_ids)) != len(h.signature_ids) or any(
                not (s.isascii() and s.isdecimal()) for s in h.signature_ids
            ):
                raise ValueError("Invalid signature IDs")
        return self

    def hypothesis(self, identifier: HypothesisId) -> HypothesisTemplate:
        return next(h for h in self.hypotheses if h.id == identifier)


def load_catalog(
    root: Path = PROJECT_ROOT / "resources/investigation_playbooks",
) -> Catalog:
    with (root / "hypotheses.json").open("rb") as handle:
        payload = handle.read(64_001)
    if len(payload) > 64_000:
        raise ValueError("Hypothesis catalog exceeds size limit")
    catalog = Catalog.model_validate(
        json.loads(payload.decode("utf-8"), object_pairs_hook=_strict_object)
    )
    for playbook in catalog.playbooks:
        with (root / playbook.document).open("rb") as handle:
            document = handle.read()
            if not document or not document.decode("utf-8").strip():
                raise ValueError("Empty playbook")
    return catalog


def select_playbook(
    catalog: Catalog, query: QueryResult
) -> tuple[Playbook, LiteralSubject, Objective] | None:
    """Return an anchor only when the query contains exactly one candidate."""
    candidates = []
    for playbook in catalog.playbooks:
        for objective in query.objectives:
            for subject in objective.subjects:
                if (
                    isinstance(subject, LiteralSubject)
                    and subject.value_type == playbook.subject_type
                ):
                    candidates.append((playbook, subject, objective))
    unique = {
        (
            playbook.id,
            subject.value_type,
            subject.value,
            objective.objective_id,
            objective.constraints.source_id,
            objective.constraints.scope,
            objective.constraints.start_ms,
            objective.constraints.end_ms,
        ): (playbook, subject, objective)
        for playbook, subject, objective in candidates
    }
    if not unique:
        return None
    if len(unique) != 1:
        raise AmbiguousPlaybookAnchor("AMBIGUOUS_PLAYBOOK_ANCHOR")
    return next(iter(unique.values()))


