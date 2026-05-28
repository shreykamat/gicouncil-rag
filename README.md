# GI Council RAG

A production-grade **Retrieval-Augmented Generation (RAG)** system for the Indian General Insurance industry. Ask natural language questions about GI Council data and get precise, cited answers drawn from annual yearbooks and monthly premium reports.

🔗 **Live demo → [https://gicouncilrag.duckdns.org](https://gicouncilrag.duckdns.org)**

---

## What it does

The GI Council publishes two types of data that are normally siloed and hard to query:

| Source | Format | Content |
|--------|--------|---------|
| Annual Yearbooks (2019–2024) | PDF | Industry trends, regulations, segment analysis, historical data |
| Monthly Segment Reports (Oct 2025 – Feb 2026) | Excel | Premium figures by insurer × segment, growth %, market share % |

This system lets you ask questions like:

- *"What was HDFC Ergo's motor premium in January 2026?"*
- *"Which insurer had the highest health premium growth in FY 2025-26?"*
- *"Explain the trend in insurance penetration in India."*
- *"Compare Star Health vs Niva Bupa grand total premium for Feb 2026."*
- *"What does the yearbook say about crop insurance challenges?"*

…and get back a synthesised answer with source citations.

---

## Architecture

```
User (Browser)
      │
Streamlit UI  (port 8501)
      │  HTTP POST /api/v1/query
FastAPI Backend  (port 8000)
      │
RAG Orchestrator  ──  Groq / Llama-3.3-70b-versatile
      │  Agentic tool-use loop (up to 6 rounds)
      ├─────────────────────────┐
      │                         │
search_yearbooks            query_premiums
Semantic search via         Parameterised SQL
fastembed + Qdrant          on PostgreSQL
      │                         │
Qdrant Vector DB         PostgreSQL Database
4,699 embeddings          2,380 premium rows
(384-dim, cosine)         (34 insurers × 14 segments)
```

**Key design choice:** Instead of a single retrieval path, the LLM acts as an agent with two tools. It decides autonomously whether a question needs semantic search, SQL, or both — enabling it to handle the full spectrum from qualitative ("why") to quantitative ("what number") questions.

---

## Tech Stack

| Layer | Technology |
|-------|-----------|
| LLM | [Groq](https://console.groq.com) — Llama 3.3 70B (free tier) |
| Embeddings | [fastembed](https://github.com/qdrant/fastembed) — BAAI/bge-small-en-v1.5 (local, free) |
| Vector DB | [Qdrant Cloud](https://cloud.qdrant.io) (free tier) |
| Structured DB | PostgreSQL (AWS RDS free tier) |
| Backend | FastAPI + Uvicorn |
| Frontend | Streamlit |
| Containerisation | Docker + Docker Compose |
| Infra | AWS EC2 t3.micro + Nginx + Let's Encrypt |
| **Monthly cost** | **~$9** (EC2 only; all other services free) |

---

## Data

### Yearbooks (PDFs → Qdrant)
- 5 annual reports: FY 2019-20 through FY 2023-24
- Parsed with `pdfplumber` — narrative text and tables handled separately
- Tables converted to natural language key-value format before embedding (better retrieval than raw CSV)
- Chunked at 512 chars with 64-char overlap, min 50 chars
- **4,699 embeddings** in Qdrant with metadata: `year`, `section`, `page_num`, `content_type`

### Monthly Reports (Excel → PostgreSQL)
- 5 months: Oct 2025 – Feb 2026
- `Segmentwise Report` sheet: ~34 insurers × 14 segments per file
- Insurer types auto-detected from section headers (General / Standalone Health / Specialised)
- **2,380 rows** in PostgreSQL with indexes on `year`, `month`, `segment`, `insurer`

---

## Project Structure

```
gicouncil-rag/
├── src/
│   ├── ingestion/
│   │   ├── pdf_parser.py       # YearbookParser: PDF → Chunk objects
│   │   ├── excel_parser.py     # MonthlyReportParser: Excel → PremiumRecord objects
│   │   ├── embedder.py         # fastembed + Qdrant client
│   │   └── loader.py           # Pipeline orchestrator + CLI entry point
│   ├── agent/
│   │   ├── tools.py            # search_yearbooks(), query_premiums(), tool schemas
│   │   └── orchestrator.py     # RAGOrchestrator: Groq tool-use loop
│   ├── api/
│   │   ├── main.py             # FastAPI app
│   │   └── routes.py           # /query, /segments, /ingestion/status
│   ├── frontend/
│   │   └── app.py              # Streamlit chat UI
│   └── db.py                   # Shared SQLAlchemy engine (local + RDS)
├── scripts/
│   └── init_db.sql             # PostgreSQL schema
├── infra/
│   ├── deploy.sh               # EC2 bootstrap script
│   ├── nginx.conf              # Reverse proxy config
│   └── migrate_data.py         # Local → Cloud data migration
├── tests/
│   ├── test_parser.py          # PDF parser smoke test
│   └── test_pdf.py             # pdfplumber inspection script
├── docker-compose.yml          # Local dev (4 services)
├── docker-compose.prod.yml     # Production (2 services + cloud DBs)
├── Dockerfile
├── requirements.txt
├── .env.example
└── .env.prod.example
```

---

## Local Development

### Prerequisites
- Docker Desktop
- A free [Groq API key](https://console.groq.com)

### Setup

```bash
git clone https://github.com/your-username/gicouncil-rag.git
cd gicouncil-rag

# Configure environment
cp .env.example .env
# Edit .env and add your GROQ_API_KEY

# Start all services
docker compose up -d

# Place your data files:
#   data/raw/yearbooks/    ← GIC_Yearbook_YYYY-YY.pdf
#   data/raw/monthly_reports/ ← segment_month_year.xlsx

# Run ingestion
docker compose exec api python -m src.ingestion.loader --pdf --excel
```

The app will be available at:
- **Frontend:** http://localhost:8501
- **API:** http://localhost:8000
- **API Docs:** http://localhost:8000/docs

---

## API

```
POST /api/v1/query
{
  "question": "What was Star Health's market share in Health in Jan 2026?"
}

→ {
  "answer": "Star Health Insurance collected ₹1,842 crore...",
  "citations": [{"source_type": "premium_db", "reference": "Monthly report January 2026"}],
  "tool_calls_made": ["query_premiums"]
}

GET /api/v1/segments          → list of valid segment names
GET /api/v1/ingestion/status  → loaded yearbooks + premium months
```

---

## Deployment (AWS)

The production setup runs on a single EC2 t3.micro instance with external managed services:

```bash
# 1. Provision EC2 (Ubuntu 24.04, t3.micro)
# 2. Copy project
rsync -avz --exclude '.git' --exclude 'data/raw' ./ ubuntu@<EC2_IP>:/opt/gicouncil-rag/

# 3. Run bootstrap script (installs Docker, Nginx, builds image, starts services)
ssh ubuntu@<EC2_IP> "bash /opt/gicouncil-rag/infra/deploy.sh"

# 4. Add HTTPS
sudo certbot --nginx -d yourdomain.com
```

See `infra/deploy.sh` and `docker-compose.prod.yml` for full details.

---

## Ingestion Pipeline

```
PDF  ──► YearbookParser ──► Embedder ──► Qdrant
                │
                └── pdfplumber extracts text + tables
                    Tables → natural language (better retrieval)
                    Chunks: 512 chars, 64 overlap
                    Metadata: year, section, page_num

Excel ──► MonthlyReportParser ──► PostgreSQL
                │
                └── Targets "Segmentwise Report" sheet
                    34 insurers × 14 segments per file
                    Insurer type detected from section headers
```

---

## License

MIT
