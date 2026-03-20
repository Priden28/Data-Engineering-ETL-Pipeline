"""
transform.py — Ingestion, validation, and transformation logic.

Each public function:
  1. Reads raw data into a pandas DataFrame.
  2. Cleans / validates according to the pipeline config.
  3. Returns (clean_df, quarantine_df) so callers can log and store rejects.

Design decisions documented inline and in SOLUTION.md.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Tuple

import pandas as pd

log = logging.getLogger(__name__)

# Allowed order statuses per the schema constraint
VALID_STATUSES = {"placed", "shipped", "cancelled", "refunded"}

# Minimal email sanity check (must contain exactly one @)
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ---------------------------------------------------------------------------
# Customers
# ---------------------------------------------------------------------------

def ingest_customers(path: Path) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Read customers.csv, clean, and return (clean, quarantine).

    Transformations applied
    -----------------------
    * Normalise email to lowercase.
    * Parse signup_date as DATE.
    * Cast customer_id to int, is_active to bool.
    * Quarantine rows with invalid emails (no '@', malformed).
    * Resolve duplicate emails deterministically: keep the row with the
      earliest signup_date. Rationale: the earliest account is the canonical
      one; later duplicates may be re-registrations.  Both sides are logged.
    * country_code is left nullable (source omits it legitimately).
    """
    log.info("[customers] Reading %s", path)
    df = pd.read_csv(
        path,
        dtype={"customer_id": "Int64", "country_code": "string"},
        parse_dates=["signup_date"],
    )
    start_rows = len(df)
    log.info("[customers] Raw rows: %d", start_rows)

    quarantine_parts: list[pd.DataFrame] = []

    # --- Normalize email ---
    df["email"] = df["email"].str.strip().str.lower()

    # --- Cast is_active ---
    # CSV stores "true"/"false" strings
    df["is_active"] = df["is_active"].map(
        lambda v: str(v).strip().lower() in ("true", "1", "yes", "t")
    ).astype(bool)

    # --- Validate email format ---
    bad_email_mask = ~df["email"].apply(lambda e: bool(_EMAIL_RE.match(str(e))))
    if bad_email_mask.any():
        bad = df[bad_email_mask].copy()
        bad["quarantine_reason"] = "invalid_email_format"
        log.warning(
            "[customers] Quarantining %d row(s) with invalid email: %s",
            len(bad),
            bad["email"].tolist(),
        )
        quarantine_parts.append(bad)
        df = df[~bad_email_mask]

    # --- Resolve duplicate emails (keep earliest signup) ---
    dup_mask = df.duplicated(subset=["email"], keep=False)
    if dup_mask.any():
        dups = df[dup_mask].sort_values("signup_date")
        log.warning(
            "[customers] Found %d duplicate-email rows for emails: %s",
            len(dups),
            dups["email"].unique().tolist(),
        )
        # Keep the row with the earliest signup_date; if equal, keep first by customer_id
        df = df.sort_values(["email", "signup_date", "customer_id"])
        kept_mask = ~df.duplicated(subset=["email"], keep="first")
        dropped = df[~kept_mask].copy()
        dropped["quarantine_reason"] = "duplicate_email_later_signup"
        log.warning(
            "[customers] Dropping %d duplicate(s) (later signups): customer_ids=%s",
            len(dropped),
            dropped["customer_id"].tolist(),
        )
        quarantine_parts.append(dropped)
        df = df[kept_mask]

    # --- Final type cleanup ---
    df["customer_id"] = df["customer_id"].astype(int)
    df["signup_date"] = pd.to_datetime(df["signup_date"]).dt.date

    # country_code: strip whitespace, set empty strings to None
    df["country_code"] = df["country_code"].str.strip().replace("", None)
    df["country_code"] = df["country_code"].where(df["country_code"].notna(), other=None)
    df["country_code"] = df["country_code"].astype(object)

    quarantine = pd.concat(quarantine_parts, ignore_index=True) if quarantine_parts else pd.DataFrame()

    log.info(
        "[customers] Clean rows: %d | Quarantined: %d",
        len(df),
        len(quarantine),
    )
    return df, quarantine


# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------

