"""Loopback operator and registered-user sessions. Agent bearer authentication is separate."""
from base64 import b64decode
from dataclasses import dataclass
from datetime import timedelta
from hashlib import pbkdf2_hmac, sha256
import re
from secrets import compare_digest, token_urlsafe
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from . import models as m
from .schemas import EventType, UserRole
from .security import HumanPrincipal, audit, database

BOOTSTRAP_SECONDS = 60
SESSION_SECONDS = 4 * 60 * 60
MAX_SESSIONS = 16
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ARGON2 = PasswordHasher(type=Type.ID)
router = APIRouter(prefix="/operator", include_in_schema=False)


class OperatorRequestDenied(HTTPException):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(403, message)
        self.code = code


def digest(value: str) -> bytes:
    return sha256(value.encode()).digest()


def digest_hex(value: str) -> str:
    return sha256(value.encode()).hexdigest()


def normalize_email(raw: str) -> str:
    email = raw.strip().lower()
    if not email or len(email) > 254 or any(c in email for c in "\r\n\t") or not EMAIL_RE.match(email):
        raise HTTPException(422, "Invalid email address")
    return email


def validate_password_strength(password: str) -> None:
    if len(password) < 10 or len(password) > 128:
        raise HTTPException(422, "Password must be 10–128 characters")
    if not (any(c.islower() for c in password) and any(c.isupper() for c in password)
            and any(c.isdigit() for c in password) and any(not c.isalnum() for c in password)):
        raise HTTPException(422, "Password must include uppercase, lowercase, number, and symbol")


def hash_password(password: str) -> str:
    return ARGON2.hash(password)


def verify_password(password: str, encoded: str) -> bool:
    if encoded.startswith("$argon2id$"):
        try:
            return ARGON2.verify(encoded, password)
        except (VerifyMismatchError, InvalidHashError):
            return False
    try:
        scheme, raw_iters, raw_salt, raw_hash = encoded.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(raw_iters)
        if iterations < 100_000:
            return False
        salt = b64decode(raw_salt.encode("ascii"), validate=True)
        expected = b64decode(raw_hash.encode("ascii"), validate=True)
    except (ValueError, TypeError):
        return False
    actual = pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return compare_digest(actual, expected)


DUMMY_PASSWORD_HASH = hash_password("Dummy!TimingEqualization123")


@dataclass(frozen=True)
class Session:
    csrf: str
    expires: float


class UserView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str | None = None
    email: str | None = None
    full_name: str
    role: UserRole
    can_control_demo: bool


OPERATOR_VIEW = UserView(full_name="Operator", role=UserRole.ADMIN, can_control_demo=True)


def account_identity(user: m.User, request: Request) -> tuple[HumanPrincipal, UserView]:
    principal = HumanPrincipal(
        role=user.role, user_id=user.id, local_demo_access=request.app.state.settings.local_demo_access,
    )
    return principal, UserView(
        id=user.id, email=user.email, full_name=user.full_name, role=user.role,
        can_control_demo=principal.can_control_demo,
    )


