import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import webbrowser
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from secrets import token_urlsafe
from threading import Event, Thread
from time import monotonic, sleep

import httpx
import uvicorn
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from sdk.crypto import fingerprint, load_key
from agents.ollama import configured_ollama
from server.app.config import Settings
from server.app.web import require_dashboard_build

from .init_demo import provision, registered_profile
from .topology import BASIC, ROLE_MODULE, Topology, Worker, load_topology


def base_environment() -> dict[str, str]:
    allowed = {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "LANG"}
    return {key: value for key, value in os.environ.items() if key.upper() in allowed}


def server_process() -> None:
    from server.app.main import create_app
    from server.app.operator_session import LocalOperator

    settings = Settings.from_env()
    credentials = json.loads(sys.stdin.readline())
    settings.local_demo_access = credentials.get("local_demo_access", False)
    settings.operator_token = SecretStr(credentials["operator_token"])
    settings.jwt_secret = SecretStr(credentials["jwt_secret"])
    for secret_field in ("operator_password", "operator_password_hash", "admin_password", "admin_password_hash"):
        if credentials.get(secret_field):
            setattr(settings, secret_field, SecretStr(credentials[secret_field]))
    local = LocalOperator(f"http://{settings.host}:{settings.port}", credentials["launcher_key"],
                          dashboard=settings.serve_dashboard, session_seconds=settings.operator_session_seconds)
    with bind_port(settings.host, settings.port) as listener:
        server = uvicorn.Server(uvicorn.Config(create_app(settings, local_operator=local),
                                              host=settings.host, port=settings.port, proxy_headers=False))

        def stop_on_eof() -> None:
            sys.stdin.read()
            server.should_exit = True

        Thread(target=stop_on_eof, daemon=True).start()
        server.run(sockets=[listener])


def stop_children(children: list[subprocess.Popen[str]]) -> None:
    for child in reversed(children):
        if child.stdin and not child.stdin.closed:
            child.stdin.close()
        try:
            child.wait(timeout=8)
        except subprocess.TimeoutExpired:
            child.terminate()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def copy_operator_token(token: str) -> None:
    command = {"win32": "clip.exe", "darwin": "pbcopy"}.get(sys.platform)
    if command is None:
        raise RuntimeError("--copy-token supports Windows and macOS. Set OPERATOR_TOKEN before launch on Linux.")
    subprocess.run([command], input=token.encode("ascii"), check=True, timeout=5, env=base_environment())


@contextmanager
def bind_port(host: str, port: int) -> Iterator[socket.socket]:
    with socket.socket() as listener:
        if sys.platform == "win32":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((host, port))
        except OSError as exc:
            raise RuntimeError(
                f"Cannot bind {host}:{port}. The port is already in use or unavailable. "
                "If AgentTrust is running, return to its browser tab "
                "or press Ctrl+C in its original terminal before rerunning. For another service, "
                "leave it running and choose a free PORT (in PowerShell, set $env:PORT = '8001')."
            ) from exc
        yield listener


def check_port(host: str, port: int) -> None:
    with bind_port(host, port):
        pass


@contextmanager
def launch_lock(path: Path) -> Iterator[None]:
    # Leave the lock file in place so concurrent processes always lock the same file.
    with path.open("a+b") as stream:
        stream.seek(0)
        try:
            if sys.platform == "win32":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Another AgentTrust launcher is using this runtime or database. "
                               "Stop it in its original terminal before restarting.") from exc
        yield


def start_demo(stop: Event | None = None, *, dashboard: bool = False, copy_token: bool = False,
               topology: Topology = BASIC, ready_event: Event | None = None,
               local_demo_access: bool = False) -> None:
    host = os.getenv("HOST") or str(Settings.model_fields["host"].default)
    port = int(os.getenv("PORT") or Settings.model_fields["port"].default)
    if host != "127.0.0.1":
        raise RuntimeError("Demo requires HOST=127.0.0.1")
    if not 1 <= port <= 65535:
        raise RuntimeError("PORT must be between 1 and 65535")
    check_port(host, port)
    settings = Settings.from_env()
    worker_env = {worker.name: worker.model_environment() for worker in topology.workers}
    native_modes = [configured_ollama(env) is not None for env in worker_env.values()]
    if any(native_modes) and not os.getenv("EXECUTION_SECONDS"):
        settings.execution_seconds = 240
    settings.serve_dashboard = dashboard or settings.serve_dashboard
    settings.local_demo_access = local_demo_access
    if local_demo_access and (not settings.serve_dashboard or settings.environment == "production"):
        raise ValueError("--local-demo-access requires a local dashboard outside production")
    if settings.serve_dashboard:
        require_dashboard_build()
    if copy_token and sys.platform not in {"win32", "darwin"}:
        raise RuntimeError("--copy-token supports Windows and macOS. Set OPERATOR_TOKEN before launch on Linux.")
    settings.runtime_dir.mkdir(parents=True, exist_ok=True)
    lock_paths = {(settings.runtime_dir / "runtime.launch.lock").resolve()}
    database_path = make_url(settings.database_url).database if settings.database_url else str(settings.runtime_dir / "agenttrust.db")
    if database_path and database_path != ":memory:":
        lock_paths.add(Path(database_path).resolve().with_name(Path(database_path).name + ".launch.lock"))
    with ExitStack() as locks:
        for path in sorted(lock_paths):
            locks.enter_context(launch_lock(path))
        check_port(host, port)
        run_demo(settings, stop if stop is not None else Event(), copy_token=copy_token,
                 topology=topology, worker_env=worker_env, ready_event=ready_event)


