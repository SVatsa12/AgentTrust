import asyncio
from pathlib import Path

import httpx

from server.app import models as m
from server.app.config import Settings
from server.app.main import create_app
from server.app.security import issue_token


def test_rating_relationship_and_zero_reputation_effect(tmp_path: Path) -> None:
    config = Settings(runtime_dir=tmp_path)
    app = create_app(config)

    async def exercise() -> None:
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            db = app.state.database
            with db.transaction(write=True) as session:
                for owner in ("shared", "other", "outsider"):
                    session.add(m.Owner(id=owner, display_name=owner))
                session.flush()
                for code, owner in [("a", "shared"), ("b", "other"), ("c", "shared"), ("d", "outsider")]:
                    session.add(m.Agent(id=code*64, name=code, owner_id=owner, public_key=code.encode()*32,
                                        capabilities=["fact_check"], permissions=["rate"]))
                session.add(m.Run(id="run", operator_id="operator", case_id="case-a", dataset_version="v1",
                                  case_fingerprint="f"*64, status="completed", epoch=0))
                session.flush()
                for code, role in [("a", "research"), ("b", "review"), ("c", "planner")]:
                    session.add(m.Stage(id=code, run_id="run", role=role, assignee_id=code*64, status="validated"))
                session.add(m.Stage(id="pending", run_id="run", role="research", attempt=2,
                                    assignee_id="a"*64, status="accepted"))

            async def rate(actor: str | None, stage: str = "a") -> httpx.Response:
                headers = {"Authorization": "Bearer " + issue_token(config, actor*64)[0]} if actor else {}
                return await client.post(f"/stages/{stage}/ratings", headers=headers,
                                         json={"ratee_id": "a"*64, "score": 5, "note": "Clear evidence"})

            headers = {"Authorization": "Bearer " + issue_token(config, "b"*64)[0]}
            before = (await client.get("/agents/" + "a"*64, headers=headers)).raise_for_status().json()["trust_score"]
            denied = {}
            for label, actor, stage, expected in [
                ("Anonymous", None, "a", 401), ("Self-rating", "a", "a", 403),
                ("Same owner", "c", "a", 403), ("Nonparticipant", "d", "a", 403),
                ("Unfinished stage", "b", "pending", 409),
            ]:
                status = (await rate(actor, stage)).status_code
                assert status == expected
                denied[label] = status
            responses = await asyncio.gather(rate("b"), rate("b"))
            statuses = sorted(response.status_code for response in responses)
            assert statuses == [201, 409]
            profile = (await client.get("/agents/" + "a"*64, headers=headers)).raise_for_status().json()
            assert before == profile["trust_score"] == 50
            assert (await client.get("/agents/" + "a"*64 + "/trust-history", headers=headers)).json() == []
            ratings = (await client.get("/agents/" + "a"*64 + "/ratings", headers=headers)).raise_for_status().json()
            assert len(ratings) == 1 and ratings[0]["score"] == 5
            for label, status in denied.items():
                print(f"{label}: HTTP {status}")
            print(f"Eligible rating and duplicate: HTTP {statuses}; stored ratings {len(ratings)}; "
                  f"target trust {before} -> {profile['trust_score']}; no trust events.")

    asyncio.run(exercise())
