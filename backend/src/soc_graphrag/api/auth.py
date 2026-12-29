"""Shared HTTP session boundary for the Workspace and Explorer local hosts."""

import secrets
import sqlite3
from ipaddress import ip_address
from typing import Annotated

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from soc_graphrag.modules.auth.models import AuthError, current, principal_context
from soc_graphrag.modules.auth.service import COOKIE, PASSWORD_MAX_LENGTH

router = APIRouter(prefix="/api/v1/auth")
LOGIN = "/api/v1/auth/login"
LOGOUT = "/api/v1/auth/logout"
SAFE = {"GET", "HEAD", "OPTIONS"}


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    username: Annotated[str, Field(min_length=1, max_length=128)]
    password: Annotated[
        str, Field(min_length=1, max_length=PASSWORD_MAX_LENGTH, repr=False)
    ]


def _local(host):
    try:
        return host == "localhost" or ip_address(host or "").is_loopback
    except ValueError:
        return False


def guard(request):
    if (
        not request.client
        or not _local(request.client.host)
        or not _local(request.url.hostname)
    ):
        raise AuthError(403, "LOCAL_ORIGIN_REQUIRED")
    if len(request.headers.getlist("host")) != 1 or request.headers.getlist(
        "sec-fetch-site"
    ) not in ([], ["none"], ["same-origin"]):
        raise AuthError(403, "LOCAL_ORIGIN_REQUIRED")
    origins = request.headers.getlist("origin")
    expected = [f"{request.url.scheme}://{request.url.netloc}"]
    if origins not in ([], expected) or (
        request.method not in SAFE and origins != expected
    ):
        raise AuthError(403, "LOCAL_ORIGIN_REQUIRED")


def _failure(error):
    return JSONResponse(
        {"detail": error.detail},
        status_code=error.status,
        headers={"Cache-Control": "no-store"},
    )


def install_auth(app: FastAPI, get_service, *, workspace=False):
    if workspace:
        app.include_router(router)
        from .users import router as users

        app.include_router(users)
    else:
        app.add_api_route("/api/explorer/session", me, methods=["GET"])

    @app.exception_handler(AuthError)
    async def auth_error(_request, exc):
        return _failure(exc)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, _exc):
        return JSONResponse(
            {"detail": "INVALID_REQUEST"},
            status_code=422,
            headers={"Cache-Control": "no-store"},
        )

    @app.middleware("http")
    async def authenticate(request, call_next):
        path = request.url.path
        cookie = request.cookies.get(COOKIE)
        # Agent delivery keeps its independently verified machine credential.
        agent = (
            workspace
            and request.method == "POST"
            and path == "/api/v1/logs"
            and not cookie
            and not request.headers.get("origin")
            and not request.headers.get("sec-fetch-site")
        )
        if (
            not path.startswith("/api/")
            or (
                workspace
                and request.method == "GET"
                and path in {"/api/v1/health/live", "/api/v1/health/ready"}
            )
            or agent
        ):
            return await call_next(request)
        try:
            guard(request)
            service = get_service(request)
            request.state.auth = service
            public_login = workspace and path == LOGIN and request.method == "POST"
            logout = workspace and path == LOGOUT and request.method == "POST"
            if public_login or logout:
                if request.headers.getlist("content-type") != ["application/json"]:
                    raise AuthError(415, "JSON_REQUIRED")
                length = request.headers.get("content-length", "")
                if (
                    not length.isascii()
                    or not length.isdecimal()
                    or len(length) > 4
                    or int(length) > 4096
                ):
                    raise AuthError(413, "REQUEST_TOO_LARGE")

            if public_login:
                response = await call_next(request)
            else:
                try:
                    principal = await run_in_threadpool(
                        service.authenticate,
                        cookie,
                        touch=not logout
                        and path not in {"/api/v1/auth/me", "/api/explorer/session"},
                    )
                except AuthError as error:
                    if not logout or error.status != 401:
                        raise
                    response = Response(status_code=204)
                    clear_cookie(
                        response, service.secure or request.url.scheme == "https"
                    )
                else:
                    if request.method not in SAFE:
                        values = request.headers.getlist("x-csrf-token")
                        if (
                            len(values) != 1
                            or not values[0].isascii()
                            or not secrets.compare_digest(values[0], principal.csrf)
                        ):
                            raise AuthError(403, "CSRF_REQUIRED")
                        if (
                            workspace
                            and (
                                path.startswith("/api/v1/users")
                                or path.startswith("/api/v1/sources")
                                or path.startswith("/api/v1/environments")
                                or path == "/api/v1/logs"
                            )
                            and principal.role != "admin"
                        ):
                            raise AuthError(403, "ADMIN_REQUIRED")
                    token = principal_context.set(principal)
                    try:
                        response = await call_next(request)
                        if (
                            path.startswith("/api/explorer")
                            or path.startswith("/api/v1/graphrag")
                        ) and response.status_code < 400:
                            await run_in_threadpool(
                                service.authenticate, cookie, touch=False
                            )
                    finally:
                        principal_context.reset(token)
            response.headers["Cache-Control"] = "no-store"
            return response
        except AuthError as error:
            return _failure(error)
        except (sqlite3.Error, OSError):
            return _failure(AuthError(503, "AUTH_UNAVAILABLE"))


def clear_cookie(response, secure):
    response.delete_cookie(
        COOKIE, path="/", secure=secure, httponly=True, samesite="strict"
    )


@router.post("/login")
def login(body: Login, request: Request, response: Response):
    service = request.state.auth
    principal, value = service.login(
        body.username, body.password, request.cookies.get(COOKIE), request.client.host
    )
    response.set_cookie(
        COOKIE,
        value,
        path="/",
        httponly=True,
        secure=service.secure or request.url.scheme == "https",
        samesite="strict",
        max_age=service.absolute // 1000,
    )
    return principal.public()


@router.get("/me")
def me():
    return current().public()


@router.post("/logout", status_code=204)
def logout(request: Request):
    repo = request.state.auth.repo
    repo.logout(current())
    response = Response(status_code=204)
    clear_cookie(response, request.state.auth.secure or request.url.scheme == "https")
    return response
