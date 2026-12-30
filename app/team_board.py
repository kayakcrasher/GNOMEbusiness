"""Team board: a shared space where a business's agents coordinate.

Agents post what they are working on, what they found and what is
blocked, and read each other's posts before starting work. The board is
quiet (nothing notifies the owner) but never hidden: the business owner
can always read it, and post to it, with their owner API key.

Agent routes:  GET/POST /api/agents/board   (Bearer token, board:read / board:write)
Owner routes:  GET/POST /api/board          (X-API-Key)

Posts are scoped to one business. Agents cannot edit or delete posts,
so the board is also a record of what the agents said to each other.
"""

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from app.agent_gateway import authorize, bearer_token
from app.database import connect, initialize
from app.security import authenticate

KINDS = ("note", "claim", "done", "blocked", "question", "answer")
MAX_BODY = 4000
MAX_LIST = 100

agent_router = APIRouter(prefix="/api/agents/board", tags=["Team Board"])
owner_router = APIRouter(prefix="/api/board", tags=["Team Board"])


def migrate():
    initialize()
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS board_posts (
                id INTEGER PRIMARY KEY,
                business_id INTEGER NOT NULL,
                author_kind TEXT NOT NULL
                    CHECK (author_kind IN ('agent', 'owner')),
                author_id INTEGER,
                author_name TEXT NOT NULL,
                topic TEXT NOT NULL,
                kind TEXT NOT NULL,
                body TEXT NOT NULL,
                reply_to INTEGER,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (business_id) REFERENCES businesses(id),
                FOREIGN KEY (reply_to) REFERENCES board_posts(id)
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_board_business_topic
            ON board_posts(business_id, topic, id)
        """)


class PostCreate(BaseModel):
    topic: str = Field(min_length=1, max_length=80)
    kind: str = "note"
    body: str = Field(min_length=1, max_length=MAX_BODY)
    reply_to: int | None = Field(default=None, gt=0)


def create_post(business_id, author_kind, author_id, author_name, data):
    if data.kind not in KINDS:
        raise HTTPException(422, f"kind must be one of {', '.join(KINDS)}")

    topic = data.topic.strip().lower()
    body = data.body.strip()

    if not topic or not body:
        raise HTTPException(422, "topic and body are required")

    migrate()

    with connect() as db:
        if data.reply_to is not None:
            parent = db.execute(
                "SELECT id FROM board_posts WHERE id = ? AND business_id = ?",
                (data.reply_to, business_id),
            ).fetchone()
            if parent is None:
                raise HTTPException(404, "Post to reply to not found")

        cursor = db.execute(
            """
            INSERT INTO board_posts
            (business_id, author_kind, author_id, author_name,
             topic, kind, body, reply_to)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (business_id, author_kind, author_id, author_name,
             topic, data.kind, body, data.reply_to),
        )
        post_id = cursor.lastrowid

    return {"id": post_id, "topic": topic, "kind": data.kind}


def list_posts(business_id, topic=None, since_id=0, limit=50):
    migrate()
    limit = max(1, min(limit, MAX_LIST))
    where = "business_id = ? AND id > ?"
    params = [business_id, since_id]

    if topic:
        where += " AND topic = ?"
        params.append(topic.strip().lower())

    with connect() as db:
        if since_id:
            # Polling for new posts: oldest first.
            rows = db.execute(
                f"SELECT * FROM board_posts WHERE {where} ORDER BY id ASC LIMIT ?",
                (*params, limit),
            ).fetchall()
        else:
            # First look: the latest posts, shown oldest first.
            rows = db.execute(
                f"SELECT * FROM board_posts WHERE {where} ORDER BY id DESC LIMIT ?",
                (*params, limit),
            ).fetchall()[::-1]

    posts = [
        {key: row[key] for key in (
            "id", "author_kind", "author_name", "topic", "kind",
            "body", "reply_to", "created_at",
        )}
        for row in rows
    ]
    return {
        "posts": posts,
        "last_id": posts[-1]["id"] if posts else since_id,
    }


@agent_router.get("")
def agent_read(
    topic: str | None = None,
    since_id: int = Query(default=0, ge=0),
    limit: int = 50,
    authorization: str | None = Header(default=None),
):
    agent = authorize(bearer_token(authorization), "board:read")
    return list_posts(agent["business_id"], topic, since_id, limit)


@agent_router.post("", status_code=201)
def agent_post(
    data: PostCreate,
    authorization: str | None = Header(default=None),
):
    agent = authorize(bearer_token(authorization), "board:write")
    return create_post(
        agent["business_id"], "agent", agent["agent_id"], agent["name"], data
    )


@owner_router.get("")
def owner_read(
    topic: str | None = None,
    since_id: int = Query(default=0, ge=0),
    limit: int = 50,
    x_api_key: str | None = Header(default=None),
):
    return list_posts(authenticate(x_api_key), topic, since_id, limit)


@owner_router.post("", status_code=201)
def owner_post(
    data: PostCreate,
    x_api_key: str | None = Header(default=None),
):
    return create_post(authenticate(x_api_key), "owner", None, "owner", data)
