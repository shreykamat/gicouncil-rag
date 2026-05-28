"""
Ingestion orchestrator.

Two pipelines:
  1. PDF yearbooks  → parse → embed → Qdrant
  2. Excel monthly reports → parse → insert rows → Postgres
"""

import logging
import os
from pathlib import Path

import sqlalchemy
from sqlalchemy import text

from src.ingestion.pdf_parser import YearbookParser
from src.ingestion.embedder import Embedder
from src.ingestion.excel_parser import MonthlyReportParser
from src.db import get_engine as _get_engine

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------
# PDF pipeline
# ------------------------------------------------------------------

def ingest_yearbooks(
    yearbooks_dir: str = "data/raw/yearbooks",
    chunk_size: int = 512,
    chunk_overlap: int = 64,
    force: bool = False,
) -> dict:
    """
    Parse all PDF yearbooks and embed into Qdrant.

    Skips files already logged in ingestion_log unless force=True.
    Returns a summary dict.
    """
    engine = _get_engine()
    embedder = Embedder()
    parser = YearbookParser(chunk_size=chunk_size, chunk_overlap=chunk_overlap)

    pdf_files = sorted(Path(yearbooks_dir).glob("*.pdf"))
    logger.info(f"Found {len(pdf_files)} PDF yearbooks in {yearbooks_dir}")

    summary = {"processed": [], "skipped": [], "errors": []}

    with engine.connect() as conn:
        for pdf_path in pdf_files:
            filename = pdf_path.name

            if not force:
                row = conn.execute(
                    text("SELECT id FROM ingestion_log WHERE source_file = :f"),
                    {"f": filename},
                ).fetchone()
                if row:
                    logger.info(f"  Skipping {filename} (already ingested)")
                    summary["skipped"].append(filename)
                    continue

            try:
                logger.info(f"  Processing {filename}")
                chunks = parser.parse_pdf(str(pdf_path))
                count = embedder.embed_and_store(chunks, filename)

                conn.execute(
                    text(
                        "INSERT INTO ingestion_log (source_file, chunk_count, embedding_model) "
                        "VALUES (:f, :c, :m) "
                        "ON CONFLICT DO NOTHING"
                    ),
                    {"f": filename, "c": count, "m": "text-embedding-3-small"},
                )
                conn.commit()
                summary["processed"].append({"file": filename, "chunks": count})

            except Exception as exc:
                logger.error(f"  Failed to process {filename}: {exc}")
                summary["errors"].append({"file": filename, "error": str(exc)})

    logger.info(
        f"PDF ingestion done — "
        f"processed={len(summary['processed'])}, "
        f"skipped={len(summary['skipped'])}, "
        f"errors={len(summary['errors'])}"
    )
    return summary


# ------------------------------------------------------------------
# Excel pipeline
# ------------------------------------------------------------------

_INSERT_PREMIUM = text("""
    INSERT INTO premiums
        (year, month, fiscal_year, insurer, insurer_type, segment,
         gross_premium_crore, growth_pct, market_pct)
    VALUES
        (:year, :month, :fiscal_year, :insurer, :insurer_type, :segment,
         :gross_premium_crore, :growth_pct, :market_pct)
""")


def ingest_monthly_reports(
    reports_dir: str = "data/raw/monthly_reports",
    force: bool = False,
) -> dict:
    """
    Parse all monthly Excel reports and insert into Postgres premiums table.

    Uses (year, month) as dedup key — deletes existing rows for that period
    before inserting unless force=False and rows already exist.
    """
    engine = _get_engine()
    parser = MonthlyReportParser()

    xlsx_files = sorted(Path(reports_dir).glob("*.xlsx"))
    logger.info(f"Found {len(xlsx_files)} Excel reports in {reports_dir}")

    summary = {"processed": [], "skipped": [], "errors": []}

    with engine.connect() as conn:
        for xlsx_path in xlsx_files:
            filename = xlsx_path.name

            try:
                records = parser.parse(str(xlsx_path))
                if not records:
                    logger.warning(f"  No records parsed from {filename}")
                    continue

                year, month = records[0].year, records[0].month

                if not force:
                    existing = conn.execute(
                        text("SELECT COUNT(*) FROM premiums WHERE year=:y AND month=:m"),
                        {"y": year, "m": month},
                    ).scalar()
                    if existing:
                        logger.info(f"  Skipping {filename} (year={year}, month={month} already loaded)")
                        summary["skipped"].append(filename)
                        continue

                # Clear any partial prior load for this period
                conn.execute(
                    text("DELETE FROM premiums WHERE year=:y AND month=:m"),
                    {"y": year, "m": month},
                )

                rows = [
                    {
                        "year": r.year,
                        "month": r.month,
                        "fiscal_year": r.fiscal_year,
                        "insurer": r.insurer,
                        "insurer_type": r.insurer_type,
                        "segment": r.segment,
                        "gross_premium_crore": r.gross_premium_crore,
                        "growth_pct": r.growth_pct,
                        "market_pct": r.market_pct,
                    }
                    for r in records
                ]
                conn.execute(_INSERT_PREMIUM, rows)
                conn.commit()

                summary["processed"].append(
                    {"file": filename, "records": len(rows), "year": year, "month": month}
                )
                logger.info(f"  Inserted {len(rows)} rows for {filename}")

            except Exception as exc:
                logger.error(f"  Failed to process {filename}: {exc}")
                summary["errors"].append({"file": filename, "error": str(exc)})

    logger.info(
        f"Excel ingestion done — "
        f"processed={len(summary['processed'])}, "
        f"skipped={len(summary['skipped'])}, "
        f"errors={len(summary['errors'])}"
    )
    return summary


# ------------------------------------------------------------------
# CLI entry point
# ------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")

    ap = argparse.ArgumentParser(description="GI Council data ingestion")
    ap.add_argument("--pdf", action="store_true", help="Ingest PDF yearbooks")
    ap.add_argument("--excel", action="store_true", help="Ingest Excel monthly reports")
    ap.add_argument("--force", action="store_true", help="Re-ingest even if already loaded")
    ap.add_argument("--yearbooks-dir", default="data/raw/yearbooks")
    ap.add_argument("--reports-dir", default="data/raw/monthly_reports")
    args = ap.parse_args()

    if not args.pdf and not args.excel:
        ap.error("Specify --pdf, --excel, or both")

    if args.pdf:
        result = ingest_yearbooks(args.yearbooks_dir, force=args.force)
        print("PDF summary:", result)

    if args.excel:
        result = ingest_monthly_reports(args.reports_dir, force=args.force)
        print("Excel summary:", result)
