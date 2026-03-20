"""
tests/test_transform.py — pytest suite for transform.py

Run from the project root:
    pytest tests/ -v

Coverage
--------
  TestCustomers
    - email normalised to lowercase
    - mixed-case email normalised
    - invalid email (no @) quarantined
    - invalid email (no domain) quarantined
    - valid email passes through
    - duplicate email: earliest signup kept, later quarantined
    - duplicate email: tie broken by customer_id
    - missing country_code stored as null
    - is_active cast: true/false strings
    - signup_date parsed as date object
    - multiple issues in one file handled independently

  TestOrders
    - ISO-8601 timestamp with +02:00 offset converted to UTC
    - UTC timestamp unchanged
    - naive timestamp (no tz) treated as UTC
    - mixed-format timestamps (YYYY/MM/DD) parsed
    - invalid status quarantined (strategy=quarantine)
    - invalid status remapped (strategy=default)
    - all four valid statuses accepted
    - unknown customer_id quarantined (strategy=quarantine)
    - unknown customer_id dropped (strategy=drop)
    - total_amount rounded to 2 decimal places
    - order_id and customer_id cast to int

  TestOrderItems
    - zero quantity quarantined
    - negative quantity quarantined
    - zero unit_price quarantined
    - negative unit_price quarantined
    - fix strategy: zero quantity floored to 1
    - fix strategy: zero unit_price floored to 0.01
    - orphan order_id (not in valid set) quarantined
    - valid row passes through with correct types
    - multiple line items for same order both loaded
    - composite primary key (order_id, line_no) preserved
"""

from __future__ import annotations

import io
import pathlib
import textwrap

import pandas as pd
import pytest

# Make sure the project root is importable when running from tests/
import sys
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))

import transform


# ─────────────────────────────────────────────────────────────────────────────
# Shared fixtures and helpers
# ─────────────────────────────────────────────────────────────────────────────

CUSTOMERS_HEADER = "customer_id,email,full_name,signup_date,country_code,is_active"
ITEMS_HEADER     = "order_id,line_no,sku,quantity,unit_price,category"


def _customers_file(rows: str, tmp_path: pathlib.Path) -> pathlib.Path:
    """Write a customers CSV to a temp file and return its path."""
    p = tmp_path / "customers.csv"
    p.write_text(f"{CUSTOMERS_HEADER}\n{textwrap.dedent(rows).strip()}", encoding="utf-8")
    return p


def _orders_file(rows: str, tmp_path: pathlib.Path) -> pathlib.Path:
    """Write an orders JSONL to a temp file and return its path."""
    p = tmp_path / "orders.jsonl"
    p.write_text(textwrap.dedent(rows).strip(), encoding="utf-8")
    return p


def _items_file(rows: str, tmp_path: pathlib.Path) -> pathlib.Path:
    """Write an order_items CSV to a temp file and return its path."""
    p = tmp_path / "order_items.csv"
    p.write_text(f"{ITEMS_HEADER}\n{textwrap.dedent(rows).strip()}", encoding="utf-8")
    return p


def _order_row(
    order_id: int = 1,
    customer_id: int = 1,
    order_ts: str = "2024-03-01T09:00:00Z",
    status: str = "placed",
    total_amount: float = 100.0,
    currency: str = "ZAR",
) -> str:
    return (
        f'{{"order_id":{order_id},"customer_id":{customer_id},'
        f'"order_ts":"{order_ts}","status":"{status}",'
        f'"total_amount":{total_amount},"currency":"{currency}"}}'
    )


# ─────────────────────────────────────────────────────────────────────────────
# Customers
# ─────────────────────────────────────────────────────────────────────────────

