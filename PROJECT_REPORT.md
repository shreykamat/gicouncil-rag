# GI Council RAG — Project Report

**Project:** Retrieval-Augmented Generation (RAG) System for Indian General Insurance Data  
**Domain:** Insurance Analytics / NLP / Data Engineering  
**Stack:** Python · FastAPI · Streamlit · PostgreSQL · Qdrant · Docker · AWS  
**LLM:** Groq (Llama 3.3 70B) · Embeddings: fastembed (BAAI/bge-small-en-v1.5)

---

## 1. Problem Statement

The General Insurance Council (GI Council) of India is the apex body representing all
non-life insurance companies in the country. It publishes two types of data:

1. **Annual Yearbooks (PDF)** — 100–200 page narrative reports covering industry trends,
   policy context, segment analysis, regulatory updates, and historical data. Published for
   each fiscal year (e.g., 2019-20 through 2023-24).

2. **Monthly Segment Reports (Excel)** — Structured tables showing gross premium collected
   by every insurer, broken down by 14 insurance segments (Motor, Health, Fire, Marine, etc.)
   for every calendar month.

**The challenge:** This data is siloed across dozens of files in two incompatible formats
(unstructured PDFs and structured Excel sheets). An analyst wanting to answer a question like
*"What was Star Health's market share in Health insurance in January 2026 and how has it
trended over the year?"* would have to manually search PDFs and cross-reference Excel files.

**The solution:** A conversational RAG system that allows users to ask natural language
questions and receive precise, cited answers — drawing from both data sources automatically.

---

## 2. Data

### 2.1 Yearbook PDFs

| File | Fiscal Year | Pages (approx.) |
|---|---|---|
| GIC_Yearbook_2019-20.pdf | FY 2019-20 | ~160 |
| GIC_Yearbook_2020-21.pdf | FY 2020-21 | ~170 |
| GIC_Yearbook_2021-22.pdf | FY 2021-22 | ~180 |
| GIC_Yearbook_2022-23.pdf | FY 2022-23 | ~175 |
| GIC_Yearbook_2023-24.pdf | FY 2023-24 | ~165 |

Each PDF contains a mix of:
- Narrative text (industry overviews, regulatory summaries, trend analysis)
- Embedded tables (premium data, claims ratios, penetration statistics)
- Charts and infographics (not processed — image-only content)

After parsing and chunking, the 5 PDFs produced **4,699 vector embeddings** stored in Qdrant.

### 2.2 Monthly Excel Reports

| Coverage | Files |
|---|---|
| October 2025 – February 2026 | 5 files (`segment_october_2025.xlsx` … `segment_february_2026.xlsx`) |

Each Excel file contains a sheet called **"Segmentwise Report"** with:
- **~34 insurers** (rows): Grouped into General, Standalone Health, and Specialised
- **14 segments** (columns): Fire, Marine Total, Marine Cargo, Marine Hull, Engineering,
  Motor Total, Motor OD, Motor TP, Health, Aviation, Liability, Personal Accident,
  All Other Misc, Grand Total
- **Metrics per insurer**: Gross Premium (₹ Crore), YoY Growth %, Market Share %

After parsing all 5 files: **2,380 structured rows** stored in PostgreSQL.

---

## 3. System Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        User Interface                            │
│                    Streamlit (port 8501)                         │
└────────────────────────────┬────────────────────────────────────┘
                             │ HTTP POST /api/v1/query
┌────────────────────────────▼────────────────────────────────────┐
│                        FastAPI Backend                           │
│                        (port 8000)                               │
└────────────────────────────┬────────────────────────────────────┘
                             │
┌────────────────────────────▼────────────────────────────────────┐
│                      RAG Orchestrator                            │
│            Groq API → Llama-3.3-70b-versatile                   │
│              Agentic Tool-Use Loop (max 6 rounds)                │
└──────────────┬──────────────────────────────┬───────────────────┘
               │                              │
┌──────────────▼──────────┐      ┌────────────▼──────────────────┐
│   Tool 1: search_       │      │   Tool 2: query_premiums       │
│   yearbooks             │      │   Parameterised SQL            │
│   Semantic search via   │      │   against PostgreSQL           │
│   fastembed + Qdrant    │      │   premiums table               │
└──────────────┬──────────┘      └────────────┬──────────────────┘
               │                              │
