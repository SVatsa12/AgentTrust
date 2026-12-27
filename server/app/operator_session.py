"""One-process loopback operator sessions. Agent bearer authentication is separate."""
from dataclasses import dataclass
from hashlib import sha256
from secrets import compare_digest, token_urlsafe
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

BOOTSTRAP_SECONDS = 60
SESSION_SECONDS = 4 * 60 * 60
MAX_SESSIONS = 16
router = APIRouter(prefix="/operator", include_in_schema=False)


def digest(value: str) -> bytes:
    return sha256(value.encode()).digest()


@dataclass(frozen=True)
class Session:
    csrf: str
    expires: float


class LocalOperator:
    """Manages loopback browser-based operator sessions with bootstrap credentials.
    
    Security model:
    1. Launcher proves identity via X-AgentTrust-Launcher header containing launcher_key
    2. Launcher requests bootstrap code (43 chars, 60s TTL)
    3. Frontend receives code in URL fragment #bootstrap=...
    4. Frontend POSTs code to /operator/bootstrap/exchange (must be same-origin)
    5. Backend validates code, generates session, sets httponly cookie
    6. Frontend stores CSRF token, uses it for all mutations
    7. Session expires after 4 hours or manual logout
    """
    def __init__(self, origin: str, launcher_key: str, *, dashboard: bool) -> None:
        url = urlsplit(origin)
        if url.scheme != "http" or url.hostname != "127.0.0.1" or url.port is None or origin != f"http://127.0.0.1:{url.port}":
            raise ValueError("Operator browser authentication requires a loopback demo origin")
        self.origin = origin
        self.host = url.netloc
        self.cookie = f"agenttrust_operator_{url.port}"
        self.launcher = digest(launcher_key)
        self.dashboard = dashboard
        self.lock = Lock()
        self.bootstrap: tuple[bytes, float] | None = None
        self.sessions: dict[bytes, Session] = {}

    def require_local(self, request: Request) -> None:
        if (not request.client or request.client.host != "127.0.0.1"
                or request.headers.getlist("host") != [self.host]):
            raise HTTPException(403, "Loopback operator request required")

    def require_launcher(self, request: Request) -> None:
        self.require_local(request)
        if (request.headers.get("origin") is not None
                or not compare_digest(self.launcher, digest(request.headers.get("x-agenttrust-launcher", "")))):
            raise HTTPException(403, "Launcher authentication required")

    def require_browser(self, request: Request, *, unsafe: bool) -> None:
        self.require_local(request)
        origins = request.headers.getlist("origin")
        fetch_site = request.headers.get("sec-fetch-site")
        if (origins not in ([], [self.origin]) or (unsafe and origins != [self.origin])
                or fetch_site not in (None, "same-origin", "none")):
            raise HTTPException(403, "Same-origin operator request required")

    def issue(self) -> str:
        code = token_urlsafe(32)
        with self.lock:
            self.bootstrap = (digest(code), monotonic() + BOOTSTRAP_SECONDS)
        return code

    def exchange(self, code: str) -> tuple[str, Session]:
        session_id = token_urlsafe(32)
        with self.lock:
            now = monotonic()
            pending = self.bootstrap
            if pending is None or pending[1] <= now or not compare_digest(pending[0], digest(code)):
                raise HTTPException(401, "Bootstrap credential expired or invalid")
            self.bootstrap = None
            self.sessions = {key: value for key, value in self.sessions.items() if value.expires > now}
            if len(self.sessions) >= MAX_SESSIONS:
                del self.sessions[next(iter(self.sessions))]
            session = Session(token_urlsafe(32), now + SESSION_SECONDS)
            self.sessions[digest(session_id)] = session
        return session_id, session

    def authenticate(self, request: Request, *, revoke: bool = False) -> Session | None:
        key = request.cookies.get(self.cookie)
        if not self.dashboard or not key or len(key) != 43:
            return None
        unsafe = request.method not in {"GET", "HEAD", "OPTIONS"}
        self.require_browser(request, unsafe=unsafe)
        with self.lock:
            hashed = digest(key)
            record = self.sessions.get(hashed)
            if record is None or record.expires <= monotonic():
                self.sessions.pop(hashed, None)
                return None
            if unsafe and not compare_digest(record.csrf.encode(), request.headers.get("x-agenttrust-csrf", "").encode()):
                raise HTTPException(403, "Operator CSRF validation failed")
            if revoke:
                del self.sessions[hashed]
            return record


class BootstrapRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: SecretStr = Field(min_length=43, max_length=43)


def service(request: Request, *, dashboard: bool = True) -> LocalOperator:
    local = request.app.state.local_operator
    if local is None or (dashboard and not local.dashboard):
        raise HTTPException(404, "Local operator sessions unavailable")
    return local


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
def exchange_bootstrap(body: BootstrapRequest, request: Request, response: Response) -> dict[str, str]:
    local = service(request)
    local.require_browser(request, unsafe=True)
    key, record = local.exchange(body.code.get_secret_value())
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(local.cookie, key, max_age=SESSION_SECONDS, path="/api",
                        secure=True, httponly=True, samesite="strict")
    return {"csrf": record.csrf}


@router.get("/session")
def current_session(request: Request, response: Response) -> dict[str, str]:
    record = service(request).authenticate(request)
    if record is None:
        raise HTTPException(401, "Operator session required")
    response.headers["Cache-Control"] = "no-store"
    return {"csrf": record.csrf}


@router.post("/logout", status_code=204)
def logout(request: Request) -> Response:
    local = service(request)
    if local.authenticate(request, revoke=True) is None:
        raise HTTPException(401, "Operator session required")
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.delete_cookie(local.cookie, path="/api", secure=True, httponly=True, samesite="strict")
    return response