class TestCustomers:

    def test_email_lowercased(self, tmp_path):
        clean, q = transform.ingest_customers(
            _customers_file("1,Jane.DOE@Example.COM,Jane,2024-01-01,ZA,true", tmp_path)
        )
        assert clean.iloc[0]["email"] == "jane.doe@example.com"
        assert len(q) == 0

    def test_already_lowercase_unchanged(self, tmp_path):
        clean, q = transform.ingest_customers(
            _customers_file("1,jane@example.com,Jane,2024-01-01,ZA,true", tmp_path)
        )
        assert clean.iloc[0]["email"] == "jane@example.com"

    def test_invalid_email_no_at_quarantined(self, tmp_path):
        clean, q = transform.ingest_customers(
            _customers_file("1,bademail,Bad,2024-01-01,ZA,true", tmp_path)
        )
        assert len(clean) == 0
        assert len(q) == 1
        assert q.iloc[0]["quarantine_reason"] == "invalid_email_format"

    def test_invalid_email_no_domain_quarantined(self, tmp_path):
        clean, q = transform.ingest_customers(
            _customers_file("1,user@,Bad,2024-01-01,ZA,true", tmp_path)
        )
        assert len(clean) == 0
        assert q.iloc[0]["quarantine_reason"] == "invalid_email_format"

    def test_valid_email_passes(self, tmp_path):
        clean, q = transform.ingest_customers(
            _customers_file("1,user@domain.co.za,Valid,2024-01-01,ZA,true", tmp_path)
        )
        assert len(clean) == 1
        assert len(q) == 0

    def test_duplicate_email_keeps_earliest_signup(self, tmp_path):
        clean, q = transform.ingest_customers(
            _customers_file(
                "1,dup@example.com,Early,2024-01-01,ZA,true\n"
                "2,dup@example.com,Late,2024-06-01,ZA,true",
                tmp_path,
            )
        )
        assert len(clean) == 1
        assert clean.iloc[0]["customer_id"] == 1
        assert len(q) == 1
        assert q.iloc[0]["quarantine_reason"] == "duplicate_email_later_signup"

    def test_duplicate_email_tie_broken_by_customer_id(self, tmp_path):
        """Same signup date — lower customer_id wins."""
        clean, q = transform.ingest_customers(
            _customers_file(
                "10,tie@example.com,First,2024-01-01,ZA,true\n"
                "2,tie@example.com,Second,2024-01-01,ZA,true",
                tmp_path,
            )
        )
        assert len(clean) == 1
        assert clean.iloc[0]["customer_id"] == 2  # lower id wins

    def test_missing_country_code_is_null(self, tmp_path):
        clean, _ = transform.ingest_customers(
            _customers_file("1,valid@example.com,No Country,2024-01-01,,true", tmp_path)
        )
        assert pd.isna(clean.iloc[0]["country_code"])

    def test_is_active_true_string(self, tmp_path):
        clean, _ = transform.ingest_customers(
            _customers_file("1,a@example.com,A,2024-01-01,ZA,true", tmp_path)
        )
        assert clean.iloc[0]["is_active"] == True  # noqa: E712

    def test_is_active_false_string(self, tmp_path):
        clean, _ = transform.ingest_customers(
            _customers_file("1,a@example.com,A,2024-01-01,ZA,false", tmp_path)
        )
        assert clean.iloc[0]["is_active"] == False  # noqa: E712

    def test_signup_date_is_date_object(self, tmp_path):
        import datetime
        clean, _ = transform.ingest_customers(
            _customers_file("1,a@example.com,A,2024-03-15,ZA,true", tmp_path)
        )
        assert isinstance(clean.iloc[0]["signup_date"], datetime.date)
        assert clean.iloc[0]["signup_date"].month == 3
        assert clean.iloc[0]["signup_date"].day == 15

    def test_multiple_issues_handled_independently(self, tmp_path):
        """Bad email and duplicate in same file — each handled separately."""
        clean, q = transform.ingest_customers(
            _customers_file(
                "1,good@example.com,Good,2024-01-01,ZA,true\n"
                "2,bademail,Bad,2024-01-01,ZA,true\n"
                "3,good@example.com,GoodDup,2024-06-01,ZA,true",
                tmp_path,
            )
        )
        assert len(clean) == 1
        assert clean.iloc[0]["customer_id"] == 1
        assert len(q) == 2
        reasons = set(q["quarantine_reason"].tolist())
        assert "invalid_email_format" in reasons
        assert "duplicate_email_later_signup" in reasons


# ─────────────────────────────────────────────────────────────────────────────
# Orders
# ─────────────────────────────────────────────────────────────────────────────

