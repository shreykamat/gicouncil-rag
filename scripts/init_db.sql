-- Segment-wise premium data from GI Council monthly reports
CREATE TABLE IF NOT EXISTS premiums (
    id SERIAL PRIMARY KEY,
    year INTEGER NOT NULL,
    month INTEGER NOT NULL,
    fiscal_year TEXT,
    insurer TEXT NOT NULL,
    insurer_type TEXT,          -- General / Standalone Health / Specialised
    segment TEXT NOT NULL,
    gross_premium_crore FLOAT,
    growth_pct FLOAT,
    market_pct FLOAT,
    created_at TIMESTAMP DEFAULT NOW()
);

-- Index for the query patterns we'll use
CREATE INDEX idx_premiums_year_month ON premiums(year, month);
CREATE INDEX idx_premiums_segment ON premiums(segment);
CREATE INDEX idx_premiums_insurer ON premiums(insurer);
CREATE INDEX idx_premiums_insurer_type ON premiums(insurer_type);

-- Ingestion log — tracks which PDFs have been processed
CREATE TABLE IF NOT EXISTS ingestion_log (
    id SERIAL PRIMARY KEY,
    source_file TEXT NOT NULL,
    chunk_count INTEGER,
    embedding_model TEXT,
    ingested_at TIMESTAMP DEFAULT NOW()
);