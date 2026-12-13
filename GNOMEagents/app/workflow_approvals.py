class WorkflowApprovalError(RuntimeError):
    pass


def submit_workflow_approval(worker, job, workflow):
    """Submit a prepared lead workflow for human review."""

    if job.get("kind") != "lead:process":
        raise WorkflowApprovalError(
            "Unsupported approval workflow"
        )

    if workflow.get("status") != "awaiting_approval":
        raise WorkflowApprovalError(
            "Workflow is not ready for approval"
        )

    result = workflow.get("result")

    if not isinstance(result, dict):
        raise WorkflowApprovalError(
            "Workflow result missing"
        )

    decision = result.get("decision", {})

    if not decision.get("requires_human_review"):
        raise WorkflowApprovalError(
            "Human review was not requested"
        )

    response = worker.request(
        "POST",
        "/api/approvals/proposals",
        json={
            "action": "lead:review",
            "title": "Leadkeeper workflow review",
            "idempotency_key": (
                f"lead:process:job:{job['id']}"
            ),
            "idempotency_key": (
                f"lead:process:job:{job['id']}"
            ),
            "payload": {
                "job_id": job["id"],
                "analysis": result.get("analysis"),
                "decision": decision,
                "requires_human_approval": True,
            },
        },
    )

    if response.get("status") != "pending":
        raise WorkflowApprovalError(
            "Approval proposal not accepted"
        )

    proposal_id = response.get("id")

    if not isinstance(proposal_id, int) or proposal_id < 1:
        raise WorkflowApprovalError(
            "Invalid approval proposal ID"
        )

    return proposal_id


def submit_lead_proposal(worker, job, analysis):
    """File a Leadkeeper agent's drafted reply for human approval."""

    if job.get("kind") != "lead:process":
        raise WorkflowApprovalError(
            "Unsupported approval workflow"
        )

    if not isinstance(analysis, dict) or "draft_reply" not in analysis:
        raise WorkflowApprovalError(
            "Agent result missing draft reply"
        )

    response = worker.request(
        "POST",
        "/api/approvals/proposals",
        json={
            "action": "lead:review",
            "title": "Leadkeeper: review drafted reply",
            "idempotency_key": f"lead:process:job:{job['id']}",
            "payload": {
                "job_id": job["id"],
                "lead_message": job["instructions"].get("message"),
                "analysis": {
                    key: analysis.get(key)
                    for key in (
                        "intent",
                        "priority",
                        "confidence",
                        "recommended_action",
                        "summary",
                    )
                },
                "draft_reply": analysis["draft_reply"],
                "sources": analysis.get("sources", []),
                "mode": analysis.get("mode"),
                "requires_human_approval": True,
            },
        },
    )

    if response.get("status") != "pending":
        raise WorkflowApprovalError(
            "Approval proposal not accepted"
        )

    proposal_id = response.get("id")

    if not isinstance(proposal_id, int) or proposal_id < 1:
        raise WorkflowApprovalError(
            "Invalid approval proposal ID"
        )

    return proposal_id