┌──────────────▼──────────┐      ┌────────────▼──────────────────┐
│    Qdrant Vector DB      │      │       PostgreSQL Database      │
│    4,699 embeddings      │      │       2,380 premium rows       │
│    (384-dim vectors)     │      │       (structured data)        │
└─────────────────────────┘      └───────────────────────────────┘
```

---

## 4. Ingestion Pipeline

The ingestion pipeline transforms raw files into queryable data stores. It is the foundation
on which everything else depends.

### 4.1 PDF Parser (`src/ingestion/pdf_parser.py`)

**Purpose:** Convert GI Council yearbook PDFs into small, semantically coherent text chunks
ready for embedding.

**Key design decisions:**

*1. Separate handling for text and tables*  
PDFs contain two types of content with different extraction strategies:
- **Narrative text** is extracted with `pdfplumber.extract_text()` and split into overlapping
  chunks using paragraph-aware splitting.
- **Tables** are extracted with `pdfplumber.extract_tables()` and converted to natural
  language row descriptions (e.g., `"Insurer: HDFC Ergo | Segment: Motor | Premium: 4521.3"`).
  Converting tables to text — rather than CSV — improves retrieval because the LLM receives
  readable context rather than raw delimited data.

*2. Chunking strategy*  
Chunks are capped at 512 characters with 64-character overlap. The splitter tries paragraph
boundaries first (`\n\n`), then sentence boundaries (`. `), ensuring semantic units are
preserved wherever possible. Chunks under 50 characters are discarded (page numbers, headers).

*3. Rich metadata on every chunk*  
Each `Chunk` object carries:
- `source_file` — the PDF filename
- `year` — extracted from the filename via regex (e.g., `"2022-23"`)
- `page_num` — the original page number (used for citations)
- `section` — detected from known GI Council section headings (Motor Insurance, Health
  Insurance, Reinsurance, etc.) by keyword matching
- `content_type` — `"narrative"`, `"table"`, or `"mixed"`

This metadata enables filtered search (e.g., "search only Motor Insurance sections in the
2022-23 yearbook").

**Output:** 4,699 chunks across all 5 yearbooks.

### 4.2 Excel Parser (`src/ingestion/excel_parser.py`)

**Purpose:** Extract structured premium data from the monthly GI Council Excel reports.

**Key design decisions:**

*1. Sheet targeting*  
Each Excel file has multiple sheets. The parser specifically targets **"Segmentwise Report"**,
which has all insurers and all segments in a single view.

*2. Dynamic date extraction*  
Month and year are parsed from the filename (`"segment_january_2026.xlsx"` → month=1,
year=2026) using a regex + month-name mapping, making the parser robust to filename
variations.

*3. Insurer type detection*  
The GI Council groups insurers into three categories: General, Standalone Health, and
Specialised. These appear as section headers within the sheet (not as columns). The parser
tracks the "current group" as it reads row-by-row and stamps every record with the correct
`insurer_type`.

*4. Skip logic*  
Rows like "Industry Total", "% Growth", "Previous Year", "Sub Total" are subtotals/metadata
rows that must be excluded. A `_SKIP_LABELS` set handles this cleanly.

*5. Structured output*  
Each insurer × segment combination becomes one `PremiumRecord` dataclass with all fields
explicitly typed: `year`, `month`, `fiscal_year`, `insurer`, `insurer_type`, `segment`,
`gross_premium_crore`, `growth_pct`, `market_pct`.

**Output:** 476 records per file × 5 files = **2,380 rows** in PostgreSQL.

### 4.3 Embedder (`src/ingestion/embedder.py`)

**Purpose:** Convert text chunks into dense vector representations and store them in Qdrant
for similarity search.

**Embedding model choice: `BAAI/bge-small-en-v1.5` via fastembed**
- 384-dimensional vectors (compact, fast)
- ~60 MB model size (fits on free-tier hardware)
- Runs entirely locally — no API calls, no cost, no data leaving the machine
- fastembed lazy-loads the model on first use and caches it in a Docker volume

**Qdrant integration:**  
The embedder supports both local Docker Qdrant and Qdrant Cloud via environment variables,
making local development and cloud deployment use identical code paths:
```python
if os.environ.get("QDRANT_URL"):
    self.qdrant = QdrantClient(url=qdrant_url, api_key=qdrant_api_key)  # Cloud
else:
    self.qdrant = QdrantClient(host=host, port=port)                    # Local Docker