class LocalOperator:
    """Manages loopback browser-based operator and registered-user sessions."""

    def __init__(self, origin: str, launcher_key: str | None, *, dashboard: bool,
                 session_seconds: int = SESSION_SECONDS) -> None:
        url = urlsplit(origin)
        if url.scheme != "http" or url.hostname != "127.0.0.1" or url.port is None or origin != f"http://127.0.0.1:{url.port}":
            raise ValueError("Operator browser authentication requires a loopback demo origin")
        self.origin = origin
        self.host = url.netloc
        self.cookie = f"agenttrust_operator_{url.port}"
        self.launcher = digest(launcher_key) if launcher_key is not None else None
        self.dashboard = dashboard
        self.session_seconds = session_seconds
        self.lock = Lock()
        self.bootstrap: tuple[bytes, float] | None = None
        self.sessions: dict[bytes, Session] = {}

    def require_local(self, request: Request) -> None:
        if (not request.client or request.client.host != "127.0.0.1"
                or request.headers.getlist("host") != [self.host]):
            raise OperatorRequestDenied("OPERATOR_ORIGIN", f"Open the dashboard at {self.origin}")

    def require_launcher(self, request: Request) -> None:
        self.require_local(request)
        if (self.launcher is None or request.headers.get("origin") is not None
                or not compare_digest(self.launcher, digest(request.headers.get("x-agenttrust-launcher", "")))):
            raise HTTPException(403, "Launcher authentication required")

    def require_browser(self, request: Request, *, unsafe: bool) -> None:
        self.require_local(request)
        origins = request.headers.getlist("origin")
        fetch_site = request.headers.get("sec-fetch-site")
        if (origins not in ([], [self.origin]) or (unsafe and origins != [self.origin])
                or fetch_site not in (None, "same-origin", "none")):
            raise OperatorRequestDenied("OPERATOR_ORIGIN", f"Open the dashboard at {self.origin}")

    def issue(self) -> str:
        code = token_urlsafe(32)
        with self.lock:
            self.bootstrap = (digest(code), monotonic() + BOOTSTRAP_SECONDS)
        return code

    def _new_session_locked(self, now: float) -> tuple[str, Session]:
        session_id = token_urlsafe(32)
        self.sessions = {key: value for key, value in self.sessions.items() if value.expires > now}
        if len(self.sessions) >= MAX_SESSIONS:
            del self.sessions[next(iter(self.sessions))]
        session = Session(token_urlsafe(32), now + self.session_seconds)
        self.sessions[digest(session_id)] = session
        return session_id, session

    def create_session(self) -> tuple[str, Session]:
        with self.lock:
            return self._new_session_locked(monotonic())

    def exchange(self, code: str) -> tuple[str, Session]:
        with self.lock:
            now = monotonic()
            pending = self.bootstrap
            if pending is None or pending[1] <= now or not compare_digest(pending[0], digest(code)):
                raise HTTPException(401, "Bootstrap credential expired or invalid")
            self.bootstrap = None
            return self._new_session_locked(now)

    def _auth_memory(self, key: str, request: Request, *, unsafe: bool, revoke: bool) -> Session | None:
        with self.lock:
            hashed = digest(key)
            record = self.sessions.get(hashed)
            if record is None or record.expires <= monotonic():
                self.sessions.pop(hashed, None)
                return None
            if unsafe and not compare_digest(record.csrf.encode(), request.headers.get("x-agenttrust-csrf", "").encode()):
                raise OperatorRequestDenied("OPERATOR_CSRF", "Refresh the dashboard and try again")
            if revoke:
                del self.sessions[hashed]
            return record

    def _auth_db(self, key: str, request: Request, *, unsafe: bool, revoke: bool) -> tuple[str, HumanPrincipal, UserView] | None:
        token_hash = digest_hex(key)
        now = m.utc_now()
        with database(request).transaction(write=revoke) as session:
            row = session.get(m.UserSession, token_hash)
            if row is None or row.expires_at <= now:
                if row is not None and revoke:
                    session.delete(row)
                return None
            user = session.get(m.User, row.user_id)
            if user is None or user.status != "active":
                return None
            if unsafe and not compare_digest(row.csrf.encode(), request.headers.get("x-agenttrust-csrf", "").encode()):
                raise OperatorRequestDenied("OPERATOR_CSRF", "Refresh the dashboard and try again")
            csrf = row.csrf
            principal, view = account_identity(user, request)
            if revoke:
                session.delete(row)
            return csrf, principal, view

    def authenticate_details(self, request: Request, *, revoke: bool = False) -> tuple[str, HumanPrincipal, UserView] | None:
        key = request.cookies.get(self.cookie)
        if not self.dashboard or not key or len(key) != 43:
            return None
        unsafe = request.method not in {"GET", "HEAD", "OPTIONS"}
        self.require_browser(request, unsafe=unsafe)
        mem = self._auth_memory(key, request, unsafe=unsafe, revoke=revoke)
        if mem is not None:
            return mem.csrf, HumanPrincipal(role=UserRole.ADMIN, user_id=None), OPERATOR_VIEW
        return self._auth_db(key, request, unsafe=unsafe, revoke=revoke)

    def authenticate_principal(self, request: Request) -> HumanPrincipal | None:
        details = self.authenticate_details(request)
        return details[1] if details is not None else None

    def authenticate(self, request: Request, *, revoke: bool = False) -> Session | None:
        details = self.authenticate_details(request, revoke=revoke)
        return Session(csrf=details[0], expires=0.0) if details is not None else None


class BootstrapRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: SecretStr = Field(min_length=43, max_length=43)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=256)


class RecoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: SecretStr = Field(min_length=1)


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    full_name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=3, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=256)


def service(request: Request, *, dashboard: bool = True) -> LocalOperator:
    local = request.app.state.local_operator
    if local is None or (dashboard and not local.dashboard):
        raise HTTPException(404, "Local operator sessions unavailable")
    return local


def _issue_db_session(request: Request, local: LocalOperator, user: m.User) -> tuple[str, str]:
    session_id = token_urlsafe(32)
    csrf = token_urlsafe(32)
    now = m.utc_now()
    with database(request).transaction(write=True) as session:
        session.execute(delete(m.UserSession).where(m.UserSession.expires_at <= now))
        session.add(m.UserSession(
            token_hash=digest_hex(session_id),
            user_id=user.id,
            csrf=csrf,
            expires_at=now + timedelta(seconds=local.session_seconds),
        ))
    return session_id, csrf


def _set_session_cookie(response: Response, local: LocalOperator, session_id: str) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(local.cookie, session_id, max_age=local.session_seconds, path="/api",
                        secure=True, httponly=True, samesite="strict")


@router.get("/launcher-ready")
def launcher_ready(request: Request) -> dict[str, bool]:
    local = service(request, dashboard=False)
    local.require_launcher(request)
    return {"ready": True}


@router.post("/bootstrap/issue")
def issue_bootstrap(request: Request, response: Response) -> dict[str, str]:
    local = service(request)
    local.require_launcher(request)
    response.headers["Cache-Control"] = "no-store"
    return {"code": local.issue()}


@router.post("/bootstrap/exchange")
def exchange_bootstrap(body: BootstrapRequest, request: Request, response: Response) -> dict[str, object]:
    local = service(request)
    local.require_browser(request, unsafe=True)
    key, record = local.exchange(body.code.get_secret_value())
    _set_session_cookie(response, local, key)
    return {"csrf": record.csrf, "user": OPERATOR_VIEW}


@router.post("/recovery")
def recover_session(body: RecoveryRequest, request: Request, response: Response) -> dict[str, object]:
    local = service(request)
    local.require_browser(request, unsafe=True)
    config = request.app.state.settings
    if not request.app.state.login_limiter.allow(("recovery:" + local.host,), config.operator_login_per_minute):
        raise HTTPException(429, "Too many recovery attempts", headers={"Retry-After": "60"})
    if not compare_digest(body.token.get_secret_value().encode(), config.operator_token.get_secret_value().encode()):
        raise HTTPException(401, "Invalid recovery token")
    key, record = local.create_session()
    _set_session_cookie(response, local, key)
    return {"csrf": record.csrf, "user": OPERATOR_VIEW}


