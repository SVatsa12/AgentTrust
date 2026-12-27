from pathlib import Path

import httpx
import pytest

from sdk.client import APIError, AgentClient
from sdk.crypto import load_key


@pytest.mark.parametrize("retry_status", [200, 401])
def test_sdk_refreshes_at_most_once(tmp_path: Path, retry_status: int) -> None:
    client = AgentClient("http://localhost", load_key(tmp_path))
    client.token = "expired"
    paths: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        paths.append(path)
        if path == "/auth/challenge":
            return httpx.Response(200, json={"challenge_id": "challenge", "nonce": "a"*64})
        if path == "/auth/verify":
            return httpx.Response(200, json={"access_token": "fresh"})
        if request.headers["Authorization"] == "Bearer expired":
            return httpx.Response(401)
        assert request.headers["Authorization"] == "Bearer fresh"
        return httpx.Response(retry_status, json={"status": "running", "agent_status": "active"})

    client.http.close()
    with httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(respond)) as http:
        client.http = http
        if retry_status == 401:
            with pytest.raises(APIError, match="HTTP 401"):
                client.control()
        else:
            assert client.control()["status"] == "running"
    assert paths == ["/agents/me/control", "/auth/challenge", "/auth/verify", "/agents/me/control"]
