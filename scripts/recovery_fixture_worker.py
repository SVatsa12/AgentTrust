"""Worker wrapper used only by the isolated recovery runner."""
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from time import sleep

from agents.researcher import research
from agents.reviewer import review
from sdk.agent import run_role


def main() -> None:
    role, fault, marker, mode = sys.argv[1:5]
    sys.argv = [sys.argv[0], *sys.argv[5:]]
    path = Path(marker)
    handler = {"research": research, "review": review}[role]

    def injected(client, stage):
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            if mode == "deterministic" and (fault in {"stop", "cancel"} or (fault == "exit" and role == "research")):
                sleep(1.5)
            return handler(client, stage)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump({"stage_id": stage["id"], "agent_id": client.agent_id,
                       "observed_at": datetime.now(UTC).isoformat()}, file)
        if fault in {"exit", "exhausted", "unavailable", "stop", "cancel"}:
            os._exit(75)
        if fault == "timeout":
            sleep(6)
            return None
        result = handler(client, stage)
        if role == "research":
            result["rows"][0]["capacity_factor_pct"] = "0.00"
        else:
            result["verdict"] = "reject" if result["verdict"] == "accept" else "accept"
        path.write_text(json.dumps({"stage_id": stage["id"], "agent_id": client.agent_id,
                                    "observed_at": datetime.now(UTC).isoformat()}), encoding="utf-8")
        return result

    run_role(role.title(), injected)


if __name__ == "__main__":
    main()
