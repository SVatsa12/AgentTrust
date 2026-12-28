import asyncio
from pathlib import Path

import httpx

from server.app.config import Settings
from server.app.main import create_app


def test_operator_dashboard_contract(tmp_path: Path) -> None:
    settings = Settings(runtime_dir=tmp_path)
    app = create_app(settings)

    async def exercise() -> None:
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            assert (await client.get("/admin/dashboard")).status_code == 401
            headers = {"Authorization": f"Bearer {settings.operator_token.get_secret_value()}"}
            data = (await client.get("/admin/dashboard", headers=headers)).raise_for_status().json()
            assert data["network"] == {"status": "running", "epoch": 0}
            assert data["agents"] == data["runs"] == []
            assert {item["case_id"] for item in data["cases"]} == {"case-a", "case-b", "case-c", "case-d"}
            failed = (await client.post("/runs", headers=headers,
                                        json={"case_id": "case-a", "dataset_version": "v1"})).raise_for_status().json()
            data = (await client.get("/admin/dashboard", headers=headers)).raise_for_status().json()
            assert data["workflow_counts"] == {"failed": 1}
            assert data["runs"][0]["id"] == failed["id"]
            assert data["runs"][0]["created_at"].endswith("Z")
            assert data["runs"][0]["stages"][0]["status"] == "cancelled"
            assert "operator_token" not in data

    asyncio.run(exercise())