```

Each vector is stored with its full metadata payload, enabling filtered nearest-neighbour
search (e.g., retrieve only chunks from 2022-23 yearbook in the Health Insurance section).

### 4.4 Loader (`src/ingestion/loader.py`)

The loader orchestrates the full pipeline end-to-end:
- `ingest_yearbooks()`: PDF → Parser → Embedder → Qdrant, with deduplication via
  `ingestion_log` table (won't re-embed files already processed unless `--force` is passed)
- `ingest_monthly_reports()`: Excel → Parser → PostgreSQL INSERT

Run as a CLI: `python -m src.ingestion.loader --pdf --excel`

---

## 5. Database Schema

```sql
-- Structured premium data
CREATE TABLE premiums (
    id               SERIAL PRIMARY KEY,
    year             INTEGER NOT NULL,
    month            INTEGER NOT NULL,
    fiscal_year      TEXT,                        -- e.g. "2025-26"
    insurer          TEXT NOT NULL,
    insurer_type     TEXT,                        -- General / Standalone Health / Specialised
    segment          TEXT NOT NULL,               -- Motor Total, Health, Fire, etc.
    gross_premium_crore FLOAT,
    growth_pct       FLOAT,
    market_pct       FLOAT,
    created_at       TIMESTAMP DEFAULT NOW()
);

-- Indexes on the most-queried columns
CREATE INDEX idx_premiums_year_month   ON premiums(year, month);
CREATE INDEX idx_premiums_segment      ON premiums(segment);
CREATE INDEX idx_premiums_insurer      ON premiums(insurer);
CREATE INDEX idx_premiums_insurer_type ON premiums(insurer_type);

-- Tracks which yearbooks have been embedded (prevents re-ingestion)
CREATE TABLE ingestion_log (
    id             SERIAL PRIMARY KEY,
    source_file    TEXT NOT NULL,
    chunk_count    INTEGER,
    embedding_model TEXT,
    ingested_at    TIMESTAMP DEFAULT NOW()
);
```

---

## 6. The RAG Agent

The agent is the core intelligence of the system. It decides which data source to query,
executes the queries, and synthesises the results into a coherent answer.

### 6.1 Why an Agentic Approach?

A standard RAG pipeline always performs semantic search. This works well for qualitative
questions but fails for precise numerical queries ("What is HDFC Ergo's exact motor premium
in January 2026?"). Semantic search would return approximate yearbook text but not the
exact figure from the monthly database.

Conversely, always using SQL misses context-heavy questions ("Why has crop insurance
penetration been volatile?") where the answer lives in yearbook narrative text.

The solution is an **agent with two tools**: the LLM itself decides which tool — or
combination of tools — is appropriate for each question. This is the key architectural
distinction from a naive RAG system.

### 6.2 Tool 1: `search_yearbooks`

```
Type:    Semantic search
Store:   Qdrant (vector database)
Input:   Natural language query + optional filters (year, section)
Output:  Top-K text chunks with source file, page number, similarity score
```

When called, the tool:
1. Embeds the query string using the same `BAAI/bge-small-en-v1.5` model used at ingest time
2. Queries Qdrant for the `top_k` most similar vectors (cosine similarity)
3. Applies optional metadata filters (yearbook year, section heading)
4. Returns the text passages with full provenance for citation

Best for: Qualitative questions, trend analysis, definitions, regulatory context,
historical overviews, "why" questions.

### 6.3 Tool 2: `query_premiums`

```
Type:    Parameterised SQL
Store:   PostgreSQL
Input:   Structured filters — insurer, segment, year, month, insurer_type, metric
Output:  Matching rows from the premiums table
```

When called, the tool:
1. Validates all inputs against allowlists (`_VALID_SEGMENTS`, `_VALID_INSURER_TYPES`)
2. Builds a safe parameterised SQL query (no string interpolation of user input)
3. Executes against PostgreSQL and returns the matching rows

Security note: Segment and insurer_type values are validated against hard-coded allowlists
before being placed in the WHERE clause. The insurer name uses a LIKE pattern with
`?`-style binding. No raw SQL is ever accepted from user input.

Best for: Specific premium figures, market share comparisons, growth rates, insurer
rankings, time-series of a specific metric.

### 6.4 Tool Schemas (OpenAI Format)

Both tools are expressed as JSON schemas in the OpenAI tool-use format:
```json
{
  "type": "function",
  "function": {
    "name": "query_premiums",
    "description": "Query the structured premiums database...",
    "parameters": {
      "type": "object",
      "properties": {
        "insurer":      {"type": "string"},
        "segment":      {"type": "string"},
        "year":         {"type": "integer"},
        "month":        {"type": "integer"},
        "insurer_type": {"type": "string"},
        "metric":       {"type": "string", "enum": ["gross_premium_crore", "growth_pct", "market_pct"]},
        "limit":        {"type": "integer"}
      }
    }
  }
}
```

These schemas are passed to the LLM on every call so it knows exactly what each tool
does and what arguments to provide.

### 6.5 Orchestrator Loop (`src/agent/orchestrator.py`)

**LLM:** Groq API with `llama-3.3-70b-versatile`  
**Client:** OpenAI Python SDK pointed at Groq's OpenAI-compatible endpoint  
(`base_url="https://api.groq.com/openai/v1"`)  
**Max tool rounds:** 6

The loop works as follows:

```
Round 1:
  → Send [system prompt + user question + tool schemas] to Groq
  ← LLM responds with tool_calls: [{name: "query_premiums", args: {...}}]

