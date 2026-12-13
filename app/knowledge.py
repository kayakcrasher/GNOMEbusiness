"""Knowledge service: ingest documents and answer questions per collection.

Each collection is its own Lumber Yard database under
``<data_dir>/collections/<collection_id>.db``.

Retrieval is lexical by default. When HUGGINGFACE_TOKEN is set, boards are
also embedded and questions are answered by vector search first, with
lexical search as the fallback.

Answers are extractive: the best-matching passage, trimmed. No language
model is involved, so an answer is never more than what a document says.
"""

import re
from pathlib import Path

import httpx

from app.config import settings
from app.rag.boards import Log
from app.rag.embeddings import Embedder
from app.rag.huggingface_embedder import (
    HuggingFaceConfig,
    HuggingFaceEmbedder,
)
from app.rag.pipeline import MillPipeline
from app.rag.yard import LumberYard, SearchResult

COLLECTION_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
ANSWER_CHARS = 600

STOPWORDS = frozenset("""
a an and are as at be but by can could do does for from had has have
how i if in is it its me my of on or our please so that the their them
then there they this to us was we what when where which who why will
with would you your
""".split())


class KnowledgeError(ValueError):
    """A request the knowledge service cannot fulfil."""


def default_embedder() -> Embedder | None:
    """Use Hugging Face embeddings when a token is configured."""
    try:
        return HuggingFaceEmbedder(HuggingFaceConfig.from_env())
    except ValueError:
        return None


def collection_path(collection_id: str, data_dir: str | None = None) -> Path:
    if not COLLECTION_ID.match(collection_id):
        raise KnowledgeError(
            "collection_id must be 1-64 letters, digits, '-' or '_'."
        )
    root = Path(data_dir or settings.data_dir)
    return root / "collections" / f"{collection_id}.db"


def log_id_for(source_name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", source_name).strip("-")
    if not slug:
        raise KnowledgeError("source_name must contain letters or digits.")
    return slug[:120]


def ingest(
    collection_id: str,
    source_name: str,
    text: str,
    embedder: Embedder | None = None,
    data_dir: str | None = None,
) -> dict:
    """Store a document in a collection, replacing an earlier version."""

    if not text.strip():
        raise KnowledgeError("text cannot be empty.")

    log = Log(
        log_id=log_id_for(source_name),
        source_name=source_name,
        text=text,
    )

    with LumberYard(collection_path(collection_id, data_dir)) as yard:
        yard.remove_log(log.log_id)
        report = MillPipeline(
            yard,
            embedder,
            board_size=settings.chunk_size,
            overlap=settings.chunk_overlap,
        ).process(log)

    return {
        "collection_id": collection_id,
        "source_name": source_name,
        "log_id": log.log_id,
        "boards": report.total,
        "accepted": report.accepted,
        "review": report.review,
        "rejected": report.rejected,
        "embedded": report.embedded,
    }


def _keywords(question: str) -> str:
    words = re.findall(r"[\w'-]+", question.casefold())
    kept = [word for word in words if word not in STOPWORDS]
    return " ".join(kept or words)


def _answer_from(result: SearchResult) -> str:
    text = " ".join(result.board.text.split())
    if len(text) <= ANSWER_CHARS:
        return text
    cut = text.rfind(" ", 0, ANSWER_CHARS)
    return text[: cut if cut > 0 else ANSWER_CHARS] + "…"


def query(
    question: str,
    collection_id: str = "default",
    allow_online: bool = False,
    limit: int = 3,
    embedder: Embedder | None = None,
    data_dir: str | None = None,
) -> dict:
    """Answer a question from one collection's documents."""

    if not question.strip():
        raise KnowledgeError("question cannot be empty.")

    results: list[SearchResult] = []
    path = collection_path(collection_id, data_dir)

    if path.exists():
        with LumberYard(path) as yard:
            if embedder is not None:
                try:
                    results = yard.vector_search(
                        embedder.embed(question),
                        limit=limit,
                        minimum_similarity=0.3,
                        include_review=True,
                    )
                except (httpx.HTTPError, ValueError, KeyError):
                    results = []

            if not results:
                results = yard.search(
                    _keywords(question),
                    limit=limit,
                    include_review=True,
                )

    return {
        "question": question,
        "collection_id": collection_id,
        # Online lookup is not implemented; answers come only from documents.
        "online_used": False,
        "answer": _answer_from(results[0]) if results else "",
        "facts": [],
        "evidence": [
            {
                "board_id": result.board.board_id,
                "source_name": result.board.source_name,
                "text": result.board.text,
                "score": round(result.score, 4),
            }
            for result in results
        ],
    }
