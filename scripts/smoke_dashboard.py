"""Smoke-test the built dashboard using the actual loopback bootstrap flow."""
import argparse
import os
import socket
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from scripts import start_demo
from scripts.topology import BASIC, COMPETITIVE


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--competitive", action="store_true")
    args = parser.parse_args()
    topology = COMPETITIVE if args.competitive else BASIC
    stop = Event()
    with TemporaryDirectory(prefix="agenttrust-browser-") as directory:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        settings = {"HOST": "127.0.0.1", "PORT": str(port), "RUNTIME_DIR": directory, "DATABASE_URL": "",
                    "LLM_MODE": "deterministic", "HEARTBEAT_SECONDS": "1", "RECOVERY_ENABLED": "false"}

        def inspect(url: str, **_options) -> bool:
            try:
                subprocess.run(["node", "tests/smoke.mjs"], check=True, timeout=120,
                               cwd=Path(__file__).resolve().parents[1] / "dashboard",
                               env=os.environ | {"DASHBOARD_TEST_BOOTSTRAP": url,
                                                 "DASHBOARD_TEST_AGENTS": str(len(topology.workers))})
                return True
            finally:
                stop.set()

        with patch.dict(os.environ, settings), patch.object(start_demo.webbrowser, "open", inspect):
            start_demo.start_demo(stop, dashboard=True, topology=topology)


if __name__ == "__main__":
    main()
