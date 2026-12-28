"""Regression tests for operator username/password authentication, sessions, rate limits, and isolation."""
import asyncio
from pathlib import Path
from time import sleep

import httpx
import pytest

from server.app.config import Settings
from server.app.main import create_app
from server.app.operator_session import LocalOperator, hash_password, verify_password


def test_password_hashing_and_verification() -> None:
    encoded = hash_password("correct-horse-battery")
    assert encoded.startswith("$argon2id$")
    assert verify_password("correct-horse-battery", encoded)
    assert not verify_password("wrong-password", encoded)
    assert not verify_password("correct-horse-battery", "pbkdf2_sha256$1000$bad$hash")
    assert not verify_password("correct-horse-battery", "invalid-format")


def test_operator_password_login_session_logout_expiry_and_rate_limit(tmp_path: Path) -> None:
    pw_hash = hash_password("s3cur3-op-pass!")
    config = Settings(
        runtime_dir=tmp_path,
        operator_username="admin-op",
        operator_password_hash=pw_hash,
        operator_login_per_minute=4,
        operator_session_seconds=2,
    )
    app = create_app(config)
    browser = {"Origin": "http://127.0.0.1:8000", "Host": "127.0.0.1:8000"}

    async def exercise() -> None:
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://127.0.0.1:8000",
        ) as client:
            # 1. Unauthenticated user cannot access protected APIs
            assert (await client.get("/admin/dashboard")).status_code == 401
            assert (await client.get("/operator/session")).status_code == 401
            assert (await client.post("/runs", json={"case_id": "case-a", "dataset_version": "v1"})).status_code == 401

            # 2. Wrong username or password rejected with 401
            bad_user = await client.post("/operator/login", headers=browser,
                                         json={"username": "wrong", "password": "s3cur3-op-pass!"})
            assert bad_user.status_code == 401
            bad_pass = await client.post("/operator/login", headers=browser,
                                         json={"username": "admin-op", "password": "wrong"})
            assert bad_pass.status_code == 401

            # 3. Valid credentials grant HttpOnly cookie + CSRF token
            ok = await client.post("/operator/login", headers=browser,
                                   json={"username": "admin-op", "password": "s3cur3-op-pass!"})
            assert ok.status_code == 200
            csrf = ok.json()["csrf"]
            cookie = ok.headers["set-cookie"].split(";", 1)[0]
            assert "httponly" in ok.headers["set-cookie"].lower()

            # Protected GET and POST (with CSRF) succeed; POST without CSRF fails 403
            assert (await client.get("/admin/dashboard", headers={"Cookie": cookie})).status_code == 200
            stale = await client.post("/runs", headers=browser | {"Cookie": cookie, "X-AgentTrust-CSRF": "stale"},
                                      json={"case_id": "case-a", "dataset_version": "v1"})
            assert stale.status_code == 403
            assert stale.json()["code"] == "OPERATOR_CSRF"
            wrong_origin = await client.post(
                "/runs", headers=browser | {"Origin": "http://localhost:8000", "Cookie": cookie,
                                           "X-AgentTrust-CSRF": csrf},
                json={"case_id": "case-a", "dataset_version": "v1"},
            )
            assert wrong_origin.status_code == 403
            assert wrong_origin.json()["code"] == "OPERATOR_ORIGIN"
            created = await client.post("/runs", headers=browser | {"Cookie": cookie, "X-AgentTrust-CSRF": csrf},
                                        json={"case_id": "case-a", "dataset_version": "v1"})
            assert created.status_code == 201

            # 4. Logout revokes session
            assert (await client.post("/operator/logout",
                                      headers=browser | {"Cookie": cookie, "X-AgentTrust-CSRF": csrf})).status_code == 204
            assert (await client.get("/admin/dashboard", headers={"Cookie": cookie})).status_code == 401
            assert (await client.get("/operator/session", headers={"Cookie": cookie})).status_code == 401

            # 5. Recovery-token authentication still works
            bearer = {"Authorization": f"Bearer {config.operator_token.get_secret_value()}"}
            assert (await client.get("/admin/dashboard", headers=bearer)).status_code == 200

            # 6. Rate limiting triggers on 5th login attempt (limit = 4)
            ok2 = await client.post("/operator/login", headers=browser,
                                    json={"username": "admin-op", "password": "s3cur3-op-pass!"})
            assert ok2.status_code == 200
            cookie2 = ok2.headers["set-cookie"].split(";", 1)[0]
            limited = await client.post("/operator/login", headers=browser,
                                        json={"username": "admin-op", "password": "wrong"})
            assert limited.status_code == 429

            # 7. Session expiration works
            sleep(2.1)
            assert (await client.get("/operator/session", headers={"Cookie": cookie2})).status_code == 401
            assert (await client.get("/admin/dashboard", headers={"Cookie": cookie2})).status_code == 401

    asyncio.run(exercise())


