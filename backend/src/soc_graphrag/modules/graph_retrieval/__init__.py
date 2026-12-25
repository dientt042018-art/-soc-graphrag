"""Planning, execution and access for graph evidence."""

from importlib import import_module

__all__ = [
    "EvidenceAssembler",
    "ExecutionResult",
    "ExecutionStatus",
    "InvestigationEvidenceSet",
    "ObjectiveResult",
    "PlanResult",
    "PlanStatus",
    "RetrievalBudget",
    "RetrievalExecutor",
    "RetrievalPlan",
    "RetrievalPlanner",
    "RetrievalStep",
    "StepResult",
]


def __getattr__(name):
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = {
        "EvidenceAssembler": "assembler",
        "RetrievalExecutor": "executor",
        "RetrievalPlanner": "planner",
    }.get(name, "models")
    return getattr(import_module(f".{module}", __name__), name)
