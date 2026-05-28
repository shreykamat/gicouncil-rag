"""
One-time data migration: local → cloud.

  Local Qdrant  →  Qdrant Cloud
  Local Postgres →  RDS Postgres

Run from your local machine with both .env (local) and .env.prod loaded:
  python infra/migrate_data.py
"""

import os
import sys
import logging
from dotenv import dotenv_values

logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")
logger = logging.getLogger(__name__)

# Load both env files
local_env = dotenv_values(".env")
prod_env  = dotenv_values(".env.prod")


# ------------------------------------------------------------------
# 1. Qdrant: copy all vectors local → cloud
# ------------------------------------------------------------------
def migrate_qdrant():
    from qdrant_client import QdrantClient
    from qdrant_client.models import VectorParams, Distance

    COLLECTION = "gicouncil_yearbooks"

    # Local Qdrant is exposed on localhost:6333 by Docker
    src = QdrantClient(host="localhost", port=6333, check_compatibility=False)
    dst = QdrantClient(
        url=prod_env["QDRANT_URL"],
        api_key=prod_env["QDRANT_API_KEY"],
        timeout=60,
    )

    src_info = src.get_collection(COLLECTION)
    vector_size = src_info.config.params.vectors.size
    total = src_info.points_count
    logger.info(f"Source: {total} points, dim={vector_size}")

    # Recreate collection on cloud
    existing = {c.name for c in dst.get_collections().collections}
    if COLLECTION in existing:
        logger.info("Collection exists on cloud — deleting and recreating")
        dst.delete_collection(COLLECTION)
    dst.create_collection(
        COLLECTION,
        vectors_config=VectorParams(size=vector_size, distance=Distance.COSINE),
    )
    logger.info("Created collection on Qdrant Cloud")

    # Scroll + upsert in batches
    batch_size = 20
    offset = None
    uploaded = 0

    while True:
        results, offset = src.scroll(
            COLLECTION,
            limit=batch_size,
            offset=offset,
            with_vectors=True,
            with_payload=True,
        )
        if not results:
            break

        from qdrant_client.models import PointStruct
        points = [
            PointStruct(id=p.id, vector=p.vector, payload=p.payload)
            for p in results
        ]
        dst.upsert(COLLECTION, points=points)
        uploaded += len(points)
        logger.info(f"  Uploaded {uploaded}/{total} points")

        if offset is None:
            break

    logger.info(f"Qdrant migration done — {uploaded} points uploaded")


# ------------------------------------------------------------------
# 2. Postgres: dump local → restore to RDS
# ------------------------------------------------------------------
def migrate_postgres():
    import sqlalchemy
    from sqlalchemy import text

    def make_engine(env, host_key, user_key, pass_key, db_key, default_host="localhost"):
        host = env.get(host_key, default_host)
        user = env[user_key]
        pw   = env[pass_key]
        db   = env[db_key]
        return sqlalchemy.create_engine(
            f"postgresql+psycopg2://{user}:{pw}@{host}:5432/{db}",
            pool_pre_ping=True,
        )

    # Local Postgres is exposed on localhost:5432 by Docker
    src_engine = sqlalchemy.create_engine(
        f"postgresql+psycopg2://{local_env['POSTGRES_USER']}:{local_env['POSTGRES_PASSWORD']}@localhost:5432/{local_env['POSTGRES_DB']}",
        pool_pre_ping=True,
    )
    dst_engine = make_engine(prod_env, "RDS_HOST", "RDS_USER", "RDS_PASSWORD", "RDS_DB")

    # Create schema on RDS
    schema_sql = open("scripts/init_db.sql").read()
    with dst_engine.connect() as conn:
        conn.execute(text(schema_sql))
        conn.commit()
    logger.info("Schema created on RDS")

    # Copy premiums table
    with src_engine.connect() as src_conn:
        rows = src_conn.execute(text(
            "SELECT year, month, fiscal_year, insurer, insurer_type, segment, "
            "gross_premium_crore, growth_pct, market_pct FROM premiums"
        )).mappings().all()

    if not rows:
        logger.warning("No rows in local premiums table — skipping")
        return

    data = [dict(r) for r in rows]
    logger.info(f"Copying {len(data)} premium rows to RDS")

    with dst_engine.connect() as dst_conn:
        dst_conn.execute(text("DELETE FROM premiums"))
        dst_conn.execute(
            text("""INSERT INTO premiums
                (year, month, fiscal_year, insurer, insurer_type, segment,
                 gross_premium_crore, growth_pct, market_pct)
                VALUES (:year, :month, :fiscal_year, :insurer, :insurer_type, :segment,
                        :gross_premium_crore, :growth_pct, :market_pct)"""),
            data,
        )
        dst_conn.commit()
    logger.info("Postgres migration done")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--qdrant-only", action="store_true")
    ap.add_argument("--postgres-only", action="store_true")
    args = ap.parse_args()

    missing_prod = [k for k in ("QDRANT_URL", "QDRANT_API_KEY", "RDS_HOST", "RDS_USER", "RDS_PASSWORD", "RDS_DB") if not prod_env.get(k)]
    if missing_prod:
        sys.exit(f"Missing in .env.prod: {missing_prod}")

    if not args.postgres_only:
        logger.info("--- Migrating Qdrant ---")
        migrate_qdrant()

    if not args.qdrant_only:
        logger.info("--- Migrating Postgres ---")
        migrate_postgres()

    logger.info("All done. Update .env.prod and deploy to EC2.")