@router.post("/register", status_code=201)
def register_user(body: RegisterRequest, request: Request, response: Response) -> dict[str, object]:
    local = service(request)
    local.require_browser(request, unsafe=True)
    config = request.app.state.settings
    source = request.client.host if request.client else "unknown"
    if not request.app.state.login_limiter.allow(("register:" + source,), config.operator_login_per_minute):
        raise HTTPException(429, "Too many registration attempts", headers={"Retry-After": "60"})
    full_name = body.full_name.strip()
    if len(full_name) < 2 or any(c in full_name for c in "\r\n"):
        raise HTTPException(422, "Invalid full name")
    email = normalize_email(body.email)
    raw_password = body.password.get_secret_value()
    validate_password_strength(raw_password)
    pw_hash = hash_password(raw_password)
    try:
        with database(request).transaction(write=True) as session:
            existing = session.scalar(select(m.User).where(m.User.email == email))
            if existing is not None:
                raise HTTPException(409, "An account with this email already exists")
            user = m.User(email=email, full_name=full_name, password_hash=pw_hash, role=UserRole.USER)
            session.add(user)
            session.flush()
            audit(session, EventType.ENROLLMENT, "user_registered", "user", user.id)
    except IntegrityError:
        raise HTTPException(409, "An account with this email already exists") from None
    session_id, csrf = _issue_db_session(request, local, user)
    _set_session_cookie(response, local, session_id)
    return {"csrf": csrf, "user": account_identity(user, request)[1]}


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response) -> dict[str, object]:
    local = service(request)
    local.require_browser(request, unsafe=True)
    config = request.app.state.settings
    source = request.client.host if request.client else "unknown"
    if not request.app.state.login_limiter.allow(("login:" + source,), config.operator_login_per_minute):
        raise HTTPException(429, "Too many login attempts", headers={"Retry-After": "60"})

    identifier = body.username.strip()
    raw_password = body.password.get_secret_value()
    with database(request).transaction() as session:
        user = session.scalar(select(m.User).where(m.User.email == identifier.lower()))
    if user is not None:
        if user.status == "active" and verify_password(raw_password, user.password_hash):
            session_id, csrf = _issue_db_session(request, local, user)
            with database(request).transaction(write=True) as session:
                audit(session, EventType.AUTHENTICATION, "user_authenticated", "user", user.id)
            _set_session_cookie(response, local, session_id)
            return {"csrf": csrf, "user": account_identity(user, request)[1]}
        with database(request).transaction(write=True) as session:
            audit(session, EventType.DENIAL, "operator_login_failed", "unknown", None)
        raise HTTPException(401, "Invalid email or password")

    encoded = (config.operator_password_hash.get_secret_value() if config.operator_password_hash is not None
               else hash_password(config.operator_password.get_secret_value()) if config.operator_password is not None
               else None)
    user_ok = compare_digest(identifier.encode("utf-8"), config.operator_username.encode("utf-8"))
    password_ok = verify_password(raw_password, encoded or DUMMY_PASSWORD_HASH)
    if encoded is None or not user_ok or not password_ok:
        with database(request).transaction(write=True) as session:
            audit(session, EventType.DENIAL, "operator_login_failed", "unknown", None)
        raise HTTPException(401, "Invalid email or password")
    key, record = local.create_session()
    with database(request).transaction(write=True) as session:
        audit(session, EventType.AUTHENTICATION, "operator_authenticated", "operator", "operator")
    _set_session_cookie(response, local, key)
    return {"csrf": record.csrf, "user": OPERATOR_VIEW}


@router.get("/session")
def current_session(request: Request, response: Response) -> dict[str, object]:
    details = service(request).authenticate_details(request)
    if details is None:
        raise HTTPException(401, "Operator session required")
    response.headers["Cache-Control"] = "no-store"
    return {"csrf": details[0], "user": details[2].model_dump()}


@router.post("/logout", status_code=204)
def logout(request: Request) -> Response:
    local = service(request)
    if local.authenticate_details(request, revoke=True) is None:
        raise HTTPException(401, "Operator session required")
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.delete_cookie(local.cookie, path="/api", secure=True, httponly=True, samesite="strict")
    return response
