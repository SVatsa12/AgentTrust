from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BUILD = PROJECT_ROOT / "dashboard" / "dist"


class DashboardApiPrefix:
    """Route the built dashboard's same-origin /api calls through existing API routes."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].startswith("/api/"):
            scope = {**scope, "path": scope["path"][4:]}
            if scope.get("raw_path", b"").startswith(b"/api/"):
                scope["raw_path"] = scope["raw_path"][4:]
        await self.app(scope, receive, send)


def require_dashboard_build() -> None:
    if not (BUILD / "index.html").is_file() or not (BUILD / "assets").is_dir():
        raise RuntimeError("Dashboard build missing. Run npm ci and npm run build in dashboard first.")


def serve_dashboard(app: FastAPI) -> None:
    require_dashboard_build()
    app.add_middleware(DashboardApiPrefix)
    app.mount("/assets", StaticFiles(directory=BUILD / "assets"), name="dashboard-assets")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(BUILD / "index.html", headers={
            "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
        })
