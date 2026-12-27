from typing import Any

import httpx

from server.app.identity import POLICIES
from server.app.schemas import Role

ROLES = (("Planner", "Owner A", Role.PLANNER), ("Researcher", "Owner B", Role.RESEARCH),
         ("Reviewer", "Owner C", Role.REVIEW))


def provision(client: httpx.Client, enroll_missing: bool = True) -> dict[str, dict[str, Any]]:
    owners = client.get("/admin/owners").raise_for_status().json()
    agents = {row["name"]: row for row in client.get("/agents").raise_for_status().json()}
    tickets = {}
    for name, owner_name, role in ROLES:
        capabilities, permissions = POLICIES[role]
        matching = [owner for owner in owners if owner["display_name"] == owner_name]
        if len(matching) > 1:
            raise RuntimeError(f"Multiple synthetic owners named {owner_name}")
        owner = matching[0] if matching else client.post(
            "/admin/owners", json={"display_name": owner_name}).raise_for_status().json()
        if name in agents:
            profile = agents[name]
            if (profile["owner_id"] != owner["id"] or sorted(profile["capabilities"]) != sorted(capabilities)
                    or sorted(profile["permissions"]) != sorted(permissions)):
                raise RuntimeError(f"Existing {name} has a different owner or policy")
        elif enroll_missing:
            tickets[name] = client.post("/admin/enrollments", json={
                "owner_id": owner["id"], "name": name, "role": role,
                "capabilities": capabilities, "permissions": permissions,
            }).raise_for_status().json()
    return tickets


if __name__ == "__main__":
    import argparse
    from getpass import getpass

    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    with httpx.Client(base_url=args.url, headers={"Authorization": "Bearer " + getpass("Operator token: ")},
                      timeout=5, trust_env=False) as client:
        provision(client, enroll_missing=False)
    print("Synthetic owners ready.")
