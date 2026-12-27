from sdk.agent import run_role
from sdk.client import AgentClient
from agents.brains import configured_brain


def plan(client: AgentClient, stage: dict) -> dict | None:
    inputs = client.stage_input(stage["id"])
    run_id = stage["run_id"]
    run = client.workflow(run_id)
    children = {item["role"]: item for item in run["stages"]}
    role = None
    if "research" not in children:
        plan, mode = configured_brain().plan(inputs["case_id"], inputs["objective"])
        client.progress(stage["id"], "planning", mode)
        role = plan.stages[0]
    elif children["research"]["status"] == "submitted" and "review" not in children:
        role = "review"
    if role:
        client.discover(run_id, role)
        client.delegate(run_id, role)
        return None
    if "research" in inputs and "review" in inputs:
        top = inputs["research"]["payload"]["rows"][0]
        return {"research_artifact_id": inputs["research"]["id"],
                "review_artifact_id": inputs["review"]["id"], "top_company_id": top["company_id"],
                "capacity_factor_pct": top["capacity_factor_pct"]}
    return None


if __name__ == "__main__":
    run_role("Planner", plan)
