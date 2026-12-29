"""Argon2id passwords and opaque session issuance."""

import hashlib
import re
import secrets
from collections import defaultdict
from threading import Lock
from time import monotonic

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError

from .models import AuthError

COOKIE = "soc_session"
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128
_PASSWORD = PasswordHasher()
_DUMMY = _PASSWORD.hash(secrets.token_urlsafe(32))
_USERNAME = re.compile(r"[a-z0-9][a-z0-9_.-]{2,63}")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


def normalize_username(username):
    normalized = username.strip().lower()
    if not _USERNAME.fullmatch(normalized):
        raise AuthError(422, "INVALID_USERNAME")
    return normalized


def digest(token):
    return (
        hashlib.sha256(token.encode("ascii")).hexdigest()
        if token and _TOKEN.fullmatch(token)
        else None
    )


def password_hash(password):
    if not PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH:
        raise AuthError(422, "PASSWORD_LENGTH")
    return _PASSWORD.hash(password)


class LoginLimit:
    def __init__(self):
        self.attempts = defaultdict(int)
        self.window = 0
        self.lock = Lock()

    def take(self, username, source):
        window = int(monotonic()) // 300
        with self.lock:
            if window != self.window:
                self.window = window
                self.attempts.clear()
            user_key, source_key = ("user", username), ("source", source)
            if self.attempts[source_key] >= 40 or self.attempts[user_key] >= 8:
                raise AuthError(429, "LOGIN_RATE_LIMITED")
            self.attempts[user_key] += 1
            self.attempts[source_key] += 1


class AuthService:
    def __init__(self, repository, settings):
        self.repo = repository
        self.absolute = settings.auth_session_seconds * 1000
        self.idle = settings.auth_idle_seconds * 1000
        self.secure = settings.auth_secure_cookie
        self.limit = LoginLimit()

    def login(self, username, password, current_token, source):
        try:
            name = normalize_username(username)
        except AuthError:
            name = ""
        self.limit.take(name, source)
        user = self.repo.credentials(name)
        try:
            valid = _PASSWORD.verify(user[1] if user else _DUMMY, password)
        except VerificationError:
            valid = False
        if not valid or not user or not user[2]:
            raise AuthError(401, "INVALID_CREDENTIALS")
        token = secrets.token_urlsafe(32)
        principal = self.repo.start_session(
            user,
            digest(token),
            secrets.token_urlsafe(32),
            digest(current_token),
            self.absolute,
            self.idle,
        )
        return principal, token

    def authenticate(self, token, *, touch=True):
        session_id = digest(token)
        if session_id is None:
            raise AuthError(401, "SESSION_REQUIRED")
        return self.repo.session(session_id, self.idle, touch=touch)
