"""Recover a simple, grounded Playbook seed from a spurious clarification."""

import re
from ipaddress import ip_address

from soc_graphrag.modules.graphrag.query_models import (
    Constraints,
    Interpretation,
    LiteralSubject,
    Mode,
    Objective,
    Output,
    QueryRequest,
    Reason,
)
from soc_graphrag.modules.knowledge_graph.schema_v21 import (
    SchemaV21Error,
    _replay_token,
)

from .playbooks import Catalog

_LEAD = r"(?:(?:hãy|vui lòng|please)\s+)?(?:điều tra|kiểm tra|rà soát|xem xét|phân tích|investigate|check|review)\s+"
_SIGNAL = r"(?:(?:các\s+)?(?:dấu hiệu|hoạt động)\s+|(?:evidence|signs) of\s+)?"
_TOPIC = r"(?P<topic>[^0-9\r\n,;!?]+?)"
_IP = r"(?:IP\s+)?(?P<ip>[0-9a-f:.]*[0-9a-f:])"
_FORMS = (
    re.compile(
        _LEAD
        + _SIGNAL
        + _TOPIC
        + r"(?:\s+activity)?\s+(?:của|từ|trên|đối với|liên quan đến|for|from|on)\s+"
        + _IP,
        re.IGNORECASE,
    ),
    re.compile(
        _LEAD + _IP + r"\s+(?:có|for)\s+" + _SIGNAL + _TOPIC + r"(?:\s+không)?",
        re.IGNORECASE,
    ),
)


def investigation_seed(
    draft: Interpretation, request: QueryRequest, catalog: Catalog
) -> tuple[Objective, ...] | None:
    context = request.context
    if (
        context.mode is not Mode.INVESTIGATION
        or draft.status != "NEEDS_CLARIFICATION"
        or draft.reason not in (Reason.SCOPE_REQUIRED, Reason.AMBIGUOUS_REQUEST)
    ):
        return None

    # Match the whole request. Additional subjects, filters or time expressions
    # must continue through the original interpretation path.
    question = request.question.strip().rstrip(".?!").strip()
    match = next((m for form in _FORMS if (m := form.fullmatch(question))), None)
    if match is None:
        return None
    address, topic = match["ip"], " ".join(match["topic"].casefold().split())
    try:
        ip_address(address)
        if context.selected_scope:
            _replay_token(context.selected_scope, str(context.environment_id))
    except (ValueError, SchemaV21Error):
        return None

    # The Investigation service owns this recovery and supplies its one catalog
    # snapshot; Query Understanding does not load investigation resources.
    ip_playbooks = {p.id for p in catalog.playbooks if p.subject_type == "IP"}
    tasks = {
        h.requirements[0]
        for h in catalog.hypotheses
        if h.playbook in ip_playbooks and topic in {k.casefold() for k in h.keywords}
    }
    if len(tasks) != 1:
        return None
    return (
        Objective(
            objective_id="investigation_seed",
            subjects=(LiteralSubject(kind="LITERAL", value_type="IP", value=address),),
            constraints=Constraints(source_event_type=tasks.pop()),
            expected_output=Output.EVENTS,
        ),
    )
