from typing import Annotated

from pydantic import Field, StringConstraints

from soc_graphrag.modules.graphrag.query_models import (
    Capability,
    Mode,
    Model,
    TimeWindow,
)

Selector = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)
]


class GraphRAGRequest(Model):
    """Selectors are supplied by the trusted operator, separately from the question."""

    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ]
    mode: Mode = Mode.QUERY
    environment: Selector | None = None
    target: Selector | None = None
    allow_all_sources: bool = False
    allowed_sources: tuple[Selector, ...] = Field(default=(), max_length=128)
    source: Selector | None = None
    allowed_scopes: tuple[Selector, ...] = Field(default=(), max_length=128)
    scope: Selector | None = None
    time: TimeWindow | None = None
    capabilities: frozenset[Capability] = frozenset(Capability)
