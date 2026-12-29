"""Admin account management."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from soc_graphrag.modules.auth.models import AuthError, Role, current
from soc_graphrag.modules.auth.service import (
    PASSWORD_MAX_LENGTH,
    PASSWORD_MIN_LENGTH,
    normalize_username,
    password_hash,
)

router = APIRouter(prefix="/api/v1/users")


class Create(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    username: Annotated[str, Field(min_length=3, max_length=64)]
    password: Annotated[
        str,
        Field(
            min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH, repr=False
        ),
    ]
    role: Role


class Update(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    role: Role | None = None
    active: Annotated[bool, Field(strict=True)] | None = None


def admin():
    principal = current()
    if principal.role != "admin":
        raise AuthError(403, "ADMIN_REQUIRED")
    return principal


@router.get("")
def listing(request: Request, offset: Annotated[int, Query(ge=0, le=100_000)] = 0):
    return request.state.auth.repo.list(admin(), offset)


@router.post("", status_code=201)
def create(body: Create, request: Request):
    principal = admin()
    return request.state.auth.repo.create(
        normalize_username(body.username),
        password_hash(body.password),
        body.role,
        principal,
    )


@router.patch("/{user_id}")
def update(user_id: UUID, body: Update, request: Request):
    return request.state.auth.repo.update(admin(), str(user_id), body.role, body.active)
