"""
Tool definitions for the RAG agent.

Two tools are exposed:
  1. search_yearbooks  — semantic search over embedded yearbook chunks (Qdrant)
  2. query_premiums    — structured SQL query over the premiums table (Postgres)

Each tool is expressed both as a Python callable and as an Anthropic tool-use
schema so the orchestrator can pass them directly to the Claude API.
"""

import logging
import os
import re
from typing import Any, Optional

import sqlalchemy
from sqlalchemy import text

from src.ingestion.embedder import Embedder
from src.db import get_engine as _get_engine

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------
# Tool 1: Yearbook semantic search
# ------------------------------------------------------------------

_embedder: Optional[Embedder] = None


def _get_embedder() -> Embedder:
    global _embedder
    if _embedder is None:
        _embedder = Embedder()
    return _embedder


def search_yearbooks(
    query: str,
    top_k: int = 8,
    year_filter: Optional[str] = None,
    section_filter: Optional[str] = None,
    **kwargs,
) -> list[dict]:
    """
    Semantic search over embedded GI Council yearbook chunks.

    Args:
        query: Natural language question or keyword phrase.
        top_k: Number of chunks to return.
        year_filter: Restrict to a specific yearbook year, e.g. "2022-23".
        section_filter: Restrict to a section heading, e.g. "Motor Insurance".

    Returns list of dicts with keys: text, source_file, page_num, year, section, score.
    """
    results = _get_embedder().search(
        query=query,
        top_k=top_k,
        year_filter=year_filter,
        section_filter=section_filter,
    )
    logger.debug(f"search_yearbooks('{query}') → {len(results)} results")
    return results


# Allowed segments for SQL safety
_VALID_SEGMENTS = {
    "Fire", "Marine Total", "Marine Cargo", "Marine Hull", "Engineering",
    "Motor Total", "Motor OD", "Motor TP", "Health", "Aviation",
    "Liability", "Personal Accident", "All Other Misc", "Grand Total",
}

_VALID_INSURER_TYPES = {"General", "Standalone Health", "Specialised"}


def query_premiums(
    insurer: Optional[str] = None,
    segment: Optional[str] = None,
    year: Optional[int] = None,
    month: Optional[int] = None,
    insurer_type: Optional[str] = None,
    metric: str = "gross_premium_crore",
    limit: int = 50,
) -> list[dict]:
    """
    Query the structured premiums table for numerical insurance data.

    Args:
        insurer: Filter by insurer name (partial, case-insensitive).
        segment: Filter by segment name (exact match from valid list).
        year: Calendar year, e.g. 2026.
        month: Month number 1-12.
        insurer_type: 'General', 'Standalone Health', or 'Specialised'.
        metric: Column to return — 'gross_premium_crore', 'growth_pct', or 'market_pct'.
        limit: Max rows to return.

    Returns list of dicts with premium records.
    """
    if metric not in ("gross_premium_crore", "growth_pct", "market_pct"):
        metric = "gross_premium_crore"

    conditions = []
    params: dict[str, Any] = {}

    if insurer:
        conditions.append("LOWER(insurer) LIKE :insurer")
        params["insurer"] = f"%{insurer.lower()}%"

    if segment:
        if segment not in _VALID_SEGMENTS:
            return [{"error": f"Unknown segment '{segment}'. Valid: {sorted(_VALID_SEGMENTS)}"}]
        conditions.append("segment = :segment")
        params["segment"] = segment

    if year is not None:
        conditions.append("year = :year")
        params["year"] = year

    if month is not None:
        conditions.append("month = :month")
        params["month"] = month

    if insurer_type:
        if insurer_type not in _VALID_INSURER_TYPES:
            return [{"error": f"Unknown insurer_type '{insurer_type}'. Valid: {sorted(_VALID_INSURER_TYPES)}"}]
        conditions.append("insurer_type = :insurer_type")
        params["insurer_type"] = insurer_type

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    # Parameterised limit — safe because we validate it
    params["limit"] = min(limit, 200)

    sql = text(
        f"SELECT year, month, fiscal_year, insurer, insurer_type, segment, "
        f"gross_premium_crore, growth_pct, market_pct "
        f"FROM premiums {where} "
        f"ORDER BY year DESC, month DESC, {metric} DESC NULLS LAST "
        f"LIMIT :limit"
    )

    with _get_engine().connect() as conn:
        rows = conn.execute(sql, params).mappings().all()

    results = [dict(r) for r in rows]
    logger.debug(f"query_premiums() → {len(results)} rows")
    return results


