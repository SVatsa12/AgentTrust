import asyncio
import importlib
import socket
from pathlib import Path

import httpx
import pytest

from scripts.start_demo import check_port
from server.app import web
from server.app.config import Settings
from server.app.main import create_app
from server.app import operator_session


def test_dashboard_same_origin_without_dev_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    build = tmp_path / "dist"
    assets = build / "assets"
    assets.mkdir(parents=True)
    (build / "index.html").write_text("<title>AgentTrust</title>", encoding="utf-8")
    (assets / "entry.js").write_text("export {}", encoding="utf-8")
    monkeypatch.setattr(web, "BUILD", build)
    config = Settings(runtime_dir=tmp_path / "runtime", serve_dashboard=True)
    app = create_app(config)

    async def exercise() -> None:
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            assert "AgentTrust" in (await client.get("/")).raise_for_status().text
            assert (await client.get("/assets/entry.js")).raise_for_status().text == "export {}"
            assert (await client.get("/api/health")).is_success
            assert (await client.get("/api/admin/dashboard")).status_code == 401
            headers = {"Authorization": "Bearer " + config.operator_token.get_secret_value()}
            assert (await client.get("/api/admin/dashboard", headers=headers)).is_success
            evidence = (await client.get("/api/admin/dashboard/defense-evidence", headers=headers)).raise_for_status()
            assert evidence.json()["kind"] == "isolated_defensive_regression"
            assert {row["name"] for row in evidence.json()["scenarios"]} == {
                "Impersonation", "Fake reviews", "Bad work",
            }

    asyncio.run(exercise())


@pytest.mark.parametrize("listening", [False, True])
def test_port_conflict_has_clear_error(listening: bool) -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        if listening:
            listener.listen()
        with pytest.raises(RuntimeError, match="already in use"):
            check_port("127.0.0.1", listener.getsockname()[1])


def test_local_operator_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    origin = "http://127.0.0.1:8000"
    launcher_headers = {"X-AgentTrust-Launcher": "synthetic-launcher-test-key"}
    local = operator_session.LocalOperator(origin, launcher_headers["X-AgentTrust-Launcher"], dashboard=True)
    app = create_app(Settings(runtime_dir=tmp_path), local_operator=local)
    now = 0.0
    monkeypatch.setattr(operator_session, "monotonic", lambda: now)

    async def exercise() -> None:
        # The HTTPS transport lets HTTPX deliver Secure cookies. Chromium also delivers them on loopback HTTP.
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=origin.replace("http:", "https:"),
        ) as client:
            issue = "/operator/bootstrap/issue"
            exchange = "/operator/bootstrap/exchange"
            stop = "/admin/network/stop"
            browser = {"Origin": origin}
            reason = {"reason": "Operator session regression test"}
            assert (await client.post(stop, json=reason)).status_code == 401
            assert (await client.post(issue)).status_code == 403
            assert (await client.post(issue, headers=launcher_headers | browser)).status_code == 403

            async def issue_code() -> dict[str, str]:
                return (await client.post(issue, headers=launcher_headers)).raise_for_status().json()

            expired = await issue_code()
            nonlocal now
            now += operator_session.BOOTSTRAP_SECONDS
            assert (await client.post(exchange, json=expired, headers=browser)).status_code == 401
            code = await issue_code()
            assert (await client.post(exchange, json=code)).status_code == 403
            results = await asyncio.gather(*(client.post(exchange, json=code, headers=browser) for _ in range(2)))
            assert sorted(result.status_code for result in results) == [200, 401]
            accepted = next(result for result in results if result.is_success)
            cookie = accepted.headers["set-cookie"]
            assert all(flag in cookie for flag in ("HttpOnly", "SameSite=strict", "Secure", "Path=/api"))
            # The unified dashboard adds the /api prefix. Forward the cookie explicitly here.
            auth = {"Cookie": cookie.split(";", 1)[0]}
            session = (await client.get("/operator/session", headers=auth)).raise_for_status().json()
            csrf = {"X-AgentTrust-CSRF": session["csrf"]}
            assert (await client.get("/admin/dashboard", headers=auth)).is_success
            assert (await client.post(stop, json=reason, headers=auth | browser)).status_code == 403
            assert (await client.post(stop, json=reason, headers=auth | csrf | {"Origin": "http://127.0.0.1:5173"})).status_code == 403
            operator = auth | csrf | browser
            assert (await client.post(stop, json=reason, headers=operator)).is_success
            assert (await client.post("/admin/network/resume", json=reason, headers=operator)).is_success
            assert (await client.post("/operator/logout", headers=auth | browser)).status_code == 403
            assert (await client.post("/operator/logout", headers=operator)).status_code == 204
            assert (await client.get("/admin/dashboard", headers=auth)).status_code == 401

            accepted = (await client.post(exchange, json=await issue_code(), headers=browser)).raise_for_status()
            now += operator_session.SESSION_SECONDS
            assert (await client.get("/operator/session", headers={"Cookie": accepted.headers["set-cookie"].split(";", 1)[0]})).status_code == 401

    asyncio.run(exercise())


def test_copy_token_keeps_credentials_out_of_child_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    launcher = importlib.import_module("scripts.start_demo")
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    monkeypatch.setenv("OPERATOR_TOKEN", "synthetic-test-value")
    monkeypatch.setenv("JWT_SECRET", "synthetic-test-secret")
    commands = []

    def clipboard(command: list[str], **options: object) -> None:
        commands.append(command)
        assert options["input"] == b"synthetic-test-value"
        assert "OPERATOR_TOKEN" not in options["env"]
        assert "JWT_SECRET" not in options["env"]

    monkeypatch.setattr(launcher.subprocess, "run", clipboard)
    launcher.copy_operator_token("synthetic-test-value")
    assert commands == [["clip.exe"]]
