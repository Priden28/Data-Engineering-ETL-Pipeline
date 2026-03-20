# SOLUTION.md

## Project layout

```
pipeline/
├── main.py             # Entry point (init | run | report)
├── config.yaml         # Default config (all values env-overridable)
├── config_loader.py    # YAML + env-var config loader
├── logger.py           # Logging setup (stdout + rotating file)
├── transform.py        # Ingestion, validation, transformation
├── loader.py           # PostgreSQL load (COPY primary, INSERT fallback)
├── sql/
│   ├── schema.sql      # DDL: tables, PKs, FKs, constraints
│   └── views.sql       # Analytics + DQ views
└── logs/               # Created at runtime
    ├── pipeline.log
    ├── quarantine_customers.csv
    ├── quarantine_orders.csv
    └── quarantine_order_items.csv
```

---

## Quick start

```bash
# 1. Set database credentials (or edit config.yaml)
export DB_HOST=localhost DB_PORT=5432 DB_NAME=pipeline_db \
       DB_USER=postgres DB_PASSWORD=yourpassword

# 2. Point to the data files
export FILE_CUSTOMERS=data/customers.csv \
       FILE_ORDERS=data/orders.jsonl \
       FILE_ORDER_ITEMS=data/order_items.csv

# 3. Create schema + views
python main.py init

# 4. Run ETL
python main.py run

# 5. (Optional) Generate REPORT.md
python main.py report
```

---

## Schema decisions

### customers

| Decision | Rationale |
|----------|-----------|
| `email TEXT NOT NULL` with `CHECK (email = lower(email))` + `UNIQUE (email)` | Enforces lowercase storage and uniqueness without requiring the `citext` extension. The ETL normalises before insert; the constraint is a belt-and-suspenders guard. |
| `country_code CHAR(2)` nullable | Source data legitimately omits it (customer 3). Making it NOT NULL would reject valid records. |
| `is_active BOOLEAN NOT NULL DEFAULT TRUE` | A missing flag means active; defaulting avoids data loss. |

### orders

| Decision | Rationale |
|----------|-----------|
| `order_ts TIMESTAMPTZ NOT NULL` | All timestamps are normalised to UTC in the ETL. Storing as TIMESTAMPTZ makes timezone arithmetic unambiguous. |
| `CHECK (status IN (...))` | Simple allow-list constraint. Avoids a separate lookup table for four values while still enforcing the domain. |
| `total_amount NUMERIC(12,2) CHECK (>= 0)` | Cancelled/refunded orders legitimately have 0.00. Negative amounts are not expected and are flagged. |
| FK `customer_id → customers` with `ON DELETE RESTRICT` | Prevents orphan orders if a customer is deleted. |

### order_items

| Decision | Rationale |
|----------|-----------|
| Composite PK `(order_id, line_no)` | Natural key; line numbers are unique per order. |
| `CHECK (quantity > 0)` and `CHECK (unit_price > 0)` | Zero/negative values are data errors, not valid business states. |
| FK `order_id → orders` with `ON DELETE CASCADE` | Items are meaningless without their parent order; cascade keeps the DB clean. |
| `category` nullable | Source omits it on some rows; it is descriptive, not operational. |

---

## ETL decisions

### Duplicate emails (customers)
**Strategy: keep earliest signup, quarantine later duplicates.**

The row with the earliest `signup_date` is treated as the canonical account.
If `signup_date` ties, the lower `customer_id` wins (i.e. earlier insert in the source).
Later rows go to `logs/quarantine_customers.csv` with reason `duplicate_email_later_signup`.

Alternatives considered:
- Keep latest signup: would discard the older (likely primary) account.
- Merge: too complex without a clear merge key; out of scope for this pipeline.

### Invalid order status values
**Strategy: quarantine (configurable via `invalid_status_strategy`).**

Orders with a `status` not in `{placed, shipped, cancelled, refunded}` are written to
`logs/quarantine_orders.csv` with reason `invalid_status` and excluded from the load.

The config supports `"default"` to remap to `"placed"` instead.

In the sample data, `status: "processing"` (order 1004) is invalid.

### Orders referencing unknown customers
**Strategy: quarantine (configurable via `unknown_customer_strategy`).**

An order for `customer_id=999` (not in customers.csv) is quarantined with reason
`unknown_customer_id`.  This preserves the data for later reconciliation.

The config supports `"drop"` to silently discard instead.

### Non-positive quantities / unit_prices
**Strategy: quarantine (configurable via `nonpositive_items_strategy`).**

Line items where `quantity <= 0` or `unit_price <= 0` go to
`logs/quarantine_order_items.csv` with the specific reason.

The config supports `"fix"` to floor-correct (quantity→1, unit_price→0.01) instead.

---

## Load strategy

**Primary: client-side `COPY FROM STDIN`** via psycopg v3's `conn.copy()`.

- Fastest bulk-load path in PostgreSQL (single network round-trip per batch).
- psycopg v3 exposes it cleanly; no server-side file access needed.
- Data is serialised as tab-delimited text with `\N` for NULLs.

**Fallback: batched `executemany()` with `ON CONFLICT DO NOTHING`.**

Triggered automatically if COPY raises an exception (e.g. a stray constraint
violation that slipped past the transform).  Batch size defaults to 500 rows.
`ON CONFLICT DO NOTHING` makes the load idempotent on re-run.

---

## Analytics views

| View | Description |
|------|-------------|
| `v_daily_metrics` | Date-level orders, revenue, AOV (excludes cancelled/refunded) |
| `v_top_customers` | Top 10 by lifetime spend with RANK() window function |
| `v_top_skus` | Top 10 SKUs by revenue with RANK() window function |
| `v_dq_duplicate_emails` | Groups of duplicate lowercase emails (post-load DQ check) |
| `v_dq_orders_missing_customers` | Orders with no matching customer (LEFT JOIN guard) |
| `v_dq_nonpositive_items` | Items violating positive-value constraint (optional) |
| `v_dq_invalid_status` | Orders with disallowed status values (optional) |

---

## Stretch: REPORT.md generation (Anthropic API)

`python main.py report` queries all analytics views, formats results as markdown
tables, and writes `REPORT.md`.  To wire in AI-generated narrative:

```python
from anthropic import Anthropic
client = Anthropic()
response = client.messages.create(
    model="claude-opus-4-6",
    max_tokens=1024,
    messages=[{
        "role": "user",
        "content": f"Summarise these pipeline metrics in plain English:\n{data_as_text}"
    }]
)
report_text = response.content[0].text
```

Replace the stub block in `cmd_report()` in `main.py` with the above.

---

## Sample data issues handled

| Issue | Source | Handling |
|-------|--------|----------|
| Mixed-case email (`JOHN.Smith@Example.com`) | customers.csv | Normalised to lowercase |
| Missing country_code | customers.csv row 3 | Stored as NULL |
| Duplicate email (`dup.email@example.com`) | customers.csv rows 4 & 5 | Kept row 4 (earliest signup); row 5 quarantined |
| Invalid email (`bademail`, no @) | customers.csv row 6 | Quarantined |
| Mixed timestamp formats | orders.jsonl | All parsed and normalised to UTC |
| Unknown customer_id 999 | orders.jsonl row 3 | Quarantined |
| Invalid status `processing` | orders.jsonl row 4 | Quarantined |
| Zero quantity (D-333, H-655) | order_items.csv | Quarantined |
| Zero unit_price (E-777, H-655) | order_items.csv | Quarantined |
| Items for quarantined orders | order_items.csv | Excluded (referential guard) |