# ------------------------------------------------------------------
# OpenAI tool-use schemas
# ------------------------------------------------------------------

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "search_yearbooks",
            "description": (
                "Semantic search over GI Council annual yearbook content. "
                "Use this for qualitative questions about insurance regulations, "
                "industry trends, definitions, historical analysis, and explanations. "
                "Returns relevant text passages with source page references."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Natural language search query.",
                    },
                    "year_filter": {
                        "type": "string",
                        "description": "Restrict results to a specific yearbook, e.g. '2022-23'. Omit to search all years.",
                    },
                    "section_filter": {
                        "type": "string",
                        "description": (
                            "Restrict to a specific section, e.g. 'Motor Insurance', "
                            "'Health Insurance', 'Reinsurance', 'Claims Data'. Omit to search all sections."
                        ),
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_premiums",
            "description": (
                "Query the structured premiums database for numerical data from "
                "GI Council monthly segment reports. Use this for specific numbers: "
                "premium amounts, growth rates, market share, insurer comparisons. "
                "All figures are cumulative year-to-date for the given month."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "insurer": {
                        "type": "string",
                        "description": "Partial insurer name to filter on, e.g. 'HDFC', 'Star Health'.",
                    },
                    "segment": {
                        "type": "string",
                        "description": (
                            "Insurance segment. One of: Fire, Marine Total, Marine Cargo, Marine Hull, "
                            "Engineering, Motor Total, Motor OD, Motor TP, Health, Aviation, "
                            "Liability, Personal Accident, All Other Misc, Grand Total."
                        ),
                    },
                    "year": {
                        "type": "integer",
                        "description": "Calendar year, e.g. 2026.",
                    },
                    "month": {
                        "type": "integer",
                        "description": "Month number 1-12.",
                    },
                    "insurer_type": {
                        "type": "string",
                        "description": "One of: General, Standalone Health, Specialised.",
                    },
                    "metric": {
                        "type": "string",
                        "description": (
                            "Which metric to sort by: 'gross_premium_crore' (default), "
                            "'growth_pct', or 'market_pct'."
                        ),
                        "enum": ["gross_premium_crore", "growth_pct", "market_pct"],
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max rows to return (default 50, max 200).",
                    },
                },
            },
        },
    },
]


# ------------------------------------------------------------------
# Dispatch helper — called by the orchestrator
# ------------------------------------------------------------------

TOOL_FN_MAP = {
    "search_yearbooks": search_yearbooks,
    "query_premiums": query_premiums,
}


def _sanitise_inputs(name: str, inputs: dict) -> dict:
    """
    Groq/LLaMA sometimes passes wrong types (e.g. top_k as "5" instead of 5,
    or optional strings as the literal "None"). Clean them up before dispatch.
    """
    cleaned = {}
    for k, v in inputs.items():
        # Convert string "None" / "null" to Python None
        if isinstance(v, str) and v.lower() in ("none", "null", ""):
            cleaned[k] = None
        else:
            cleaned[k] = v

    # Coerce known integer fields
    for int_field in ("top_k", "year", "month", "limit"):
        if int_field in cleaned and cleaned[int_field] is not None:
            try:
                cleaned[int_field] = int(cleaned[int_field])
            except (ValueError, TypeError):
                cleaned.pop(int_field)

    return cleaned


def dispatch_tool(name: str, inputs: dict) -> Any:
    fn = TOOL_FN_MAP.get(name)
    if fn is None:
        return {"error": f"Unknown tool '{name}'"}
    return fn(**_sanitise_inputs(name, inputs))
