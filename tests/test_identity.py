import asyncio
from datetime import timedelta
from pathlib import Path

import httpx
import jwt

from scripts.init_demo import ROLES
from sdk.crypto import fingerprint, load_key, sign
from server.app.config import Settings
from server.app.main import create_app
from server.app.models import Agent, Challenge, EnrollmentTicket, Event, NetworkState, utc_now
from sqlalchemy import select


def test_identity_lifecycle(tmp_path: Path) -> None:
    config = Settings(runtime_dir=tmp_path)
    app = create_app(config)
    operator = {"Authorization": f"Bearer {config.operator_token.get_secret_value()}"}

    async def exercise() -> None:
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            db = app.state.database
            assert (await client.get("/agents")).status_code == 401
            identities = []
            for name, owner_name, role in ROLES:
                from server.app.identity import POLICIES
                capabilities, permissions = POLICIES[role]
                owner_body = {"display_name": owner_name}
                owner = (await client.post("/admin/owners", headers=operator,
                                           json=owner_body)).raise_for_status().json()
                policy = dict(owner_id=owner["id"], name=name, role=role,
                              capabilities=capabilities, permissions=permissions)
                ticket = (await client.post("/admin/enrollments", headers=operator,
                                            json=policy)).raise_for_status().json()
                key = load_key(tmp_path / name)
                public = key.public_key().public_bytes_raw()
                assert load_key(tmp_path / name).public_key().public_bytes_raw() == public
                body = dict(name=name, ticket_id=ticket["ticket_id"], ticket=ticket["ticket"],
                            public_key=public.hex())
                body["signature"] = sign(key, "enroll", body["ticket_id"], public.hex(), name)
                for overrides, status in [({"ticket": "invalid"}, 401), ({"signature": "a"*128}, 401),
                                          ({"owner_id": "other"}, 422), ({"permissions": ["rate"]}, 422)]:
                    response = await client.post("/agents/register", json=body | overrides)
                    assert response.status_code == status
                with db.transaction() as session:
                    row = session.get(EnrollmentTicket, body["ticket_id"])
                    expiry = row.expires_at
                    row.expires_at = utc_now() - timedelta(seconds=1)
                    assert row.ticket_hash != ticket["ticket"]
                assert (await client.post("/agents/register", json=body)).status_code == 401
                with db.transaction() as session:
                    session.get(EnrollmentTicket, body["ticket_id"]).expires_at = expiry
                profile = (await client.post("/agents/register", json=body)).raise_for_status().json()
                assert profile["agent_id"] == profile["fingerprint"] == fingerprint(public)
                assert profile["owner_display_name"] == owner_name
                assert profile["trust_score"] == 50
                assert profile["capabilities"] == capabilities and profile["permissions"] == permissions
                assert not {"ticket", "public_key", "access_token"} & profile.keys()
                assert (await client.post("/agents/register", json=body)).status_code == 401
                duplicate = (await client.post("/admin/enrollments", headers=operator,
                                               json=policy | {"name": name + " Copy"})).raise_for_status().json()
                dup_body = body | {"name": name + " Copy", "ticket": duplicate["ticket"],
                                   "ticket_id": duplicate["ticket_id"],
                                   "signature": sign(key, "enroll", duplicate["ticket_id"], public.hex(), name + " Copy")}
                assert (await client.post("/agents/register", json=dup_body)).status_code == 409
                identities.append((profile["agent_id"], key))

            for index, (agent_id, key) in enumerate(identities):
                async def proof() -> dict[str, str]:
                    result = (await client.post("/auth/challenge", json={"agent_id": agent_id})).raise_for_status().json()
                    fields = (agent_id, result["challenge_id"], result["nonce"])
                    return dict(zip(("agent_id", "challenge_id", "nonce"), fields)) | {
                        "signature": sign(key, "auth", *fields)}

                body = await proof()
                foreign = identities[(index + 1) % 3][1]
                wrong = sign(foreign, "auth", agent_id, body["challenge_id"], body["nonce"])
                wrong_key = await client.post("/auth/verify", json=body | {"signature": wrong})
                assert wrong_key.status_code == 401
                assert "access_token" not in wrong_key.json()
                assert (await client.post("/auth/verify", json=body | {"nonce": "0"*64})).status_code == 401
                responses = await asyncio.gather(*(client.post("/auth/verify", json=body) for _ in range(2)))
                assert sorted(r.status_code for r in responses) == [200, 401]
                token = next(r.json()["access_token"] for r in responses if r.is_success)
                headers = {"Authorization": "Bearer " + token}
                replay = await client.post("/auth/verify", json=body)
                assert replay.status_code == 401
                assert "access_token" not in replay.json()
                expired = await proof()
                with db.transaction() as session:
                    session.get(Challenge, expired["challenge_id"]).expires_at = utc_now()
                assert (await client.post("/auth/verify", json=expired)).status_code == 401
                claims = jwt.decode(token, options={"verify_signature": False})
                for bad in ({"exp": 1}, {"iss": "foreign"}, {"aud": "foreign"}):
                    invalid = jwt.encode(claims | bad, config.jwt_secret.get_secret_value(), algorithm="HS256")
                    assert (await client.get("/agents", headers={"Authorization": "Bearer " + invalid})).status_code == 401
                assert (await client.get("/agents", headers={"Authorization": "Bearer invalid"})).status_code == 401
                assert (await client.post("/admin/owners", headers=headers, json=owner_body)).status_code == 401
                assert (await client.patch("/agents/" + identities[(index + 1) % 3][0],
                                           headers=headers, json={"owner_id": "other"})).status_code == 405
                assert (await client.get("/agents/me/inbox", headers=headers)).json() == []
                assert (await client.post("/agents/heartbeat", headers=headers)).is_success
                profile = (await client.get("/agents/" + agent_id, headers=headers)).raise_for_status().json()
                assert profile["last_seen"] and profile["trust_score"] == 50
                assert (await client.get(f"/agents/{agent_id}/trust-history", headers=headers)).json() == []
                print(f"Identity {profile['name']}: wrong key HTTP {wrong_key.status_code}; "
                      f"replay HTTP {replay.status_code}; concurrent verification "
                      f"{sorted(r.status_code for r in responses)}; trust 50 -> "
                      f"{profile['trust_score']}; no trust events.")
                with db.transaction() as session:
                    session.get(Agent, agent_id).permissions = ["submit"]
                assert (await client.get("/agents/me/inbox", headers=headers)).status_code == 403
                with db.transaction() as session:
                    session.get(Agent, agent_id).status = "suspended"
                assert (await client.post("/agents/heartbeat", headers=headers)).status_code == 403
                assert (await client.get("/agents/me/control", headers=headers)).json()["agent_status"] == "suspended"

            assert len((await client.get("/agents?capability=verify", headers=operator)).json()) == 1
            with db.transaction() as session:
                session.get(NetworkState, 1).status = "stopped"
                denials = session.scalars(select(Event).where(Event.kind == "denial")).all()
                assert any(event.actor_type == "unknown" and event.actor_id is None for event in denials)
                print("Anonymous denial recorded without a registered actor.")
            assert (await client.get("/agents/me/control", headers=headers)).json()["status"] == "stopped"

    asyncio.run(exercise())
