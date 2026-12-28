"""Local demo worker configuration. Enrollment policy still comes from the server."""
import os
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, model_validator

from server.app.schemas import Contract, Name, OllamaModel, Role

Directory = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,47}$")]
MODEL_ENV = ("LLM_MODE", "LLM_MODEL", "LLM_OLLAMA_URL", "LLM_TIMEOUT_SECONDS", "LLM_FALLBACK")
ROLE_MODULE = {Role.PLANNER: "planner", Role.RESEARCH: "researcher", Role.REVIEW: "reviewer"}
RESERVED = {"con", "prn", "aux", "nul", *(f"{prefix}{i}" for prefix in ("com", "lpt") for i in range(10))}


class Worker(Contract):
    name: Name
    owner: Name
    role: Role
    directory: Directory
    existing_name: Name | None = None
    mode: Literal["deterministic", "ollama"] | None = None
    model: OllamaModel | None = None

    def model_environment(self) -> dict[str, str]:
        env = {key: os.environ[key] for key in MODEL_ENV if key in os.environ}
        if self.mode is not None:
            env["LLM_MODE"] = self.mode
        if self.model is not None:
            env["LLM_MODEL"] = self.model
        if self.role != Role.REVIEW and not env.get("LLM_MODE"):
            env.update({key: os.environ[key] for key in ("LLM_ENDPOINT", "LLM_TOKEN") if key in os.environ})
        return env


class Topology(Contract):
    workers: tuple[Worker, ...]

    @model_validator(mode="after")
    def independent_workers(self) -> "Topology":
        names = [name.casefold() for worker in self.workers
                 for name in (worker.name, worker.existing_name) if name is not None]
        owners = {worker.owner.casefold() for worker in self.workers}
        directories = {worker.directory for worker in self.workers}
        if len(names) != len(set(names)) or len(owners) != len(self.workers) or len(directories) != len(self.workers):
            raise ValueError("Topology names, synthetic owners and identity directories must be distinct")
        if directories & RESERVED:
            raise ValueError("Reserved identity directory name")
        if {worker.role for worker in self.workers} != set(Role):
            raise ValueError("Topology requires at least one Planner, Researcher and Reviewer")
        if any(worker.model and worker.mode != "ollama" for worker in self.workers):
            raise ValueError("A per-worker model requires mode=ollama")
        return self


PLANNER = Worker(name="Planner", owner="Owner A", role=Role.PLANNER, directory="planner")
BASIC = Topology(workers=(
    PLANNER,
    Worker(name="Researcher", owner="Owner B", role=Role.RESEARCH, directory="researcher", existing_name="Researcher A"),
    Worker(name="Reviewer", owner="Owner C", role=Role.REVIEW, directory="reviewer", existing_name="Reviewer A"),
))
COMPETITIVE = Topology(workers=(
    PLANNER,
    Worker(name="Researcher A", owner="Owner B", role=Role.RESEARCH, directory="researcher", existing_name="Researcher"),
    Worker(name="Reviewer A", owner="Owner C", role=Role.REVIEW, directory="reviewer", existing_name="Reviewer"),
    Worker(name="Researcher B", owner="Owner D", role=Role.RESEARCH, directory="researcher-b"),
    Worker(name="Researcher C", owner="Owner E", role=Role.RESEARCH, directory="researcher-c"),
    Worker(name="Reviewer B", owner="Owner F", role=Role.REVIEW, directory="reviewer-b"),
))


def load_topology(selection: str) -> Topology:
    if selection == "basic":
        return BASIC
    if selection == "competitive":
        return COMPETITIVE
    return Topology.model_validate_json(Path(selection).read_text(encoding="utf-8"))
