from sdk.agent import run_role
from sdk.client import AgentClient
from agents.brains import configured_brain
from agents.ollama import configured_ollama, infer_stage
from server.app.schemas import WorkflowPlan


def plan(client: AgentClient, stage: dict) -> dict | None:
    inputs = client.stage_input(stage["id"])
    run_id = stage["run_id"]
    run = client.workflow(run_id)
    children = {item["role"]: item for item in run["stages"]}
    stored = WorkflowPlan.model_validate(inputs["plan"]) if "plan" in inputs else None
    research_role, review_role = stored.stages if stored else ("research", "review")
    role = None
    if research_role not in children:
        if stored is None and not inputs.get("execution_recorded") and (ollama := configured_ollama()):
            companies = inputs["companies"]
            company_ids = {item["company_id"] for item in companies}
            parsed, evidence = infer_stage(
                client, stage, ollama, "planning", WorkflowPlan,
                "Plan the requested capacity-factor workflow. Research must precede independent review. "
                "Choose which company the reviewer should examine first using the provided company names and objective. "
                "Prioritize a company explicitly associated with an energy technology.",
                {"case_id": inputs["case_id"], "objective": inputs["objective"], "companies": companies},
                lambda candidate: candidate.case_id == inputs["case_id"] and candidate.focus_company_id in company_ids,
            )
            stored = parsed or WorkflowPlan(case_id=inputs["case_id"], stages=("research", "review"),
                                            focus_company_id=min(company_ids))
            client.progress(stage["id"], "planning", "llm" if parsed else "deterministic",
                            plan=stored.model_dump(mode="json"), **evidence)
        if stored is None and inputs.get("execution_recorded"):
            role = research_role
        elif stored is None:
            legacy, mode = configured_brain().plan(inputs["case_id"], inputs["objective"])
            client.progress(stage["id"], "planning", mode)
            role = legacy.stages[0]
        else:
            role = stored.stages[0]
    elif children[research_role]["status"] == "submitted" and review_role not in children:
        role = review_role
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
