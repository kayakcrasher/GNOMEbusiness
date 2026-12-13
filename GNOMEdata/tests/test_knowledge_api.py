import dataclasses

import pytest
from fastapi.testclient import TestClient

from app import knowledge
from app.main import app
from app.rag.embeddings import StaticEmbedder

SERVICES = (
    "Summit Roofing installs metal roofing and asphalt shingles. "
    "We offer free inspections within 48 hours across Boulder County."
)
HOURS = (
    "Our office is open Monday to Friday, 8am to 5pm. "
    "Emergency leak repair is available on weekends."
)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(
        knowledge,
        "settings",
        dataclasses.replace(knowledge.settings, data_dir=str(tmp_path)),
    )
    monkeypatch.setattr(knowledge, "default_embedder", lambda: None)
    return TestClient(app)


def add(client, source, text, collection="roofing"):
    response = client.post("/api/documents", json={
        "collection_id": collection,
        "source_name": source,
        "text": text,
    })
    assert response.status_code == 201, response.text
    return response.json()


def test_query_matches_gnomeagents_contract(client):
    add(client, "services.txt", SERVICES)
    add(client, "hours.txt", HOURS)

    response = client.post("/api/query", json={
        "question": "Do you install metal roofs?",
        "collection_id": "roofing",
        "allow_online": False,
    })

    assert response.status_code == 200
    data = response.json()
    assert set(data) == {
        "question", "collection_id", "answer",
        "facts", "evidence", "online_used",
    }
    assert data["online_used"] is False
    assert "metal roofing" in data["answer"]
    assert data["evidence"][0]["source_name"] == "services.txt"
    assert {"board_id", "text", "score"} <= set(data["evidence"][0])


def test_unknown_collection_has_empty_answer(client):
    data = client.post("/api/query", json={
        "question": "Do you fix gutters?",
        "collection_id": "nothing-here",
    }).json()

    assert data["answer"] == ""
    assert data["evidence"] == []


def test_collections_are_separate(client):
    add(client, "services.txt", SERVICES, collection="roofing")

    data = client.post("/api/query", json={
        "question": "metal roofing",
        "collection_id": "bakery",
    }).json()

    assert data["evidence"] == []


def test_reingest_replaces_document(client):
    add(client, "services.txt", SERVICES)
    add(client, "services.txt", "We now only do gutter cleaning in Denver.")

    data = client.post("/api/query", json={
        "question": "metal roofing",
        "collection_id": "roofing",
    }).json()

    assert data["evidence"] == []


def test_invalid_collection_rejected(client):
    response = client.post("/api/query", json={
        "question": "hello",
        "collection_id": "../etc",
    })

    assert response.status_code == 422


def test_vector_search_used_when_embedder_present(tmp_path):
    question = "When can you come out?"
    embedder = StaticEmbedder({
        question: [1.0, 0.0],
        SERVICES: [1.0, 0.1],
        HOURS: [0.0, 1.0],
    })

    for name, text in (("services.txt", SERVICES), ("hours.txt", HOURS)):
        knowledge.ingest("roofing", name, text, embedder, str(tmp_path))

    data = knowledge.query(
        question, "roofing", embedder=embedder, data_dir=str(tmp_path),
    )

    assert data["evidence"][0]["source_name"] == "services.txt"