def test_operator_login_rejected_when_no_password_configured(tmp_path: Path) -> None:
    config = Settings(runtime_dir=tmp_path)
    app = create_app(config)
    browser = {"Origin": "http://127.0.0.1:8000", "Host": "127.0.0.1:8000"}

    async def exercise() -> None:
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://127.0.0.1:8000",
        ) as client:
            res = await client.post("/operator/login", headers=browser,
                                    json={"username": "operator", "password": "any-password"})
            assert res.status_code == 401

    asyncio.run(exercise())


@pytest.mark.parametrize("shared_demo", [False, True])
def test_user_registration_argon2id_rbac_and_workflow_isolation(tmp_path: Path, shared_demo: bool) -> None:
    admin_hash = hash_password("Admin!Pass123")
    config = Settings(
        runtime_dir=tmp_path,
        admin_email="admin@agenttrust.local",
        admin_password_hash=admin_hash,
        operator_login_per_minute=20,
        operator_session_seconds=60,
        local_demo_access=shared_demo,
    )
    origin = "http://127.0.0.1:8000"
    app = create_app(config, local_operator=LocalOperator(origin, "test-launcher", dashboard=True))
    browser = {"Origin": origin, "Host": "127.0.0.1:8000"}

    async def exercise() -> None:
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
            base_url="http://127.0.0.1:8000",
        ) as client:
            from server.app import models as m
            from sqlalchemy import select

            # 1. Self-assigning admin role in registration must be rejected (422)
            assert (await client.post("/operator/register", headers=browser, json={
                "full_name": "Mallory", "email": "mallory@example.com",
                "password": "Strong!Password1", "role": "admin",
            })).status_code == 422

            # 2. Weak password and invalid email rejected (422)
            assert (await client.post("/operator/register", headers=browser, json={
                "full_name": "Alice", "email": "not-an-email", "password": "Strong!Password1",
            })).status_code == 422
            assert (await client.post("/operator/register", headers=browser, json={
                "full_name": "Alice", "email": "alice@example.com", "password": "weak",
            })).status_code == 422

            # 3. Valid registration creates normalized user with Argon2id hash and role=user
            reg_a = await client.post("/operator/register", headers=browser, json={
                "full_name": "Alice Researcher", "email": "  Alice@Example.COM ", "password": "Strong!Password1",
            })
            assert reg_a.status_code == 201
            alice_csrf = reg_a.json()["csrf"]
            alice_user = reg_a.json()["user"]
            assert alice_user["email"] == "alice@example.com"
            assert alice_user["role"] == "user"
            assert alice_user["can_control_demo"] is shared_demo
            alice_cookie = reg_a.headers["set-cookie"].split(";", 1)[0]

            with app.state.database.transaction() as session:
                db_user = session.scalar(select(m.User).where(m.User.email == "alice@example.com"))
                assert db_user is not None
                assert db_user.password_hash.startswith("$argon2id$")
                assert db_user.password_hash != "Strong!Password1"

            # 4. Duplicate registration rejected (409)
            assert (await client.post("/operator/register", headers=browser, json={
                "full_name": "Alice Clone", "email": "alice@example.com", "password": "Strong!Password1",
            })).status_code == 409

            # 5. Register second user Bob
            reg_b = await client.post("/operator/register", headers=browser, json={
                "full_name": "Bob Analyst", "email": "bob@example.com", "password": "Strong!Password2",
            })
            assert reg_b.status_code == 201
            bob_csrf = reg_b.json()["csrf"]
            bob_cookie = reg_b.headers["set-cookie"].split(";", 1)[0]

            # Enroll one active Planner so created runs stay in 'running' state
            from sdk.crypto import load_key, sign
            from server.app.identity import POLICIES
            from server.app.schemas import Role
            adm_bearer = {"Authorization": f"Bearer {config.operator_token.get_secret_value()}"}
            owner = (await client.post("/admin/owners", headers=adm_bearer, json={"display_name": "Owner A"})).json()
            caps, perms = POLICIES[Role.PLANNER]
            ticket = (await client.post("/admin/enrollments", headers=adm_bearer, json={
                "owner_id": owner["id"], "name": "Planner", "role": "planner",
                "capabilities": caps, "permissions": perms,
            })).json()
            key = load_key(tmp_path / "planner")
            pub = key.public_key().public_bytes_raw().hex()
            reg_p = (await client.post("/agents/register", json={
                "name": "Planner", "ticket_id": ticket["ticket_id"], "ticket": ticket["ticket"],
                "public_key": pub, "signature": sign(key, "enroll", ticket["ticket_id"], pub, "Planner"),
            })).json()
            ch = (await client.post("/auth/challenge", json={"agent_id": reg_p["agent_id"]})).json()
            p_tok = (await client.post("/auth/verify", json={
                "agent_id": reg_p["agent_id"], "challenge_id": ch["challenge_id"], "nonce": ch["nonce"],
                "signature": sign(key, "auth", reg_p["agent_id"], ch["challenge_id"], ch["nonce"]),
            })).json()["access_token"]
            (await client.post("/agents/heartbeat", headers={"Authorization": f"Bearer {p_tok}"})).raise_for_status()

            # 6. Registered users can read dashboard/events and start workflows
            assert (await client.get("/admin/dashboard", headers={"Cookie": alice_cookie})).status_code == 200
            assert (await client.get("/events", headers={"Cookie": alice_cookie})).status_code == 200
            run_a = (await client.post("/runs", headers=browser | {"Cookie": alice_cookie, "X-AgentTrust-CSRF": alice_csrf},
                                       json={"case_id": "case-a", "dataset_version": "v1"})).raise_for_status().json()

            alice = browser | {"Cookie": alice_cookie, "X-AgentTrust-CSRF": alice_csrf}
            bob = browser | {"Cookie": bob_cookie, "X-AgentTrust-CSRF": bob_csrf}
            assert bob_csrf != alice_csrf
            assert (await client.post("/admin/network/stop", headers=browser | {"Cookie": alice_cookie},
                                      json={"reason": "missing CSRF"})).status_code == 403
            assert (await client.post("/admin/owners", headers=alice,
                                      json={"display_name": "Reserved provisioning"})).status_code == 403
            assert (await client.post("/agents/heartbeat", headers=alice)).status_code == 401

            # Cross-account cancellation is shared only in trusted demo mode.
            assert (await client.post(
                f"/admin/runs/{run_a['id']}/cancel",
                headers=bob,
                json={"reason": "cross-user cancel"},
            )).status_code == (200 if shared_demo else 403)

            # 9. Alice CAN cancel her own workflow (200)
            assert (await client.post(
                f"/admin/runs/{run_a['id']}/cancel",
                headers=browser | {"Cookie": alice_cookie, "X-AgentTrust-CSRF": alice_csrf},
                json={"reason": "owner cancel"},
            )).status_code == 200
            for principal in (alice, bob):
                for path in (
                    f"/admin/agents/{reg_p['agent_id']}/suspend",
                    f"/admin/agents/{reg_p['agent_id']}/restore",
                    "/admin/network/stop",
                    "/admin/network/resume",
                ):
                    response = await client.post(path, headers=principal, json={"reason": "Demo controls"})
                    assert response.status_code == (200 if shared_demo else 403)
            assert (await client.post("/runs", headers=browser, json={
                "case_id": "case-a", "dataset_version": "v1",
            })).status_code == 401
            (await client.post("/agents/heartbeat", headers={"Authorization": f"Bearer {p_tok}"})).raise_for_status()

            # 10. Seeded admin can log in and exercise admin controls + cancel any user's workflow
            run_b = (await client.post("/runs", headers=browser | {"Cookie": bob_cookie, "X-AgentTrust-CSRF": bob_csrf},
                                       json={"case_id": "case-b", "dataset_version": "v1"})).raise_for_status().json()
            adm = await client.post("/operator/login", headers=browser,
                                    json={"username": "admin@agenttrust.local", "password": "Admin!Pass123"})
            assert adm.status_code == 200
            assert adm.json()["user"]["role"] == "admin"
            adm_csrf = adm.json()["csrf"]
            adm_cookie = adm.headers["set-cookie"].split(";", 1)[0]
            assert (await client.post(
                f"/admin/runs/{run_b['id']}/cancel",
                headers=browser | {"Cookie": adm_cookie, "X-AgentTrust-CSRF": adm_csrf},
                json={"reason": "admin cancel"},
            )).status_code == 200
            assert (await client.post(
                "/admin/network/stop",
                headers=browser | {"Cookie": adm_cookie, "X-AgentTrust-CSRF": adm_csrf},
                json={"reason": "admin stop"},
            )).status_code == 200

    asyncio.run(exercise())


