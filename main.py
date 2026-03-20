#!/usr/bin/env python3
"""
main.py — Pipeline entry point.

Commands
--------
  python main.py init   Create / update the PostgreSQL schema and views.
  python main.py run    Run the full ETL end-to-end.
  python main.py report Generate REPORT.md from live data (optional/stretch).

Configuration is read from config.yaml (or env vars; see config_loader.py).
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

# ---------------------------------------------------------------------------
# Ensure the project root is on sys.path when invoked as `python main.py`
# ---------------------------------------------------------------------------
sys.path.insert(0, str(Path(__file__).parent))

import config_loader
import loader
import transform
from logger import get_logger


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _connect(cfg):
    """Return a live psycopg v3 connection or raise ImportError with instructions."""
    try:
        import psycopg  # psycopg v3
    except ImportError as exc:
        raise ImportError(
            "psycopg (v3) is not installed. Run:  pip install 'psycopg[binary]'"
        ) from exc
    return psycopg.connect(cfg.database.conninfo, autocommit=False)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_init(cfg, log):
    """Create / update schema and analytics views."""
    log.info("=== INIT: applying schema ===")
    conn = _connect(cfg)
    try:
        loader.init_schema(conn)
        log.info("=== INIT: complete ===")
    finally:
        conn.close()


def cmd_run(cfg, log):
    """Full ETL: ingest → transform → load."""
    t_start = time.perf_counter()
    log.info("=== RUN: pipeline start ===")

    # ------------------------------------------------------------------ #
    # Step 1 — Customers                                                   #
    # ------------------------------------------------------------------ #
    log.info("--- Step 1/3: customers ---")
    customers_df, customers_q = transform.ingest_customers(cfg.files.customers)

    valid_customer_ids = set(customers_df["customer_id"].tolist())

    # ------------------------------------------------------------------ #
    # Step 2 — Orders                                                      #
    # ------------------------------------------------------------------ #
    log.info("--- Step 2/3: orders ---")
    orders_df, orders_q = transform.ingest_orders(
        cfg.files.orders,
        valid_customer_ids=valid_customer_ids,
        invalid_status_strategy=cfg.pipeline.invalid_status_strategy,
        unknown_customer_strategy=cfg.pipeline.unknown_customer_strategy,
    )

    valid_order_ids = set(orders_df["order_id"].tolist())

    # ------------------------------------------------------------------ #
    # Step 3 — Order items                                                 #
    # ------------------------------------------------------------------ #
    log.info("--- Step 3/3: order_items ---")
    items_df, items_q = transform.ingest_order_items(
        cfg.files.order_items,
        valid_order_ids=valid_order_ids,
        nonpositive_strategy=cfg.pipeline.nonpositive_items_strategy,
    )

    # ------------------------------------------------------------------ #
    # Load                                                                  #
    # ------------------------------------------------------------------ #
    log.info("--- Loading into PostgreSQL ---")
    log_dir = Path(cfg.pipeline.log_file).parent

    conn = _connect(cfg)
    try:
        n_customers = loader.load_customers(conn, customers_df)
        n_orders    = loader.load_orders(conn, orders_df)
        n_items     = loader.load_order_items(conn, items_df)
    finally:
        conn.close()

    # ------------------------------------------------------------------ #
    # Save quarantine files                                                 #
    # ------------------------------------------------------------------ #
    loader.save_quarantine(customers_q, "customers", log_dir)
    loader.save_quarantine(orders_q,    "orders",    log_dir)
    loader.save_quarantine(items_q,     "order_items", log_dir)

    # ------------------------------------------------------------------ #
    # Summary                                                               #
    # ------------------------------------------------------------------ #
    elapsed = time.perf_counter() - t_start
    log.info(
        "=== RUN complete in %.2fs | customers=%d orders=%d items=%d ===",
        elapsed, n_customers, n_orders, n_items,
    )
    log.info(
        "Quarantined — customers=%d  orders=%d  items=%d",
        len(customers_q), len(orders_q), len(items_q),
    )


def cmd_report(cfg, log):
    """
    Stretch goal: generate REPORT.md from live analytics views.

    In production this would call the Anthropic API with the query results
    and ask Claude to write a plain-language summary.  Here we stub the
    call and write a template report from the raw SQL results.
    """
    log.info("=== REPORT: generating ===")
    conn = _connect(cfg)
    try:
        import pandas as pd
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM v_daily_metrics ORDER BY date")
            daily = pd.DataFrame(cur.fetchall(), columns=[d.name for d in cur.description])

            cur.execute("SELECT * FROM v_top_customers")
            top_customers = pd.DataFrame(cur.fetchall(), columns=[d.name for d in cur.description])

            cur.execute("SELECT * FROM v_top_skus")
            top_skus = pd.DataFrame(cur.fetchall(), columns=[d.name for d in cur.description])

            cur.execute("SELECT COUNT(*) AS n FROM v_dq_duplicate_emails")
            dup_emails = cur.fetchone()[0]

            cur.execute("SELECT COUNT(*) AS n FROM v_dq_orders_missing_customers")
            missing_cust = cur.fetchone()[0]
    finally:
        conn.close()

    # --- Stub: replace this block with a real Anthropic API call ---
    # In production:
    #   from anthropic import Anthropic
    #   client = Anthropic()
    #   prompt = f"Given this pipeline data:\n{daily}\n{top_customers}\n..."
    #   response = client.messages.create(model="claude-opus-4-6", ...)
    #   report_text = response.content[0].text
    # ---------------------------------------------------------------

    report_lines = [
        "# Pipeline Report\n",
        f"_Generated by pipeline report command_\n",
        "## Daily Metrics\n",
        daily.to_markdown(index=False) if not daily.empty else "_No data_",
        "\n## Top Customers by Lifetime Spend\n",
        top_customers[["full_name", "email", "lifetime_spend", "order_count"]].to_markdown(index=False)
        if not top_customers.empty else "_No data_",
        "\n## Top SKUs by Revenue\n",
        top_skus.to_markdown(index=False) if not top_skus.empty else "_No data_",
        "\n## Data Quality Summary\n",
        f"- Duplicate email groups found: **{dup_emails}**",
        f"- Orders referencing missing customers: **{missing_cust}**",
        "\n> _Note: For AI-generated narrative, wire in the Anthropic API as described in SOLUTION.md._\n",
    ]

    report_path = Path("REPORT.md")
    report_path.write_text("\n".join(str(l) for l in report_lines), encoding="utf-8")
    log.info("=== REPORT written to %s ===", report_path)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

COMMANDS = {
    "init":   cmd_init,
    "run":    cmd_run,
    "report": cmd_report,
}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(f"Usage: python main.py [{' | '.join(COMMANDS)}]")
        sys.exit(1)

    command = sys.argv[1]

    # Load config (path can be overridden with --config flag)
    config_path = "config.yaml"
    for i, arg in enumerate(sys.argv[2:], 2):
        if arg == "--config" and i + 1 < len(sys.argv):
            config_path = sys.argv[i + 1]

    cfg = config_loader.load(config_path)

    log = get_logger(
        "pipeline",
        log_file=cfg.pipeline.log_file,
        level=cfg.pipeline.log_level,
    )

    try:
        COMMANDS[command](cfg, log)
    except Exception as exc:
        log.exception("Pipeline failed: %s", exc)
        sys.exit(1)
