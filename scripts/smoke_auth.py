"""Chrome smoke test for operator username/password login, logout, and recovery-token fallback."""
import os
import socket
import subprocess
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep

import httpx
import uvicorn
from pydantic import SecretStr

from server.app.config import Settings
from server.app.main import create_app
from server.app.operator_session import hash_password


def main() -> None:
    with TemporaryDirectory(prefix="agenttrust-auth-browser-") as directory:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        token = token_urlsafe(48)
        password = token_urlsafe(16)
        settings = Settings(
            host="127.0.0.1",
            port=port,
            serve_dashboard=True,
            runtime_dir=Path(directory),
            operator_username="judge-operator",
            operator_password_hash=SecretStr(hash_password(password)),
            operator_token=SecretStr(token),
        )
        app = create_app(settings)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        thread = Thread(target=server.run, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 15
            while monotonic() < deadline:
                try:
                    if httpx.get(f"http://127.0.0.1:{port}/health", timeout=1).status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                sleep(0.1)
            subprocess.run(
                ["node", "tests/auth-smoke.mjs"],
                check=True,
                timeout=60,
                cwd=Path(__file__).resolve().parents[1] / "dashboard",
                env=os.environ | {
                    "DASHBOARD_TEST_URL": f"http://127.0.0.1:{port}",
                    "OPERATOR_USERNAME": "judge-operator",
                    "OPERATOR_PASSWORD": password,
                    "OPERATOR_TOKEN": token,
                },
            )
        finally:
            server.should_exit = True
            thread.join(timeout=10)


if __name__ == "__main__":
    main()