def test_shared_demo_requires_trusted_loopback_launcher() -> None:
    local = LocalOperator("http://127.0.0.1:8000", "test-launcher", dashboard=True)
    with pytest.raises(ValueError, match="trusted loopback"):
        create_app(Settings(local_demo_access=True))
    with pytest.raises(ValueError, match="trusted loopback"):
        create_app(Settings(local_demo_access=True, environment="production"), local_operator=local)
    with pytest.raises(ValueError, match="trusted loopback"):
        create_app(Settings(local_demo_access=True, host="0.0.0.0"), local_operator=local)


def test_recovery_token_exchanges_for_revocable_session(tmp_path: Path) -> None:
    origin = "http://127.0.0.1:8000"
    config = Settings(runtime_dir=tmp_path, operator_login_per_minute=2)
    app = create_app(config)
    token = config.operator_token.get_secret_value()
    browser = {"Origin": origin}

    async def exercise() -> None:
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=origin,
        ) as client:
            assert (await client.post("/operator/recovery", json={"token": token})).status_code == 403
            assert (await client.post("/operator/recovery", headers=browser,
                                      json={"token": "incorrect"})).status_code == 401
            response = (await client.post("/operator/recovery", headers=browser,
                                          json={"token": token})).raise_for_status()
            assert token not in response.text
            assert "HttpOnly" in response.headers["set-cookie"]
            cookie = {"Cookie": response.headers["set-cookie"].split(";", 1)[0]}
            assert (await client.get("/admin/dashboard", headers=cookie)).status_code == 200
            csrf = {"X-AgentTrust-CSRF": response.json()["csrf"]}
            assert (await client.post("/operator/logout", headers=cookie | browser | csrf)).status_code == 204
            assert (await client.get("/admin/dashboard", headers=cookie)).status_code == 401
            assert (await client.post("/operator/recovery", headers=browser,
                                      json={"token": token})).status_code == 429

    asyncio.run(exercise())