class TestOrders:

    def test_timestamp_offset_converted_to_utc(self, tmp_path):
        """2024-03-01T08:00:00+02:00 → 2024-03-01T06:00:00+00:00"""
        clean, _ = transform.ingest_orders(
            _orders_file(_order_row(order_ts="2024-03-01T08:00:00+02:00"), tmp_path),
            valid_customer_ids={1},
        )
        ts = clean.iloc[0]["order_ts"]
        assert ts.hour == 6
        assert str(ts.tzinfo) in ("UTC", "utc", "+00:00")

    def test_utc_timestamp_unchanged(self, tmp_path):
        clean, _ = transform.ingest_orders(
            _orders_file(_order_row(order_ts="2024-03-01T09:00:00Z"), tmp_path),
            valid_customer_ids={1},
        )
        ts = clean.iloc[0]["order_ts"]
        assert ts.hour == 9

    def test_naive_timestamp_treated_as_utc(self, tmp_path):
        clean, _ = transform.ingest_orders(
            _orders_file(_order_row(order_ts="2024-03-03 11:30:00"), tmp_path),
            valid_customer_ids={1},
        )
        ts = clean.iloc[0]["order_ts"]
        assert ts.hour == 11
        assert ts.tzinfo is not None

    def test_slash_format_timestamp_parsed(self, tmp_path):
        clean, _ = transform.ingest_orders(
            _orders_file(_order_row(order_ts="2024/03/04 12:00:00"), tmp_path),
            valid_customer_ids={1},
        )
        ts = clean.iloc[0]["order_ts"]
        assert ts.day == 4
        assert ts.hour == 12

    def test_invalid_status_quarantined(self, tmp_path):
        clean, q = transform.ingest_orders(
            _orders_file(_order_row(status="processing"), tmp_path),
            valid_customer_ids={1},
            invalid_status_strategy="quarantine",
        )
        assert len(clean) == 0
        assert len(q) == 1
        assert q.iloc[0]["quarantine_reason"] == "invalid_status"

    def test_invalid_status_remapped_to_placed(self, tmp_path):
        clean, q = transform.ingest_orders(
            _orders_file(_order_row(status="processing"), tmp_path),
            valid_customer_ids={1},
            invalid_status_strategy="default",
        )
        assert len(clean) == 1
        assert clean.iloc[0]["status"] == "placed"
        assert len(q) == 0

    @pytest.mark.parametrize("status", ["placed", "shipped", "cancelled", "refunded"])
    def test_all_valid_statuses_accepted(self, status, tmp_path):
        clean, q = transform.ingest_orders(
            _orders_file(_order_row(status=status), tmp_path),
            valid_customer_ids={1},
        )
        assert len(clean) == 1
        assert len(q) == 0

    def test_unknown_customer_quarantined(self, tmp_path):
        clean, q = transform.ingest_orders(
            _orders_file(_order_row(customer_id=999), tmp_path),
            valid_customer_ids={1},
            unknown_customer_strategy="quarantine",
        )
        assert len(clean) == 0
        assert q.iloc[0]["quarantine_reason"] == "unknown_customer_id"

    def test_unknown_customer_dropped(self, tmp_path):
        clean, q = transform.ingest_orders(
            _orders_file(_order_row(customer_id=999), tmp_path),
            valid_customer_ids={1},
            unknown_customer_strategy="drop",
        )
        assert len(clean) == 0
        assert len(q) == 0  # dropped silently, not quarantined

    def test_total_amount_rounded_to_2dp(self, tmp_path):
        clean, _ = transform.ingest_orders(
            _orders_file(_order_row(total_amount=99.999), tmp_path),
            valid_customer_ids={1},
        )
        assert clean.iloc[0]["total_amount"] == 100.00

    def test_order_id_cast_to_int(self, tmp_path):
        clean, _ = transform.ingest_orders(
            _orders_file(_order_row(order_id=1001), tmp_path),
            valid_customer_ids={1},
        )
        assert isinstance(clean.iloc[0]["order_id"], (int,))

    def test_known_customer_passes_through(self, tmp_path):
        clean, q = transform.ingest_orders(
            _orders_file(_order_row(customer_id=42), tmp_path),
            valid_customer_ids={42},
        )
        assert len(clean) == 1
        assert len(q) == 0


# ─────────────────────────────────────────────────────────────────────────────
# Order Items
# ─────────────────────────────────────────────────────────────────────────────

