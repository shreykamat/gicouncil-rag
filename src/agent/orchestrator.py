"""
RAG agent orchestrator (OpenAI tool-use).

Loop:
  1. User sends a question.
  2. GPT decides which tool(s) to call (search_yearbooks / query_premiums).
  3. Tools execute; results are fed back as tool messages.
  4. GPT synthesises a final answer.
"""

import json
import logging
import os
from dataclasses import dataclass, field
from typing import Optional

from openai import OpenAI

from src.agent.tools import TOOL_SCHEMAS, dispatch_tool

logger = logging.getLogger(__name__)

MODEL = "llama-3.3-70b-versatile"
MAX_TOKENS = 2048
MAX_TOOL_ROUNDS = 6

SYSTEM_PROMPT = """You are an expert analyst for the General Insurance Council (GI Council) of India.
You have access to two data sources:

1. **Yearbook Search** — qualitative content from GI Council annual yearbooks (2019-20 to 2023-24).
   Use this for: regulations, policy context, definitions, trend analysis, industry overviews.

2. **Premium Database** — structured numerical data from monthly segment reports.
   Use this for: specific premium figures, growth rates, market share, insurer comparisons.

Guidelines:
- Always cite your sources (yearbook year + page number, or report month/year).
- For numerical questions, prefer the premium database for precision.
- For context or "why" questions, search the yearbooks.
- When comparing multiple insurers or time periods, use multiple tool calls.
- Format numbers in Indian convention (crores) when relevant.
- If data is insufficient, say so clearly rather than guessing.
"""


@dataclass
class Citation:
    source_type: str    # "yearbook" or "premium_db"
    reference: str      # e.g. "GIC_Yearbook_2022-23.pdf p.42" or "January 2026 report"
    snippet: Optional[str] = None


@dataclass
class AgentResponse:
    answer: str
    citations: list[Citation] = field(default_factory=list)
    tool_calls_made: list[str] = field(default_factory=list)


class RAGOrchestrator:
    """
    Stateless orchestrator: each call to `run` is an independent query.
    """

    def __init__(self, api_key: Optional[str] = None):
        self.client = OpenAI(
            api_key=api_key or os.environ["GROQ_API_KEY"],
            base_url="https://api.groq.com/openai/v1",
        )

    def run(self, question: str) -> AgentResponse:
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": question},
        ]
        tool_calls_made: list[str] = []
        citations: list[Citation] = []

        for round_num in range(MAX_TOOL_ROUNDS):
            logger.info(f"Agent round {round_num + 1}")

            response = self.client.chat.completions.create(
                model=MODEL,
                max_tokens=MAX_TOKENS,
                tools=TOOL_SCHEMAS,
                messages=messages,
            )

            msg = response.choices[0].message
            messages.append(msg)

            if response.choices[0].finish_reason == "stop":
                return AgentResponse(
                    answer=msg.content or "",
                    citations=citations,
                    tool_calls_made=tool_calls_made,
                )

            if response.choices[0].finish_reason != "tool_calls":
                return AgentResponse(
                    answer=msg.content or "Unable to answer.",
                    citations=citations,
                    tool_calls_made=tool_calls_made,
                )

            # Execute each tool call
            for tc in msg.tool_calls:
                tool_name = tc.function.name
                tool_input = json.loads(tc.function.arguments)
                tool_calls_made.append(tool_name)

                logger.info(f"  Calling '{tool_name}' with {tool_input}")
                result = dispatch_tool(tool_name, tool_input)

                # Collect citations
                if tool_name == "search_yearbooks" and isinstance(result, list):
                    for item in result:
                        citations.append(Citation(
                            source_type="yearbook",
                            reference=f"{item.get('source_file', '')} p.{item.get('page_num', '?')}",
                            snippet=item.get("text", "")[:200],
                        ))
                elif tool_name == "query_premiums" and isinstance(result, list):
                    seen = set()
                    for row in result[:3]:
                        key = (row.get("year"), row.get("month"))
                        if key not in seen:
                            seen.add(key)
                            citations.append(Citation(
                                source_type="premium_db",
                                reference=f"Monthly report {_month_name(row.get('month'))} {row.get('year')}",
                            ))

                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(result, default=str),
                })

        return AgentResponse(
            answer="I was unable to fully answer this question within the allowed tool-call budget.",
            citations=citations,
            tool_calls_made=tool_calls_made,
        )


_MONTHS = ["", "January", "February", "March", "April", "May", "June",
           "July", "August", "September", "October", "November", "December"]


def _month_name(month: Optional[int]) -> str:
    if month and 1 <= month <= 12:
        return _MONTHS[month]
    return str(month or "")
