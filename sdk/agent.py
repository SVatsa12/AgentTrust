import argparse
import json
import logging
import signal
import sys
from collections.abc import Callable
from pathlib import Path
from threading import Event, Thread
from types import FrameType
from typing import Any

import httpx

from .client import APIError, AgentClient, InferenceCancelled, StageExecutionFailed
from .crypto import load_key

Handler = Callable[[AgentClient, dict[str, Any]], dict[str, Any] | None]


class Agent:
    def __init__(self, name: str, url: str, directory: Path, interval: float,
                 handler: Handler | None = None) -> None:
        self.name = name
        self.directory = directory
        self.client = AgentClient(url, load_key(directory))
        self.interval = interval
        self.stopping = self.client.stopping
        self.handler = handler

    def work(self, stage: dict[str, Any]) -> None:
        if self.handler is None or self.stopping.is_set():
            return
        if not self.client.stage_current(stage):
            return
        if stage["status"] == "offered":
            stage = self.client.accept(stage)
            logging.info("%s accepted %s stage %s", self.name, stage["role"], stage["id"])
        try:
            payload = self.handler(self.client, stage)
            if payload is not None and not self.stopping.is_set() and self.client.stage_current(stage):
                self.client.heartbeat()
                self.client.submit(stage, payload)
                logging.info("%s submitted artifact for stage %s", self.name, stage["id"])
        except InferenceCancelled:
            return
        except StageExecutionFailed as exc:
            self.client.fail_stage(stage, str(exc), **exc.evidence)
        except ValueError:
            self.client.fail_stage(stage, "AGENT_EXECUTION_FAILURE")
        except APIError as exc:
            if exc.status != 422:
                raise
            self.client.fail_stage(stage, "MALFORMED_OUTPUT")

    def stop(self, signum: int, frame: FrameType | None) -> None:
        self.stopping.set()

    def run(self, enrollment: dict[str, Any]) -> None:
        try:
            if enrollment:
                self.client.register(self.name, enrollment["ticket_id"], enrollment["ticket"])
                enrollment.clear()
            self.client.authenticate()
            logging.info("%s authenticated as %s", self.name, self.client.agent_id)
            metadata = self.directory / "identity.json"
            temporary = metadata.with_suffix(".tmp")
            temporary.write_text(json.dumps({"name": self.name, "agent_id": self.client.agent_id}),
                                 encoding="utf-8")
            temporary.replace(metadata)
            while not self.stopping.is_set():
                try:
                    state = self.client.control()
                    if state["status"] == "running" and state["agent_status"] == "active":
                        self.client.heartbeat()
                        for stage in self.client.inbox():
                            self.work(stage)
                except APIError as exc:
                    if exc.status not in (403, 409, 429, 503):
                        raise
                except httpx.TransportError:
                    pass
                self.stopping.wait(self.interval)
        finally:
            self.client.http.close()


def run_role(name: str, handler: Handler | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--name", help="Registered name for this role instance")
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--interval", type=float, default=1)
    parser.add_argument("--enrollment-stdin", action="store_true")
    args = parser.parse_args()
    if not 0 < args.interval <= 5:
        parser.error("--interval must be greater than zero and at most five seconds")
    if args.name is not None and args.directory is None:
        parser.error("--name requires a distinct --directory")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    enrollment = json.loads(sys.stdin.readline()) if args.enrollment_stdin else {}
    agent = Agent(args.name or name, args.url, args.directory or Path(".runtime") / "agents" / name.lower(),
                  args.interval, handler)
    if args.enrollment_stdin:
        def stop_on_eof() -> None:
            sys.stdin.read()
            agent.stopping.set()

        Thread(target=stop_on_eof, daemon=True).start()
    signal.signal(signal.SIGINT, agent.stop)
    signal.signal(signal.SIGTERM, agent.stop)
    agent.run(enrollment)