class TestOrderItems:

    def test_zero_quantity_quarantined(self, tmp_path):
        clean, q = transform.ingest_order_items(
            _items_file("1,1,SKU-A,0,10.00,Electronics", tmp_path),
            valid_order_ids={1},
        )
        assert len(clean) == 0
        assert q.iloc[0]["quarantine_reason"] == "non_positive_quantity"

    def test_negative_quantity_quarantined(self, tmp_path):
        clean, q = transform.ingest_order_items(
            _items_file("1,1,SKU-A,-5,10.00,Electronics", tmp_path),
            valid_order_ids={1},
        )
        assert len(clean) == 0
        assert q.iloc[0]["quarantine_reason"] == "non_positive_quantity"

    def test_zero_unit_price_quarantined(self, tmp_path):
        clean, q = transform.ingest_order_items(
            _items_file("1,1,SKU-A,1,0.00,Electronics", tmp_path),
            valid_order_ids={1},
        )
        assert len(clean) == 0
        assert q.iloc[0]["quarantine_reason"] == "non_positive_unit_price"

    def test_negative_unit_price_quarantined(self, tmp_path):
        clean, q = transform.ingest_order_items(
            _items_file("1,1,SKU-A,1,-9.99,Electronics", tmp_path),
            valid_order_ids={1},
        )
        assert len(clean) == 0
        assert q.iloc[0]["quarantine_reason"] == "non_positive_unit_price"

    def test_fix_strategy_floors_quantity(self, tmp_path):
        clean, q = transform.ingest_order_items(
            _items_file("1,1,SKU-A,0,10.00,Electronics", tmp_path),
            valid_order_ids={1},
            nonpositive_strategy="fix",
        )
        assert len(clean) == 1
        assert clean.iloc[0]["quantity"] == 1
        assert len(q) == 0

    def test_fix_strategy_floors_unit_price(self, tmp_path):
        clean, q = transform.ingest_order_items(
            _items_file("1,1,SKU-A,1,0.00,Electronics", tmp_path),
            valid_order_ids={1},
            nonpositive_strategy="fix",
        )
        assert len(clean) == 1
        assert clean.iloc[0]["unit_price"] == 0.01
        assert len(q) == 0

    def test_orphan_order_id_quarantined(self, tmp_path):
        clean, q = transform.ingest_order_items(
            _items_file("999,1,SKU-A,1,10.00,Electronics", tmp_path),
            valid_order_ids={1},
        )
        assert len(clean) == 0
        assert q.iloc[0]["quarantine_reason"] == "order_id_not_loaded"

    def test_valid_row_passes_through(self, tmp_path):
        clean, q = transform.ingest_order_items(
            _items_file("1,1,SKU-A,3,29.99,Electronics", tmp_path),
            valid_order_ids={1},
        )
        assert len(clean) == 1
        assert len(q) == 0
        row = clean.iloc[0]
        assert row["quantity"] == 3
        assert row["unit_price"] == 29.99
        assert row["sku"] == "SKU-A"
        assert row["category"] == "Electronics"

    def test_multiple_line_items_same_order(self, tmp_path):
        clean, q = transform.ingest_order_items(
            _items_file(
                "1,1,SKU-A,1,10.00,Electronics\n"
                "1,2,SKU-B,2,5.00,Books",
                tmp_path,
            ),
            valid_order_ids={1},
        )
        assert len(clean) == 2
        assert len(q) == 0

    def test_composite_key_order_id_and_line_no_preserved(self, tmp_path):
        clean, _ = transform.ingest_order_items(
            _items_file(
                "10,1,SKU-X,1,50.00,Home\n"
                "10,2,SKU-Y,3,15.00,Home",
                tmp_path,
            ),
            valid_order_ids={10},
        )
        assert set(clean["line_no"].tolist()) == {1, 2}
        assert all(clean["order_id"] == 10)

    def test_mixed_valid_and_invalid_rows(self, tmp_path):
        """Only the valid row loads; bad rows go to quarantine."""
        clean, q = transform.ingest_order_items(
            _items_file(
                "1,1,GOOD,2,15.00,Books\n"
                "1,2,ZERO-QTY,0,15.00,Books\n"
                "1,3,ZERO-PRICE,1,0.00,Books",
                tmp_path,
            ),
            valid_order_ids={1},
        )
        assert len(clean) == 1
        assert clean.iloc[0]["sku"] == "GOOD"
        assert len(q) == 2
