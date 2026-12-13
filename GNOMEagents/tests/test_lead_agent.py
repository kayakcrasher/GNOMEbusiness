import json

import httpx
import pytest

from app.agent_memory import AgentMemory
from app.daemon import run_forever
from app.gnomedata import KnowledgeResult
from app.lead_agent import LeadAgent, validate_result
from app.tools.registry import ToolError
from app.workstation_worker import WorkstationWorker

MESSAGE = "Do you install metal roofs? Need a quote."

GOOD_FINISH = {
    "action": "finish",
    "result": {
        "intent": "quote_request",
        "priority": "sales",
        "confidence": 0.86,
        "recommended_action": "prepare_quote_response",
        "summary": "Customer wants a metal roof quote.",
        "draft_reply": "Yes, we install metal roofing. "
                       "We'll follow up with a quote.",
        "sources": ["services.txt", "made-up.pdf"],
    },
}


class ScriptedClient:
    """Returns pre-written model decisions in order."""

    def __init__(self, *decisions):
        self.decisions = list(decisions)
        self.requests = []

    def chat_json(self, system_prompt, request, max_tokens=512):
        self.requests.append(request)
        decision = self.decisions.pop(0)
        if isinstance(decision, Exception):
            raise decision
        return decision


class FakeKnowledge:
    def __init__(self, fail=False):
        self.fail = fail
        self.questions = []

    def query(self, question, collection_id="default"):
        self.questions.append((question, collection_id))
        if self.fail:
            raise httpx.ConnectError("down")
        return KnowledgeResult(
            question=question,
            collection_id=collection_id,
            answer="We install metal roofing and shingles.",
            facts=[],
            evidence=[{
                "board_id": "b1",
                "source_name": "services.txt",
                "text": "We install metal roofing and shingles.",
                "score": 0.9,
            }],
            online_used=False,
        )


def search_step(question="metal roofs"):
    return {
        "action": "tool",
        "name": "knowledge.search",
        "arguments": {"question": question},
    }


def test_model_investigates_then_drafts():
    client = ScriptedClient(search_step(), GOOD_FINISH)
    knowledge = FakeKnowledge()

    result = LeadAgent(client, knowledge, collection_id="roofing").handle(MESSAGE)

    assert result["mode"] == "model"
    assert result["intent"] == "quote_request"
    assert result["tools_used"] == ["knowledge.search"]
    assert knowledge.questions == [("metal roofs", "roofing")]
    # Sources the agent never retrieved are dropped.
    assert result["sources"] == ["services.txt"]
    # The lead text reaches the model only inside the objective.
    assert json.dumps(MESSAGE) in client.requests[0]["objective"]


def test_unreachable_model_falls_back_to_rules():
    client = ScriptedClient(ToolError("Model connection or response failed"))

    result = LeadAgent(client, FakeKnowledge()).handle(MESSAGE)

    assert result["mode"] == "rules"
    assert result["intent"] == "quote_request"
    assert "metal roofing" in result["draft_reply"]
    assert result["sources"] == ["services.txt"]
    assert "Model connection" in result["fallback_reason"]


def test_invalid_final_answer_falls_back():
    bad = {"action": "finish", "result": {**GOOD_FINISH["result"], "intent": "sell_them_everything"}}
    result = LeadAgent(ScriptedClient(bad), FakeKnowledge()).handle(MESSAGE)

    assert result["mode"] == "rules"
    assert result["fallback_reason"] == "Invalid intent"


def test_forbidden_tool_is_refused():
    shell = {"action": "tool", "name": "shell.run", "arguments": {"command": "pwd"}}
    client = ScriptedClient(shell, shell)

    result = LeadAgent(client, FakeKnowledge()).handle(MESSAGE)

    assert result["mode"] == "rules"
    assert "forbidden tool" in result["fallback_reason"]


def test_runs_without_model_or_knowledge():
    result = LeadAgent(None, FakeKnowledge(fail=True)).handle(MESSAGE)

    assert result["mode"] == "rules"
    assert result["fallback_reason"] == "no model configured"
    assert result["draft_reply"]
    assert result["sources"] == []


def test_memory_tool_only_with_business(tmp_path):
    memory = AgentMemory(tmp_path / "memory.db")
    memory.remember(3, "Analyze assigned lead", "completed", {"intent": "spam"})
    recall = {"action": "tool", "name": "memory.recall", "arguments": {"limit": 2}}
    client = ScriptedClient(recall, search_step(), GOOD_FINISH)

    result = LeadAgent(client, FakeKnowledge(), memory).handle(MESSAGE, business_id=3)

    assert result["tools_used"] == ["memory.recall", "knowledge.search"]
    assert "memory.recall" in client.requests[0]["available_tools"]


