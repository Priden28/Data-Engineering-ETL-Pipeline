# Data Pipeline — README

End-to-end ETL pipeline: CSV/JSONL → PostgreSQL → SQL analytics views.

## Requirements

- Python 3.10+
- PostgreSQL 14+

## Setup

```bash
# Install Python dependencies
pip install -r requirements.txt

# Configure — edit config.yaml or export env vars:
export DB_HOST=localhost
export DB_PORT=5432
export DB_NAME=pipeline_db
export DB_USER=postgres
export DB_PASSWORD=yourpassword

# Point to data files (or edit config.yaml)
export FILE_CUSTOMERS=data/customers.csv
export FILE_ORDERS=data/orders.jsonl
export FILE_ORDER_ITEMS=data/order_items.csv
```

## Usage

```bash
# 1. Create / update schema and views (idempotent)
python main.py init

# 2. Run the full ETL
python main.py run

# 3. (Optional) Generate REPORT.md
python main.py report

# Use a custom config file
python main.py run --config /path/to/my_config.yaml
```

## Pipeline behaviour

| Step | What happens |
|------|-------------|
| Ingest | Reads customers.csv, orders.jsonl, order_items.csv |
| Transform | Normalises emails, parses timestamps to UTC, resolves duplicates |
| Quarantine | Bad rows written to `logs/quarantine_*.csv`, not loaded |
| Load | Clean data loaded via PostgreSQL COPY (INSERT fallback) |
| Views | Analytics + DQ views created/updated by `init` |

## Quarantine strategies (configurable in config.yaml)

| Setting | Options | Default |
|---------|---------|---------|
| `unknown_customer_strategy` | `quarantine` / `drop` | `quarantine` |
| `invalid_status_strategy` | `quarantine` / `default` | `quarantine` |
| `nonpositive_items_strategy` | `quarantine` / `fix` | `quarantine` |

## Analytics views

| View | Description |
|------|-------------|
| `v_daily_metrics` | Daily order count, revenue, AOV |
| `v_top_customers` | Top 10 customers by lifetime spend |
| `v_top_skus` | Top 10 SKUs by revenue and units sold |
| `v_dq_duplicate_emails` | Duplicate email groups |
| `v_dq_orders_missing_customers` | Orders with no matching customer |
| `v_dq_nonpositive_items` | Items with zero/negative qty or price |
| `v_dq_invalid_status` | Orders with disallowed status values |

## Project layout

```
pipeline/
├── main.py              # Entry point
├── config.yaml          # Default configuration
├── config_loader.py     # Config loader (YAML + env vars)
├── logger.py            # Logging setup
├── transform.py         # Ingestion, validation, transformation
├── loader.py            # PostgreSQL load (COPY + INSERT fallback)
├── requirements.txt
├── SOLUTION.md          # Design decisions
├── REPORT.md            # Generated metrics report
├── sql/
│   ├── schema.sql       # DDL
│   └── views.sql        # Analytics + DQ views
└── logs/                # Runtime logs and quarantine files
```
