"""
loader.py — PostgreSQL load layer using psycopg v3.

Strategy
--------
Primary:  client-side COPY via psycopg's `copy()` context manager.
          `COPY FROM STDIN` is the fastest bulk-load path in PostgreSQL.
          psycopg v3 exposes it cleanly through `conn.copy()`.

Fallback:  If COPY fails (e.g. a single bad row triggers a constraint), we
           fall back to an executemany() batched INSERT with ON CONFLICT DO
           NOTHING so the load is idempotent on re-run.

           Rationale for choosing COPY as primary:
           * Significantly faster for larger datasets (no per-row round-trip).
           * psycopg v3's copy() is straightforward and well-typed.
           * The transform step already cleanses data, so COPY failures should
             be rare and are a signal that a constraint was violated.

Schema init
-----------
`init_schema()` reads sql/schema.sql and sql/views.sql and executes them.
Both files are idempotent (IF NOT EXISTS / CREATE OR REPLACE).
"""

from __future__ import annotations

import csv
import io
import logging
import time
from pathlib import Path
from typing import Any

import pandas as pd

log = logging.getLogger(__name__)

# Resolve SQL files relative to this module's location
_SQL_DIR = Path(__file__).parent / "sql"


# ---------------------------------------------------------------------------
# Schema init
# ---------------------------------------------------------------------------

def init_schema(conn: Any) -> None:
    """Execute schema.sql then views.sql — both idempotent."""
    for fname in ("schema.sql", "views.sql"):
        fpath = _SQL_DIR / fname
        log.info("[init] Executing %s", fpath)
        sql = fpath.read_text(encoding="utf-8")
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.commit()
        log.info("[init] %s applied successfully.", fname)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _df_to_copy_stream(df: pd.DataFrame, columns: list[str]) -> io.StringIO:
    """
    Serialise a DataFrame to a tab-separated in-memory stream suitable for
    COPY FROM STDIN.  None / NaN → \\N (PostgreSQL NULL marker).
    """
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter="\t", quoting=csv.QUOTE_NONE, escapechar="\\")
    for row in df[columns].itertuples(index=False, name=None):
        writer.writerow(["\\N" if (v is None or (isinstance(v, float) and v != v)) else v for v in row])
    buf.seek(0)
    return buf


def _copy_load(conn: Any, table: str, df: pd.DataFrame, columns: list[str]) -> int:
    """Load *df* into *table* using COPY FROM STDIN."""
    stream = _df_to_copy_stream(df, columns)
    cols_sql = ", ".join(columns)
    copy_sql = f"COPY {table} ({cols_sql}) FROM STDIN WITH (FORMAT text, NULL '\\N')"
    with conn.cursor() as cur:
        with cur.copy(copy_sql) as copy:
            copy.write(stream.read())
    conn.commit()
    return len(df)


def _batch_insert(conn: Any, table: str, df: pd.DataFrame, columns: list[str], batch_size: int = 500) -> int:
    """
    Fallback: batched INSERT … ON CONFLICT DO NOTHING.
    Idempotent on primary key collisions.
    """
    placeholders = ", ".join(["%s"] * len(columns))
    cols_sql     = ", ".join(columns)
    sql = f"INSERT INTO {table} ({cols_sql}) VALUES ({placeholders}) ON CONFLICT DO NOTHING"

    rows_loaded = 0
    records = df[columns].where(pd.notnull(df[columns]), None).values.tolist()

    with conn.cursor() as cur:
        for i in range(0, len(records), batch_size):
            batch = records[i : i + batch_size]
            cur.executemany(sql, batch)
            rows_loaded += len(batch)
    conn.commit()
    return rows_loaded


def _load_table(
    conn: Any,
    table: str,
    df: pd.DataFrame,
    columns: list[str],
    *,
    use_copy: bool = True,
) -> int:
    """Try COPY, fall back to batched insert on any exception."""
    t0 = time.perf_counter()
    if df.empty:
        log.info("[load] %s — 0 rows, skipping.", table)
        return 0

    if use_copy:
        try:
            n = _copy_load(conn, table, df, columns)
            elapsed = time.perf_counter() - t0
            log.info("[load] %s — COPY loaded %d rows in %.2fs", table, n, elapsed)
            return n
        except Exception as exc:
            log.warning("[load] %s — COPY failed (%s), falling back to batched INSERT.", table, exc)
            conn.rollback()

    n = _batch_insert(conn, table, df, columns)
    elapsed = time.perf_counter() - t0
    log.info("[load] %s — INSERT loaded %d rows in %.2fs", table, n, elapsed)
    return n


# ---------------------------------------------------------------------------
# Public load functions
# ---------------------------------------------------------------------------

def load_customers(conn: Any, df: pd.DataFrame) -> int:
    columns = ["customer_id", "email", "full_name", "signup_date", "country_code", "is_active"]
    return _load_table(conn, "customers", df, columns)


def load_orders(conn: Any, df: pd.DataFrame) -> int:
    columns = ["order_id", "customer_id", "order_ts", "status", "total_amount", "currency"]
    return _load_table(conn, "orders", df, columns)


def load_order_items(conn: Any, df: pd.DataFrame) -> int:
    columns = ["order_id", "line_no", "sku", "quantity", "unit_price", "category"]
    return _load_table(conn, "order_items", df, columns)


# ---------------------------------------------------------------------------
# Quarantine log  (written as CSV alongside the pipeline logs)
# ---------------------------------------------------------------------------

def save_quarantine(df: pd.DataFrame, label: str, log_dir: Path = Path("logs")) -> None:
    if df.empty:
        return
    log_dir.mkdir(parents=True, exist_ok=True)
    out = log_dir / f"quarantine_{label}.csv"
    df.to_csv(out, index=False)
    log.info("[quarantine] %d row(s) written to %s", len(df), out)