@pytest.mark.parametrize("change", [
    {"confidence": 1.5},
    {"confidence": "high"},
    {"priority": "whenever"},
    {"draft_reply": ""},
    {"draft_reply": "x" * 2001},
])
def test_validate_result_rejects(change):
    with pytest.raises(ValueError):
        validate_result({**GOOD_FINISH["result"], **change}, set())


def worker_with(agent, kind="lead:process"):
    proposals, completed = [], []

    def handler(request):
        path = request.url.path
        if path == "/api/agents/heartbeat":
            return httpx.Response(200, json={"status": "online"})
        if path == "/api/workstation/jobs":
            return httpx.Response(200, json={"jobs": [{
                "id": 5, "business_id": 2, "status": "queued",
                "kind": kind, "instructions": {"message": MESSAGE},
            }]})
        if path.endswith("/claim"):
            return httpx.Response(200, json={"status": "working"})
        if path == "/api/approvals/proposals":
            proposals.append(json.loads(request.content))
            return httpx.Response(201, json={"id": 12, "status": "pending"})
        if path.endswith("/complete"):
            completed.append(json.loads(request.content)["result"])
            return httpx.Response(200, json={"status": "completed"})
        return httpx.Response(404)

    worker = WorkstationWorker(
        "http://testserver", "token",
        transport=httpx.MockTransport(handler),
        lead_agent=agent,
    )
    return worker, proposals, completed


def test_worker_files_agent_draft_for_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("GNOME_AGENT_MEMORY_DB", str(tmp_path / "m.db"))
    agent = LeadAgent(ScriptedClient(search_step(), GOOD_FINISH), FakeKnowledge())
    worker, proposals, completed = worker_with(agent)

    outcome = worker.run_once()

    assert outcome["status"] == "completed"
    proposal = proposals[0]
    assert proposal["action"] == "lead:review"
    assert proposal["idempotency_key"] == "lead:process:job:5"
    assert proposal["payload"]["draft_reply"].startswith("Yes, we install")
    assert proposal["payload"]["mode"] == "model"
    assert completed[0]["proposal_id"] == 12
    assert completed[0]["mode"] == "model"


def test_worker_analyze_job_files_no_proposal(tmp_path, monkeypatch):
    monkeypatch.setenv("GNOME_AGENT_MEMORY_DB", str(tmp_path / "m.db"))
    agent = LeadAgent(None, FakeKnowledge())
    worker, proposals, completed = worker_with(agent, kind="lead:analyze")

    worker.run_once()

    assert proposals == []
    assert completed[0]["proposal_id"] is None
    assert completed[0]["mode"] == "rules"


class SequenceWorker:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)

    def run_once(self):
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def test_daemon_backs_off_when_idle_and_resets_after_work():
    worker = SequenceWorker(
        {"status": "idle"},
        httpx.ConnectError("server down"),
        {"status": "idle"},
        {"status": "completed", "job_id": 1, "analysis": {"mode": "model"}},
        {"status": "idle"},
    )
    sleeps, events = [], []

    done = run_forever(
        worker, interval=5, max_interval=15, max_cycles=5,
        sleep=sleeps.append, log=lambda event, **_: events.append(event),
    )

    assert done == 1
    assert sleeps == [5, 10, 15, 5]
    assert "error" in events and events[-1] == "stopped"


def test_daemon_stops_cleanly_on_interrupt():
    worker = SequenceWorker(KeyboardInterrupt())
    events = []

    done = run_forever(worker, log=lambda event, **_: events.append(event))

    assert done == 0
    assert events[-2:] == ["stopping", "stopped"]


def test_model_client_sends_named_user_agent(monkeypatch):
    from app.tools import model_client

    seen = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, *args):
            return json.dumps({"choices": [{"message": {
                "content": '{"action": "finish", "result": {}}'
            }}]}).encode()

    def fake_urlopen(request, timeout):
        seen.update(request.header_items())
        return Response()

    monkeypatch.setattr(model_client.urllib.request, "urlopen", fake_urlopen)

    model_client.ModelClient(base_url="http://model", api_key="k").chat_json("s", {})

    assert seen["User-agent"] == model_client.USER_AGENT
    assert seen["Authorization"] == "Bearer k"
