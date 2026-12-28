from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from secrets import compare_digest
from threading import Lock
from time import monotonic
from typing import Annotated, Literal

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .config import Settings
from .db import Database
from .models import Agent, Event, NetworkState
from .schemas import EventType, Permission, UserRole


@dataclass(frozen=True)
class HumanPrincipal:
    role: UserRole
    user_id: str | None = None
    local_demo_access: bool = False

    @property
    def can_control_demo(self) -> bool:
        return self.role == UserRole.ADMIN or self.local_demo_access

bearer = HTTPBearer(auto_error=False)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


class RateLimiter:
    def __init__(self) -> None:
        self.buckets: OrderedDict[str, tuple[int, int]] = OrderedDict()
        self.lock = Lock()

    def allow(self, keys: tuple[str, ...], limit: int) -> bool:
        window = int(monotonic() // 60)
        with self.lock:
            while self.buckets and next(iter(self.buckets.values()))[0] < window:
                self.buckets.popitem(last=False)
            if len(self.buckets) + sum(key not in self.buckets for key in keys) > 8192:
                return False
            counts = [self.buckets.get(key, (window, 0))[1] for key in keys]
            if any(count >= limit for count in counts):
                return False
            for key, count in zip(keys, counts):
                self.buckets[key] = (window, count + 1)
            return True


def database(request: Request) -> Database:
    return request.app.state.database


def settings(request: Request) -> Settings:
    return request.app.state.settings


def audit(session: Session, kind: EventType, reason: str,
          actor_type: str = "unknown", actor_id: str | None = None) -> None:
    session.add(Event(kind=kind, actor_type=actor_type, actor_id=actor_id,
                      detail={"reason": reason}))


def deny(request: Request, reason: str, status: int = 401, actor_id: str | None = None) -> HTTPException:
    with database(request).transaction() as session:
        audit(session, EventType.DENIAL, reason, "agent" if actor_id else "unknown", actor_id)
    return HTTPException(status, reason, headers={"WWW-Authenticate": "Bearer"} if status == 401 else None)


def throttle(request: Request, _subject: str) -> None:
    source = request.client.host if request.client else "unknown"
    if not request.app.state.auth_limiter.allow(
        ("source:" + source,), settings(request).auth_per_minute,
    ):
        raise HTTPException(429, "Rate limit exceeded", headers={"Retry-After": "60"})


def operator_user(request: Request, credentials: Credentials) -> HumanPrincipal:
    secret = settings(request).operator_token.get_secret_value()
    if credentials and compare_digest(credentials.credentials.encode(), secret.encode()):
        return HumanPrincipal(role=UserRole.ADMIN, user_id=None)
    local = request.app.state.local_operator
    if not credentials and local is not None:
        auth = local.authenticate_principal(request)
        if auth is not None:
            return auth
    raise deny(request, "operator_auth_required")


def operator(request: Request, credentials: Credentials) -> Literal["operator"]:
    principal = operator_user(request, credentials)
    if principal.role != UserRole.ADMIN:
        raise deny(request, "admin_permission_required", status=403)
    return "operator"


def demo_controller(request: Request, credentials: Credentials) -> HumanPrincipal:
    principal = operator_user(request, credentials)
    if not principal.can_control_demo:
        raise deny(request, "operator_control_required", status=403)
    return principal


def issue_token(config: Settings, agent_id: str) -> tuple[str, datetime]:
    expiry = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=config.jwt_minutes)
    token = jwt.encode({"sub": agent_id, "iss": config.jwt_issuer, "aud": config.jwt_audience,
                        "exp": expiry, "actor": "agent"}, config.jwt_secret.get_secret_value(),
                       algorithm=config.jwt_algorithm)
    return token, expiry


def resolve(request: Request, credentials: Credentials, allow_operator: bool = False) -> str:
    config = settings(request)
    if credentials:
        token = credentials.credentials
        if allow_operator and compare_digest(token.encode(), config.operator_token.get_secret_value().encode()):
            return "operator"
        try:
            claims = jwt.decode(token, config.jwt_secret.get_secret_value(), algorithms=[config.jwt_algorithm],
                                issuer=config.jwt_issuer, audience=config.jwt_audience,
                                options={"require": ["sub", "exp", "iss", "aud", "actor"], "strict_aud": True})
            if claims["actor"] == "agent":
                return claims["sub"]
        except jwt.InvalidTokenError:
            pass
    elif allow_operator:
        local = request.app.state.local_operator
        if local is not None and local.authenticate_principal(request) is not None:
            return "operator"
    raise deny(request, "invalid_agent_token")


def authorized(session: Session, agent_id: str, *, control: bool = False,
               permission: Permission | None = None) -> Agent:
    agent = session.get(Agent, agent_id)
    if agent is None:
        raise HTTPException(401, "Unknown agent")
    if not control:
        network = session.get(NetworkState, 1)
        if agent.status != "active" or network is None or network.status != "running":
            raise HTTPException(403, "Agent or network unavailable")
    if permission is not None and permission not in agent.permissions:
        raise HTTPException(403, "Permission required")
    return agent


def agent_identity(request: Request, credentials: Credentials) -> str:
    return resolve(request, credentials)


def directory_identity(request: Request, credentials: Credentials) -> str:
    return resolve(request, credentials, allow_operator=True)
