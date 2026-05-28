"""Shared database engine factory. Supports local Postgres and RDS."""

import os
import sqlalchemy


def get_engine() -> sqlalchemy.Engine:
    # RDS_HOST takes priority over POSTGRES_HOST for prod
    host = os.environ.get("RDS_HOST") or os.environ.get("POSTGRES_HOST", "localhost")
    user = os.environ.get("RDS_USER") or os.environ["POSTGRES_USER"]
    password = os.environ.get("RDS_PASSWORD") or os.environ["POSTGRES_PASSWORD"]
    db = os.environ.get("RDS_DB") or os.environ["POSTGRES_DB"]

    url = f"postgresql+psycopg2://{user}:{password}@{host}:5432/{db}"
    return sqlalchemy.create_engine(url, pool_pre_ping=True)
