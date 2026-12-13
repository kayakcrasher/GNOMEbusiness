
"""GNOMEdata API application."""

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app import knowledge
from app.config import settings

app = FastAPI(
    title="GNOMEdata API",
    description=(
        "A document-grounded knowledge assistant "
        "for small businesses."
    ),
    version="0.1.0",
)


@app.get("/", tags=["system"])
def root() -> dict[str, str]:
    """Return basic service information."""
    return {
        "name": "GNOMEdata",
        "status": "prototype",
        "message": "Welcome to the GNOMEdata API.",
    }


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    """Check whether the API is responding."""
    return {"status": "ok"}


# --- Knowledge API -------------------------------------------------------
MAX_TEXT_CHARS = settings.max_upload_mb * 1024 * 1024


class DocumentIn(BaseModel):
    source_name: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    collection_id: str = "default"


class QueryIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    collection_id: str = "default"
    allow_online: bool = False
    limit: int = Field(default=3, ge=1, le=20)


@app.post("/api/documents", status_code=201, tags=["knowledge"])
def add_document(document: DocumentIn) -> dict:
    """Cut, grade and store a text document in a collection.

    Sending the same source_name again replaces the earlier version.
    """
    try:
        return knowledge.ingest(
            document.collection_id,
            document.source_name,
            document.text,
            embedder=knowledge.default_embedder(),
        )
    except knowledge.KnowledgeError as error:
        raise HTTPException(422, str(error)) from error
    except httpx.HTTPError as error:
        raise HTTPException(
            502, f"Embedding service failed: {error}"
        ) from error


@app.post("/api/query", tags=["knowledge"])
def query_knowledge(request: QueryIn) -> dict:
    """Answer a question from a collection's documents, with evidence."""
    try:
        return knowledge.query(
            request.question,
            collection_id=request.collection_id,
            allow_online=request.allow_online,
            limit=request.limit,
            embedder=knowledge.default_embedder(),
        )
    except knowledge.KnowledgeError as error:
        raise HTTPException(422, str(error)) from error
