from typing import Any
from threading import Event

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .crypto import fingerprint, sign


class APIError(RuntimeError):
    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__(f"AgentTrust request failed (HTTP {status})")


class InferenceCancelled(RuntimeError):
    pass


class StageExecutionFailed(RuntimeError):
    def __init__(self, reason: str, evidence: dict[str, Any]) -> None:
        super().__init__(reason)
        self.evidence = evidence


class AgentClient:
    def __init__(self, base_url: str, key: Ed25519PrivateKey) -> None:
        self.http = httpx.Client(base_url=base_url, timeout=5, trust_env=False)
        self.key = key
        self.public_key = key.public_key().public_bytes_raw()
        self.agent_id = fingerprint(self.public_key)
        self.token: str | None = None
        self.stopping = Event()

    def request(self, method: str, path: str, *, authenticated: bool = False,
                body: dict[str, Any] | None = None) -> Any:
        if authenticated and self.token is None:
            self.authenticate()
        headers = {"Authorization": f"Bearer {self.token}"} if authenticated else {}
        response = self.http.request(method, path, json=body, headers=headers)
        if response.status_code == 401 and authenticated:
            self.authenticate()
            response = self.http.request(method, path, json=body,
                                         headers={"Authorization": f"Bearer {self.token}"})
        if not response.is_success:
            raise APIError(response.status_code)
        return response.json()

    def register(self, name: str, ticket_id: str, ticket: str) -> dict[str, Any]:
        public = self.public_key.hex()
        return self.request("POST", "/agents/register", body={
            "name": name, "ticket_id": ticket_id, "ticket": ticket, "public_key": public,
            "signature": sign(self.key, "enroll", ticket_id, public, name),
        })

    def challenge(self) -> dict[str, Any]:
        return self.request("POST", "/auth/challenge", body={"agent_id": self.agent_id})

    def verify(self, challenge_id: str, nonce: str) -> dict[str, Any]:
        return self.request("POST", "/auth/verify", body={
            "agent_id": self.agent_id, "challenge_id": challenge_id, "nonce": nonce,
            "signature": sign(self.key, "auth", self.agent_id, challenge_id, nonce),
        })

    def authenticate(self) -> None:
        challenge = self.challenge()
        self.token = self.verify(challenge["challenge_id"], challenge["nonce"])["access_token"]

    def heartbeat(self) -> dict[str, Any]:
        return self.request("POST", "/agents/heartbeat", authenticated=True)

    def profile(self, agent_id: str | None = None) -> dict[str, Any]:
        return self.request("GET", f"/agents/{agent_id or self.agent_id}", authenticated=True)

    def inbox(self) -> list[dict[str, Any]]:
        return self.request("GET", "/agents/me/inbox", authenticated=True)

    def control(self) -> dict[str, Any]:
        return self.request("GET", "/agents/me/control", authenticated=True)

    def stage_current(self, stage: dict[str, Any]) -> bool:
        query = httpx.QueryParams({"stage_id": stage["id"], "version": stage["version"]})
        state = self.request("GET", f"/agents/me/control?{query}", authenticated=True)
        return state["stage_current"] is True

    def workflow(self, run_id: str) -> dict[str, Any]:
        return self.request("GET", f"/runs/{run_id}", authenticated=True)

    def discover(self, run_id: str, role: str) -> dict[str, Any]:
        if role not in {"research", "review"}:
            raise ValueError("Unsupported child role")
        return self.request("GET", f"/runs/{run_id}/discovery?role={role}", authenticated=True)

    def delegate(self, run_id: str, role: str) -> dict[str, Any]:
        return self.request("POST", f"/runs/{run_id}/delegate", authenticated=True, body={"role": role})

    def accept(self, stage: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", f"/stages/{stage['id']}/accept", authenticated=True,
                            body={"version": stage["version"]})

    def stage_input(self, stage_id: str) -> dict[str, Any]:
        return self.request("GET", f"/stages/{stage_id}/input", authenticated=True)

    def submit(self, stage: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", f"/stages/{stage['id']}/submit", authenticated=True,
                            body={"version": stage["version"], "idempotency_key": stage["id"],
                                  "payload": payload})

    def fail_stage(self, stage: dict[str, Any], reason: str, **evidence: Any) -> None:
        self.request("POST", f"/stages/{stage['id']}/failure", authenticated=True,
                     body={"version": stage["version"], "reason": reason, **evidence})

    def progress(self, stage_id: str, step: str, mode: str, **evidence: Any) -> None:
        self.request("POST", f"/stages/{stage_id}/progress", authenticated=True,
                     body={"step": step, "mode": mode, **evidence})
