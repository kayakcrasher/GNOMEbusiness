import httpx

from app.gnomedata import KnowledgeResult
from app.leads import LeadCreate
from app.leadkeeper import process_lead


class FakeGNOMEdataClient:
    def query(
        self,
        question: str,
        collection_id: str = "default",
    ) -> KnowledgeResult:
        return KnowledgeResult(
            question=question,
            collection_id=collection_id,
            answer="We install metal roofing.",
            facts=[],
            evidence=[
                {
                    "board_id": "services:1",
                    "source_name": "services.txt",
                    "text": "We install metal roofing.",
                    "score": 0.95,
                }
            ],
            online_used=False,
        )


def test_process_lead_uses_gnomedata(
    tmp_path,
    monkeypatch,
):
    import app.database as database

    monkeypatch.setattr(
        database,
        "DB_PATH",
        tmp_path / "leadkeeper.db",
    )

    database.initialize_database()

    lead = LeadCreate(
        name="Alice",
        contact="alice@example.com",
        message="Do you install metal roofing?",
    )

    result = process_lead(
        lead,
        collection_id="demo_roofing",
        knowledge_client=FakeGNOMEdataClient(),
    )

    assert result.lead.name == "Alice"
    assert result.knowledge_answer == (
        "We install metal roofing."
    )
    assert "metal roofing" in result.draft_response
    assert result.evidence[0]["source_name"] == (
        "services.txt"
    )


def test_process_lead_drafts_a_reply_when_gnomedata_is_offline(tmp_path, monkeypatch):
    import app.database as database

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "leadkeeper.db")
    database.initialize_database()

    def offline(*args, **kwargs):
        raise httpx.ConnectError("GNOMEdata is offline")

    monkeypatch.setattr(httpx, "post", offline)
    result = process_lead(
        LeadCreate(name="Alice", contact="alice@example.com", message="Can I get a quote?")
    )

    assert result.lead.intent == "quote_request"
    assert result.knowledge_answer is None
    assert result.evidence == []
    assert "estimate" in result.draft_response
    assert result.decision.requires_approval is True
