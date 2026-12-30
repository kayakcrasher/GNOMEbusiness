import pytest
from fastapi.testclient import TestClient

from app.agent_gateway import provision_agent
from app.database import connect, initialize
from app.main import app
from app.security import create_key

client = TestClient(app, base_url="https://testserver")

BOARD = ["board:read", "board:write"]


@pytest.fixture
def org(tmp_path, monkeypatch):
    monkeypatch.setenv("GNOME_DB_PATH", str(tmp_path / "board.db"))
    monkeypatch.setenv("GNOME_ENV", "production")
    monkeypatch.setenv("GNOME_ENFORCE_AUTH", "1")
    initialize()

    with connect() as db:
        oak = db.execute("INSERT INTO businesses(name) VALUES ('Oak')").lastrowid
        elm = db.execute("INSERT INTO businesses(name) VALUES ('Elm')").lastrowid

    return {
        "lead": provision_agent(oak, "Leadkeeper", BOARD)["token"],
        "outreach": provision_agent(oak, "Outreach", BOARD)["token"],
        "reader": provision_agent(oak, "Reader", ["board:read"])["token"],
        "none": provision_agent(oak, "NoBoard", ["jobs:work"])["token"],
        "stranger": provision_agent(elm, "Stranger", BOARD)["token"],
        "owner": create_key(oak),
        "other_owner": create_key(elm),
    }


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def post(token, **body):
    return client.post("/api/agents/board", headers=bearer(token),
                       json={"topic": "leads", "body": "hello", **body})


def test_agents_share_posts(org):
    first = post(org["lead"], kind="claim", body="Taking lead 7")
    assert first.status_code == 201
    assert first.json()["kind"] == "claim"

    reply = post(org["outreach"], kind="answer", body="OK, I'll skip 7",
                 reply_to=first.json()["id"])
    assert reply.status_code == 201

    posts = client.get("/api/agents/board", headers=bearer(org["lead"])).json()["posts"]
    assert [(p["author_name"], p["kind"]) for p in posts] == [
        ("Leadkeeper", "claim"), ("Outreach", "answer")]
    assert posts[1]["reply_to"] == posts[0]["id"]


def test_owner_can_always_read_and_post(org):
    post(org["lead"], body="Found a duplicate lead")

    owner = {"X-API-Key": org["owner"]}
    posts = client.get("/api/board", headers=owner).json()["posts"]
    assert [p["body"] for p in posts] == ["Found a duplicate lead"]

    assert client.post("/api/board", headers=owner, json={
        "topic": "leads", "kind": "note", "body": "Pause outreach until Monday",
    }).status_code == 201

    seen = client.get("/api/agents/board", headers=bearer(org["outreach"])).json()["posts"]
    assert seen[-1]["author_kind"] == "owner"


def test_scopes_are_enforced(org):
    assert post(org["none"]).status_code == 403
    assert post(org["reader"]).status_code == 403
    assert client.get("/api/agents/board",
                      headers=bearer(org["reader"])).status_code == 200
    assert client.get("/api/agents/board").status_code == 401


def test_agents_cannot_use_owner_routes(org):
    assert client.get("/api/board", headers=bearer(org["lead"])).status_code == 401


def test_businesses_are_isolated(org):
    mine = post(org["lead"], body="Oak only").json()["id"]

    assert client.get("/api/agents/board",
                      headers=bearer(org["stranger"])).json()["posts"] == []
    assert client.get("/api/board",
                      headers={"X-API-Key": org["other_owner"]}).json()["posts"] == []
    assert post(org["stranger"], reply_to=mine).status_code == 404


def test_polling_with_since_id_and_topic_filter(org):
    ids = [post(org["lead"], topic=topic, body=f"post {n}").json()["id"]
           for n, topic in enumerate(["leads", "outreach", "leads", "LEADS"])]

    first = client.get("/api/agents/board", headers=bearer(org["lead"]),
                       params={"topic": "leads"}).json()
    assert [p["id"] for p in first["posts"]] == [ids[0], ids[2], ids[3]]

    newer = client.get("/api/agents/board", headers=bearer(org["lead"]),
                       params={"since_id": ids[1]}).json()
    assert [p["id"] for p in newer["posts"]] == ids[2:]
    assert newer["last_id"] == ids[3]


def test_latest_posts_shown_oldest_first(org):
    ids = [post(org["lead"], body=f"p{n}").json()["id"] for n in range(5)]

    data = client.get("/api/agents/board", headers=bearer(org["lead"]),
                      params={"limit": 2}).json()

    assert [p["id"] for p in data["posts"]] == ids[3:]


@pytest.mark.parametrize("change", [
    {"kind": "shout"},
    {"body": "x" * 4001},
    {"body": "   "},
    {"topic": ""},
])
def test_bad_posts_rejected(org, change):
    assert post(org["lead"], **change).status_code == 422