def ingest_orders(
    path: Path,
    valid_customer_ids: set[int],
    invalid_status_strategy: str = "quarantine",
    unknown_customer_strategy: str = "quarantine",
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Read orders.jsonl, clean, and return (clean, quarantine).

    Transformations applied
    -----------------------
    * Parse order_ts with mixed formats and standardise to UTC (TIMESTAMPTZ).
      Naive timestamps (no tz info) are treated as UTC.
    * Cast order_id to int, customer_id to int, total_amount to Decimal-compatible float.
    * Handle invalid statuses per config:
        'quarantine': excludes those rows and log  ← chosen default
        'default':    remap to 'placed'
    * Handle orders referencing unknown customers per config:
        'quarantine': excludes those rows and log  ← chosen default
        'drop':       silently discard
      Rationale: quarantine is preferrred so data is not silently lost and can
      be re-processed after the customer record arrives.
    """
    log.info("[orders] Reading %s", path)
    import io
    text = open(path, encoding="utf-8").read()
    df = pd.read_json(io.StringIO(text), lines=True)
    start_rows = len(df)
    log.info("[orders] Raw rows: %d", start_rows)

    quarantine_parts: list[pd.DataFrame] = []

    # --- Parse & normalise order_ts to UTC ---
    # pd.to_datetime handles ISO-8601 with tz offsets and most mixed formats.
    # utc=True coerces everything (including naive) to UTC.
    # The source contains mixed formats (ISO-8601 with tz offsets, naive YYYY-MM-DD HH:MM:SS,
    # and YYYY/MM/DD HH:MM:SS).  format='mixed' lets pandas infer per-element;
    # utc=True coerces everything (including naive datetimes) to UTC.
    df["order_ts"] = pd.to_datetime(df["order_ts"], format="mixed", utc=True)

    # --- Cast types ---
    df["order_id"]     = df["order_id"].astype(int)
    df["customer_id"]  = df["customer_id"].astype(int)
    df["total_amount"] = pd.to_numeric(df["total_amount"], errors="coerce").round(2)

    # --- Validate status ---
    invalid_status_mask = ~df["status"].isin(VALID_STATUSES)
    if invalid_status_mask.any():
        bad = df[invalid_status_mask].copy()
        log.warning(
            "[orders] %d row(s) with invalid status: %s",
            len(bad),
            bad[["order_id", "status"]].to_dict("records"),
        )
        if invalid_status_strategy == "quarantine":
            bad["quarantine_reason"] = "invalid_status"
            quarantine_parts.append(bad)
            df = df[~invalid_status_mask]
            log.info("[orders] Quarantined %d invalid-status row(s).", len(bad))
        else:  # "default"
            df.loc[invalid_status_mask, "status"] = "placed"
            log.info("[orders] Remapped %d invalid-status row(s) to 'placed'.", len(bad))

    # --- Validate referential integrity ---
    unknown_mask = ~df["customer_id"].isin(valid_customer_ids)
    if unknown_mask.any():
        bad = df[unknown_mask].copy()
        log.warning(
            "[orders] %d order(s) reference unknown customer_ids: %s",
            len(bad),
            bad["customer_id"].unique().tolist(),
        )
        if unknown_customer_strategy == "quarantine":
            bad["quarantine_reason"] = "unknown_customer_id"
            quarantine_parts.append(bad)
            df = df[~unknown_mask]
            log.info("[orders] Quarantined %d unknown-customer order(s).", len(bad))
        else:  # "drop"
            df = df[~unknown_mask]
            log.info("[orders] Dropped %d unknown-customer order(s).", len(bad))

    quarantine = pd.concat(quarantine_parts, ignore_index=True) if quarantine_parts else pd.DataFrame()

    log.info(
        "[orders] Clean rows: %d | Quarantined: %d",
        len(df),
        len(quarantine),
    )
    return df, quarantine


# ---------------------------------------------------------------------------
# Order Items
# ---------------------------------------------------------------------------

def ingest_order_items(
    path: Path,
    valid_order_ids: set[int],
    nonpositive_strategy: str = "quarantine",
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Read order_items.csv, clean, and return (clean, quarantine).

    Transformations applied
    -----------------------
    * Cast quantity to int, unit_price to float.
    * Handle non-positive quantities and unit_prices per config:
        'quarantine': exclude those rows and log  ← chosen default
        'fix':        set quantity floor=1, unit_price floor=0.01
      Rationale: a zero/negative quantity or price is almost always bad data.
      Silently fixing masks upstream problems; quarantine is safer.
    * Filter items whose order_id is not in valid_order_ids (referential guard).
    """
    log.info("[order_items] Reading %s", path)
    df = pd.read_csv(
        path,
        dtype={"sku": "string", "category": "string"},
    )
    start_rows = len(df)
    log.info("[order_items] Raw rows: %d", start_rows)

    quarantine_parts: list[pd.DataFrame] = []

    # --- Cast types ---
    df["order_id"]   = df["order_id"].astype(int)
    df["line_no"]    = df["line_no"].astype(int)
    df["quantity"]   = pd.to_numeric(df["quantity"],   errors="coerce").fillna(0).astype(int)
    df["unit_price"] = pd.to_numeric(df["unit_price"], errors="coerce").fillna(0.0).round(2)

    # --- Non-positive quantity / unit_price ---
    bad_mask = (df["quantity"] <= 0) | (df["unit_price"] <= 0)
    if bad_mask.any():
        bad = df[bad_mask].copy()
        log.warning(
            "[order_items] %d row(s) with non-positive quantity or unit_price",
            len(bad),
        )
        if nonpositive_strategy == "quarantine":
            bad["quarantine_reason"] = bad.apply(
                lambda r: "non_positive_quantity" if r["quantity"] <= 0 else "non_positive_unit_price",
                axis=1,
            )
            quarantine_parts.append(bad)
            df = df[~bad_mask]
            log.info("[order_items] Quarantined %d non-positive row(s).", len(bad))
        else:  # "fix"
            df.loc[df["quantity"] <= 0,   "quantity"]   = 1
            df.loc[df["unit_price"] <= 0, "unit_price"] = 0.01
            log.info("[order_items] Fixed %d non-positive row(s) to floor values.", len(bad))

    # --- Referential guard (items for quarantined/missing orders) ---
    orphan_mask = ~df["order_id"].isin(valid_order_ids)
    if orphan_mask.any():
        bad = df[orphan_mask].copy()
        bad["quarantine_reason"] = "order_id_not_loaded"
        log.warning(
            "[order_items] %d item(s) reference order_ids not in clean orders: %s",
            len(bad),
            bad["order_id"].unique().tolist(),
        )
        quarantine_parts.append(bad)
        df = df[~orphan_mask]

    quarantine = pd.concat(quarantine_parts, ignore_index=True) if quarantine_parts else pd.DataFrame()

    log.info(
        "[order_items] Clean rows: %d | Quarantined: %d",
        len(df),
        len(quarantine),
    )
    return df, quarantine