def run_demo(settings: Settings, stopping: Event, *, copy_token: bool,
             topology: Topology, worker_env: dict[str, dict[str, str]], ready_event: Event | None = None) -> None:
    url = f"http://{settings.host}:{settings.port}"
    operator_token = settings.operator_token.get_secret_value()
    launcher_key = token_urlsafe(32)
    launcher_headers = {"X-AgentTrust-Launcher": launcher_key}
    children: list[subprocess.Popen[str]] = []
    worker_logs: dict[subprocess.Popen[str], Path] = {}
    reported_exits: set[subprocess.Popen[str]] = set()
    browser_attempted = False
    
    # Keep agent environments independent of all application credentials.
    agent_env = base_environment()
    secret_fields = {"operator_token", "jwt_secret", "operator_password", "operator_password_hash",
                     "admin_password", "admin_password_hash", "local_demo_access"}
    server_env = agent_env | {
        name.upper(): str(value)
        for name in Settings.model_fields
        if name not in secret_fields and (value := getattr(settings, name)) is not None
    }

    def spawn(module: str, args: list[str], env: dict[str, str], data: dict, *, log: Path | None = None) -> None:
        with ExitStack() as files:
            output = files.enter_context(log.open("a", encoding="utf-8")) if log else None
            child = subprocess.Popen([sys.executable, "-m", module, *args], env=env, text=True,
                                     stdin=subprocess.PIPE, stdout=output, stderr=subprocess.STDOUT if log else None)
        children.append(child)
        if log:
            worker_logs[child] = log
        child.stdin.write(json.dumps(data) + "\n")
        child.stdin.flush()

    def check_children(*, ready: bool = False) -> None:
        for child in children:
            if child.poll() is not None:
                log = worker_logs.get(child)
                if ready and log:
                    if child not in reported_exits:
                        print(f"Worker {log.parent.name} exited with status {child.returncode}. See {log}", flush=True)
                        reported_exits.add(child)
                    continue
                raise RuntimeError(f"Worker exited with status {child.returncode}. See {log}" if log
                                   else f"Backend exited with status {child.returncode}. Check server output.")

    with httpx.Client(base_url=url, timeout=2, trust_env=False) as http:
        try:
            server_secrets = {
                "operator_token": operator_token,
                "jwt_secret": settings.jwt_secret.get_secret_value(),
                "launcher_key": launcher_key,
                "local_demo_access": settings.local_demo_access,
            }
            for secret_field in ("operator_password", "operator_password_hash", "admin_password", "admin_password_hash"):
                val = getattr(settings, secret_field)
                if val is not None:
                    server_secrets[secret_field] = val.get_secret_value()
            spawn("scripts.start_demo", ["--server"], server_env, server_secrets)
            deadline = monotonic() + 20
            while True:
                if stopping.is_set():
                    return
                if children[0].poll() is not None:
                    check_port(settings.host, settings.port)
                    raise RuntimeError(f"Backend at {url} exited before readiness. Check the server output above.")
                if monotonic() >= deadline:
                    raise RuntimeError(f"Backend at {url} failed readiness. Check the server output above.")
                try:
                    if http.get("/operator/launcher-ready", headers=launcher_headers).is_success:
                        break
                except httpx.TransportError:
                    pass
                sleep(.2)
            http.headers["Authorization"] = f"Bearer {operator_token}"
            current = {row["name"]: row for row in http.get("/agents").raise_for_status().json()}
            registered = {worker.name: registered_profile(worker, current) for worker in topology.workers}
            registered_ids = {row["agent_id"] for row in current.values()}
            expected: dict[str, str] = {}
            root = (settings.runtime_dir / "agents").resolve()
            directories = {}
            for worker in topology.workers:
                profile = registered[worker.name]
                name = profile["name"] if profile else worker.name
                directory = (root / worker.directory).resolve()
                key_path = directory / "identity.key"
                if (directory.parent != root or directory.name != worker.directory or key_path.is_symlink()
                        or (directory / "worker.log").is_symlink()):
                    raise RuntimeError(f"Unsafe identity directory, key or log for {name}")
                directories[worker.name] = directory
                if profile and not key_path.is_file():
                    raise RuntimeError(f"Missing existing identity key for {name}")
                agent_id = fingerprint(load_key(directory).public_key().public_bytes_raw())
                if profile and profile["agent_id"] != agent_id:
                    raise RuntimeError(f"Existing key for {name} does not match its profile")
                if agent_id in expected.values() or (profile is None and agent_id in registered_ids):
                    raise RuntimeError(f"Duplicate or already registered identity key for {name}")
                expected[name] = agent_id

            def launch_workers(workers: tuple[Worker, ...]) -> None:
                if not workers:
                    return
                tickets = provision(http, workers=workers)
                for worker in workers:
                    profile = registered[worker.name]
                    name = profile["name"] if profile else worker.name
                    directory = directories[worker.name]
                    module = ROLE_MODULE[worker.role]
                    spawn(f"agents.{module}", ["--url", url, "--name", name, "--directory", str(directory),
                                              "--interval", str(settings.heartbeat_seconds), "--enrollment-stdin"],
                          agent_env | worker_env[worker.name], tickets.get(worker.name, {}), log=directory / "worker.log")

            launch_workers(tuple(worker for worker in topology.workers if registered[worker.name] is not None))
            pending = tuple(worker for worker in topology.workers if registered[worker.name] is None)
            started = datetime.now(UTC)
            deadline = monotonic() + 20
            paused_message = False

            def connect_browser() -> None:
                nonlocal browser_attempted
                if browser_attempted or not settings.serve_dashboard or copy_token or stopping.is_set():
                    return
                check_children()
                browser_attempted = True
                response = http.post("/operator/bootstrap/issue", headers=launcher_headers)
                code = response.raise_for_status().json()["code"]
                try:
                    opened = webbrowser.open(f"{url}/#bootstrap={code}", new=2)
                except (webbrowser.Error, OSError):
                    opened = False
                if not opened:
                    print(f"Could not open the default browser at {url}. Configure a default browser and restart, "
                          "or restart with --copy-token on Windows or macOS for recovery sign-in.", flush=True)

            while True:
                if stopping.is_set():
                    return
                check_children()
                snapshot = http.get("/admin/dashboard").raise_for_status().json()
                directory = snapshot["agents"]
                stopped = snapshot["network"]["status"] == "stopped"
                if pending and not stopped:
                    launch_workers(pending)
                    pending = ()
                    deadline = monotonic() + 20
                suspended = {row["name"] for row in directory
                             if expected.get(row["name"]) == row["agent_id"] and row["status"] == "suspended"}
                paused = stopped
                if paused:
                    deadline = monotonic() + 20
                    started = datetime.now(UTC)
                    if not paused_message:
                        if copy_token:
                            copy_operator_token(operator_token)
                        print(f"Network or worker paused. Operator controls at {url if settings.serve_dashboard else url + '/docs'}."
                              " Waiting for resume or restoration and fresh agent heartbeats.", flush=True)
                        paused_message = True
                    connect_browser()
                elif monotonic() >= deadline:
                    raise RuntimeError("Agent failed readiness check")
                ready = [row for row in directory if expected.get(row["name"]) == row["agent_id"] and row["name"] not in suspended
                         and row["last_seen"] and datetime.fromisoformat(row["last_seen"]) >= started]
                if not paused and len(ready) + len(suspended) == len(expected):
                    print("Agent heartbeats ready: " + ", ".join(sorted(row["name"] for row in ready)), flush=True)
                    if copy_token:
                        copy_operator_token(operator_token)
                        print("Operator token copied. Paste it into the dashboard sign-in field.", flush=True)
                    if settings.serve_dashboard:
                        print(f"AgentTrust ready at {url} ({len(ready)} agent heartbeats, {len(suspended)} suspended).", flush=True)
                    connect_browser()
                    break
                sleep(.2)
            if ready_event is not None:
                ready_event.set()
            while not stopping.wait(.25):
                check_children(ready=True)
        except KeyboardInterrupt:
            pass
        finally:
            stop_children(children)


if __name__ == "__main__":
    if sys.argv[1:] == ["--server"]:
        server_process()
    else:
        def interrupt(signum: int, frame: object) -> None:
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, interrupt)
        parser = argparse.ArgumentParser(description="Launch AgentTrust on loopback.")
        parser.add_argument("--dashboard", action="store_true", help="Serve the built dashboard on the backend port")
        parser.add_argument("--local-demo-access", action="store_true",
                            help="Share dashboard controls with authenticated accounts on this loopback demo")
        parser.add_argument("--copy-token", action="store_true", help="Copy the operator token without printing it")
        parser.add_argument("--topology", default="basic", help="basic, competitive, or a topology JSON file")
        args = parser.parse_args()
        try:
            start_demo(dashboard=args.dashboard, copy_token=args.copy_token, topology=load_topology(args.topology),
                       local_demo_access=args.local_demo_access)
        except (RuntimeError, ValueError, subprocess.SubprocessError, OSError, httpx.HTTPError) as exc:
            parser.exit(1, f"AgentTrust startup failed: {exc}\n")
