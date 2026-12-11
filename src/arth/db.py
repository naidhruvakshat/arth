"""Database connection settings, read from environment variables (or a local .env file).

Real values live in `.env` (git-ignored). `.env.example` documents the names.
"""

from __future__ import annotations

import os

import psycopg
from dotenv import load_dotenv

# Looks for a .env file in the project folder. Variables already set in the real
# environment win, so CI and production can override without a file.
load_dotenv(override=False)


def _require(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Missing setting {name}. Copy .env.example to .env and fill it in.")
    return value


def get_connection(*, autocommit: bool = True) -> psycopg.Connection:
    """Open a connection to the Arth Postgres database.

    autocommit=True means each statement commits on its own unless we explicitly open
    `with conn.transaction():`. We use explicit transactions for the data load.
    """
    return psycopg.connect(
        host=os.environ.get("POSTGRES_HOST", "localhost"),
        port=int(os.environ.get("POSTGRES_PORT", "5433")),
        dbname=os.environ.get("POSTGRES_DB", "arth"),
        user=os.environ.get("POSTGRES_USER", "arth"),
        password=_require("POSTGRES_PASSWORD"),
        autocommit=autocommit,
        connect_timeout=10,
    )
