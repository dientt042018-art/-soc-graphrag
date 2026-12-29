"""Workspace identity and request-scoped principal."""

from contextvars import ContextVar
from dataclasses import dataclass, field
from time import time_ns
from typing import Literal

Role = Literal["admin", "soc_analyst"]


class AuthError(Exception):
    def __init__(self, status: int, detail: str):
        self.status = status
        self.detail = detail
        super().__init__(detail)


@dataclass(frozen=True)
class Principal:
    user_id: str
    username: str
    role: Role
    session_id: str = field(repr=False)
    csrf: str = field(repr=False)

    def public(self):
        return dict(
            id=self.user_id,
            username=self.username,
            role=self.role,
            csrf_token=self.csrf,
        )


principal_context: ContextVar[Principal | None] = ContextVar(
    "workspace_principal", default=None
)


def current() -> Principal:
    principal = principal_context.get()
    if principal is None:
        raise AuthError(401, "SESSION_REQUIRED")
    return principal


def now_ms():
    return time_ns() // 1_000_000
