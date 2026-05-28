from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from typing import Optional
from openai import RateLimitError, AuthenticationError

from src.agent.orchestrator import RAGOrchestrator

router = APIRouter()

# Lazy-init so import doesn't fail if env vars aren't set at test time
_orchestrator: Optional[RAGOrchestrator] = None


def _get_orchestrator() -> RAGOrchestrator:
    global _orchestrator
    if _orchestrator is None:
        _orchestrator = RAGOrchestrator()
    return _orchestrator


# ------------------------------------------------------------------
# Request / response models
# ------------------------------------------------------------------

class QueryRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=2000)


class CitationOut(BaseModel):
    source_type: str
    reference: str
    snippet: Optional[str] = None


class QueryResponse(BaseModel):
    answer: str
    citations: list[CitationOut]
    tool_calls_made: list[str]


# ------------------------------------------------------------------
# Endpoints
# ------------------------------------------------------------------

@router.post("/query", response_model=QueryResponse)
def query(req: QueryRequest) -> QueryResponse:
    """
    Ask a question about GI Council data.

    Routes to yearbook semantic search and/or the structured premium database
    via an agentic tool-use loop.
    """
    try:
        result = _get_orchestrator().run(req.question)
    except RateLimitError:
        raise HTTPException(
            status_code=429,
            detail="Groq rate limit hit. Wait a moment and try again, or check console.groq.com.",
        )
    except AuthenticationError:
        raise HTTPException(status_code=401, detail="Invalid GROQ_API_KEY. Check .env.")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    return QueryResponse(
        answer=result.answer,
        citations=[
            CitationOut(
                source_type=c.source_type,
                reference=c.reference,
                snippet=c.snippet,
            )
            for c in result.citations
        ],
        tool_calls_made=result.tool_calls_made,
    )


@router.get("/segments")
def list_segments() -> dict:
    """Return the valid segment names for use in premium queries."""
    from src.agent.tools import _VALID_SEGMENTS
    return {"segments": sorted(_VALID_SEGMENTS)}


@router.get("/ingestion/status")
def ingestion_status() -> dict:
    """Show what data has been ingested."""
    from sqlalchemy import text
    from src.db import get_engine

    with get_engine().connect() as conn:
        yearbooks = conn.execute(
            text("SELECT source_file, chunk_count, ingested_at FROM ingestion_log ORDER BY ingested_at")
        ).mappings().all()

        premium_months = conn.execute(
            text("SELECT year, month, COUNT(*) as records FROM premiums GROUP BY year, month ORDER BY year, month")
        ).mappings().all()

    return {
        "yearbooks": [dict(r) for r in yearbooks],
        "premium_months": [dict(r) for r in premium_months],
    }