Round 2:
  → Execute query_premiums(...)
  → Send tool result back to LLM as a "tool" role message
  ← LLM may call another tool or produce a final answer (finish_reason = "stop")

Round N:
  → If finish_reason == "stop": return final answer with citations
  → If rounds exhausted: return graceful fallback message
```

The system prompt establishes the agent's role as a GI Council analyst and provides
explicit guidance on when to use each tool, how to cite sources, and how to format
numbers in Indian convention (crores).

**Citation collection:** After each tool call, the orchestrator extracts citation
metadata (source file + page for yearbook results; report month/year for premium
results) and accumulates them in the `AgentResponse`.

---

## 7. Backend API

**Framework:** FastAPI  
**Runtime:** Uvicorn (development: single worker with `--reload`; production: 2 workers)

### Endpoints

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/query` | Main endpoint — accepts a question, runs the agent, returns answer + citations |
| `GET` | `/api/v1/segments` | Returns the list of valid insurance segment names |
| `GET` | `/api/v1/ingestion/status` | Shows loaded yearbooks and premium months |

### Request / Response (Query endpoint)

```json
// Request
{ "question": "What was Star Health's market share in Health in Jan 2026?" }

// Response
{
  "answer": "Star Health Insurance collected ₹1,842 crore in Health premiums...",
  "citations": [
    {
      "source_type": "premium_db",
      "reference": "Monthly report January 2026",
      "snippet": null
    }
  ],
  "tool_calls_made": ["query_premiums"]
}
```

Error handling covers: Groq rate limits (HTTP 429), invalid API keys (HTTP 401), and
general exceptions (HTTP 500 with detail message).

---

## 8. Frontend

**Framework:** Streamlit  

The frontend is a single-page chat interface that communicates with the FastAPI backend
over HTTP.

**Features:**
- **Persistent chat history** — conversation context is preserved within the browser session
- **Citations expander** — each answer shows a collapsible panel listing all sources
  (📖 yearbook pages or 🗄️ monthly report references) with optional text snippets
- **Tool usage label** — every response shows which tools were invoked
  (e.g., `"Tools used: search_yearbooks, query_premiums"`)
- **Example questions** — sidebar buttons that pre-fill the chat input with representative
  queries covering different use cases
- **Ingestion status** — a sidebar button pings the `/ingestion/status` endpoint and shows
  how many yearbooks and monthly reports are currently loaded
- **Error handling** — timeout, HTTP error, and connection error states are all surfaced
  with user-friendly messages

---

## 9. Infrastructure & Deployment

### 9.1 Local Development (Docker Compose)

`docker-compose.yml` runs four services:

| Service | Image | Port | Purpose |
|---|---|---|---|
| `qdrant` | qdrant/qdrant:v1.9.2 | 6333 | Vector database |
| `postgres` | postgres:16-alpine | 5432 | Structured premium data |
| `api` | Custom (Dockerfile) | 8000 | FastAPI backend |
| `frontend` | Custom (Dockerfile) | 8501 | Streamlit UI |

Key design choices:
- `src/` is **volume-mounted** into both `api` and `frontend` containers, enabling hot
  reload during development without rebuilding images
- `fastembed_cache` is a named volume mounted at `/root/.cache/fastembed`, so the 60 MB
  embedding model is downloaded once and reused across container restarts
- `postgres` has a healthcheck and `api` waits for it (`depends_on: condition: service_healthy`)
- Database schema (`scripts/init_db.sql`) is auto-applied via Docker's
  `docker-entrypoint-initdb.d` mechanism on first start
- `init_db.sql` is also volume-mounted into the API container for use by the migration script

### 9.2 Production Architecture

