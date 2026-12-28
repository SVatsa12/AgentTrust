from typing import Any

import httpx

from server.app.identity import POLICIES

from .topology import BASIC, Worker, load_topology

ROLES = tuple((worker.name, worker.owner, worker.role) for worker in BASIC.workers)


def registered_profile(worker: Worker, agents: dict[str, dict]) -> dict | None:
    matches = [agents[name] for name in (worker.name, worker.existing_name) if name is not None and name in agents]
    if len(matches) > 1:
        raise RuntimeError(f"Conflicting registered names for {worker.name}; choose an unambiguous topology")
    return matches[0] if matches else None


def provision(client: httpx.Client, enroll_missing: bool = True, *,
              workers: tuple[Worker, ...] = BASIC.workers) -> dict[str, dict[str, Any]]:
    owners = client.get("/admin/owners").raise_for_status().json()
    agents = {row["name"]: row for row in client.get("/agents").raise_for_status().json()}
    tickets = {}
    for worker in workers:
        capabilities, permissions = POLICIES[worker.role]
        matching = [owner for owner in owners if owner["display_name"] == worker.owner]
        profile = registered_profile(worker, agents)
        if len(matching) > 1:
            raise RuntimeError(f"Multiple synthetic owners named {worker.owner}")
        if profile is not None:
            if (not matching or profile["owner_id"] != matching[0]["id"]
                    or sorted(profile["capabilities"]) != sorted(capabilities)
                    or sorted(profile["permissions"]) != sorted(permissions)):
                raise RuntimeError(f"Existing {profile['name']} has a different owner or policy")
        else:
            owner = matching[0] if matching else client.post(
                "/admin/owners", json={"display_name": worker.owner}).raise_for_status().json()
            if enroll_missing:
                tickets[worker.name] = client.post("/admin/enrollments", json={
                    "owner_id": owner["id"], "name": worker.name, "role": worker.role,
                    "capabilities": capabilities, "permissions": permissions,
                }).raise_for_status().json()
    return tickets


if __name__ == "__main__":
    import argparse
    from getpass import getpass

    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--topology", default="basic")
    args = parser.parse_args()
    with httpx.Client(base_url=args.url, headers={"Authorization": "Bearer " + getpass("Operator token: ")},
                      timeout=5, trust_env=False) as client:
        provision(client, enroll_missing=False, workers=load_topology(args.topology).workers)
    print("Synthetic owners ready.")