```
Internet
    │
    ▼
AWS EC2 t3.micro (Ubuntu 24.04)
│   ├── Nginx (reverse proxy)
│   │     ├── / → Streamlit :8501
│   │     ├── /api/ → FastAPI :8000
│   │     └── /_stcore/ → Streamlit WebSocket
│   └── Docker Compose (prod)
│         ├── api (uvicorn --workers 2)
│         └── frontend (streamlit)
│
├── Qdrant Cloud (free tier) ─── 4,699 vectors
└── AWS RDS PostgreSQL t3.micro (free tier) ─── 2,380 rows
```

**Cost breakdown:**

| Component | Service | Monthly Cost |
|---|---|---|
| Compute | AWS EC2 t3.micro | ~$9 |
| Vector DB | Qdrant Cloud (free tier) | $0 |
| Database | AWS RDS t3.micro (free tier, 12 months) | $0 |
| LLM | Groq API (free tier) | $0 |
| Embeddings | fastembed (runs on EC2) | $0 |
| **Total** | | **~$9/month** |

### 9.3 Nginx Configuration (`infra/nginx.conf`)

Nginx acts as the public entry point on port 80, proxying to the two internal services:
- Root path (`/`) → Streamlit on port 8501, with WebSocket upgrade headers for live reload
- API path (`/api/`) → FastAPI on port 8000
- Streamlit internal path (`/_stcore/`) → WebSocket support for Streamlit's data channel
- 120-second proxy read timeout to accommodate LLM response latency

### 9.4 Production Docker Compose (`docker-compose.prod.yml`)

The production compose file differs from development in three ways:
1. **No local Qdrant or Postgres** — both are replaced by cloud services via env vars
2. **Pre-built image** (`gicouncil-rag-api:latest`) — no volume mounts, no `--reload`
3. **2 Uvicorn workers** for the API to handle concurrent requests

### 9.5 Deployment Script (`infra/deploy.sh`)

Shell script that bootstraps a fresh Ubuntu EC2 instance:
1. Installs Docker, Docker Compose plugin, Nginx, Certbot
2. Builds the Docker image from the Dockerfile
3. Starts the production Docker Compose stack
4. Copies and activates the Nginx configuration
5. Prints the public IP; provides the Certbot command for adding HTTPS

### 9.6 Data Migration (`infra/migrate_data.py`)

One-time migration script to move data from local development to cloud:
- `migrate_qdrant()`: Scrolls all vectors from local Qdrant in batches of 20, upserts to
  Qdrant Cloud. Recreates the collection if it already exists.
- `migrate_postgres()`: Reads all rows from local Postgres, applies the schema to RDS,
  then bulk-inserts the data.

**Migration status:**
- ✅ Qdrant Cloud: 4,699 vectors successfully migrated
- ⏳ RDS Postgres: In progress (RDS is in a private VPC subnet; migration requires EC2
  as a jump host within the same VPC)

---

## 10. Key Technical Decisions & Trade-offs

| Decision | Choice Made | Why |
|---|---|---|
| LLM | Groq (Llama 3.3 70B) | Free tier, fast inference, OpenAI-compatible API |
| Embeddings | fastembed BAAI/bge-small-en-v1.5 | Local, free, 384-dim fits free-tier hardware |
| Vector DB | Qdrant | Docker-first, free cloud tier, metadata filtering |
| Structured DB | PostgreSQL | Relational queries for time-series/aggregation |
| Agent framework | Hand-rolled (OpenAI tool-use loop) | No LangChain overhead, full control |
| Table extraction | Tables → natural language text | Better LLM retrieval than raw CSV |
| Chunking | Custom recursive splitter | Avoids LangChain import in ingestion layer |
| API framework | FastAPI | Auto-generated OpenAPI docs, Pydantic validation |
| Frontend | Streamlit | Rapid iteration, no JavaScript required |
| Infra | EC2 t3.micro | Cheapest always-on option (~$9/month) |

---

## 11. Data Flow — End-to-End Example

**User question:** *"Which insurer had the highest Health premium growth in FY 2025-26?"*

```
1. Streamlit captures question → POST /api/v1/query

2. FastAPI receives request → calls RAGOrchestrator.run()

3. Orchestrator sends to Groq:
   [system prompt] + [user question] + [tool schemas]

4. Groq decides: call query_premiums
   {
     "segment": "Health",
     "metric": "growth_pct",
     "limit": 10
   }

5. Orchestrator executes query_premiums():
   SELECT ... FROM premiums
   WHERE segment = 'Health'
   ORDER BY growth_pct DESC
   LIMIT 10
   → Returns top 10 rows with insurer names and growth figures

6. Result sent back to Groq as tool message

7. Groq synthesises answer:
   "Based on the monthly report data for FY 2025-26, [Insurer X] recorded
   the highest Health insurance premium growth at [Y]%, with gross premium
   of ₹Z crore. [Sources: Monthly report January 2026]"

8. AgentResponse returned:
   {
     answer: "...",
     citations: [{source_type: "premium_db", reference: "Monthly report January 2026"}],
     tool_calls_made: ["query_premiums"]
   }

9. FastAPI serialises → Streamlit renders answer + citations expander
```

---

## 12. Challenges & Solutions

| Challenge | Root Cause | Solution |
|---|---|---|
| OOM during ingestion | `bge-base-en-v1.5` (768-dim, 130MB) too large for Docker | Switched to `bge-small-en-v1.5` (384-dim, 60MB), reduced batch size 64→32 |
| `proxies` kwarg error | `openai==1.30.1` incompatible with newer httpx | Upgraded to `openai==1.57.0` |
| LLM API costs | OpenAI requires paid credits | Switched entirely to Groq (free) for LLM + fastembed (local) for embeddings |
| Corrupted PDF | One yearbook had no `/Root` object | User replaced the file; re-ingested |
| RDS unreachable | Instance in private VPC subnet, not publicly accessible | Migrating via EC2 jump host (same VPC) |
| Table data quality | Raw CSV tables hurt retrieval relevance | Tables converted to key-value natural language format before embedding |

---

## 13. Project Structure

```
gicouncil-rag/
├── src/
│   ├── ingestion/
│   │   ├── pdf_parser.py       # YearbookParser: PDF → Chunk objects
│   │   ├── excel_parser.py     # MonthlyReportParser: Excel → PremiumRecord objects
│   │   ├── embedder.py         # fastembed + Qdrant client
│   │   └── loader.py           # Orchestrates ingestion pipeline, CLI entry point
│   ├── agent/
│   │   ├── tools.py            # search_yearbooks(), query_premiums(), TOOL_SCHEMAS
│   │   └── orchestrator.py     # RAGOrchestrator: Groq tool-use loop
│   ├── api/
│   │   ├── main.py             # FastAPI app setup
│   │   └── routes.py           # /query, /segments, /ingestion/status
│   ├── frontend/
│   │   └── app.py              # Streamlit chat UI
│   └── db.py                   # Shared SQLAlchemy engine factory
├── scripts/
│   └── init_db.sql             # PostgreSQL schema (auto-applied by Docker)
├── infra/
│   ├── deploy.sh               # EC2 bootstrap and deploy script
│   ├── nginx.conf              # Nginx reverse proxy config
│   └── migrate_data.py         # Local → Cloud data migration
├── docker-compose.yml          # Local development (4 services)
├── docker-compose.prod.yml     # Production (2 services, cloud DBs)
├── Dockerfile                  # Single image for both API and frontend
├── requirements.txt
├── .env.example                # Template for local environment variables
└── .env.prod.example           # Template for production environment variables
```

---

## 14. Results

| Metric | Value |
|---|---|
| Yearbooks processed | 5 (FY 2019-20 through FY 2023-24) |
| Total text chunks embedded | 4,699 |
| Monthly reports processed | 5 (Oct 2025 – Feb 2026) |
| Structured premium rows | 2,380 |
| Insurers covered | ~34 per month |
| Insurance segments | 14 |
| Vector dimension | 384 |
| LLM context window | 128K tokens (Llama 3.3 70B on Groq) |
| Max agent rounds per query | 6 |
| Production infra cost | ~$9/month |

---

## 15. Conclusion

This project demonstrates a production-grade RAG system built around a real-world,
domain-specific dataset. The core insight driving the architecture is that not all
questions have the same answer shape: some require semantic understanding of narrative text
(best served by vector search), while others require precise numerical data (best served
by SQL). By giving an LLM both tools and letting it decide autonomously, the system handles
a far broader range of questions than either approach alone.

The entire system was built using zero-cost APIs (Groq, Qdrant Cloud free tier) and
open-source models (fastembed), making the only recurring cost the EC2 compute instance
at approximately $9/month. This demonstrates a practical pattern for deploying LLM-powered
applications at minimal cost without sacrificing capability.

The deployment architecture — Docker Compose on EC2 behind Nginx, with external managed
services for the databases — follows standard production practices: stateless application
containers, persistent data in managed services, and a reverse proxy handling SSL
termination and routing.

---

*Report generated: May 2026*
