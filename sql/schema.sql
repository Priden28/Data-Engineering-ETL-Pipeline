-- =============================================================
-- schema.sql  –  Pipeline database schema (PostgreSQL 14+)
-- Run via:  python main.py init
-- Idempotent: uses IF NOT EXISTS / CREATE OR REPLACE
-- =============================================================

-- ----------------------------------------------------------------
-- 1. customers
-- ----------------------------------------------------------------
CREATE TABLE IF NOT EXISTS customers (
    customer_id  INTEGER      PRIMARY KEY,
    email        TEXT         NOT NULL,
    full_name    TEXT         NOT NULL,
    signup_date  DATE         NOT NULL,
    country_code CHAR(2),                      -- nullable: source may omit it
    is_active    BOOLEAN      NOT NULL DEFAULT TRUE,

    -- Enforce lowercase storage + uniqueness without pg_trgm or citext.
    -- The ETL normalises to lowercase before insert; this constraint
    -- catches any bypass that re-introduces mixed-case rows.
    CONSTRAINT customers_email_lower_check CHECK (email = lower(email)),
    CONSTRAINT customers_email_uq          UNIQUE (email)
);

-- ----------------------------------------------------------------
-- 2. orders
-- ----------------------------------------------------------------
CREATE TABLE IF NOT EXISTS orders (
    order_id     BIGINT       PRIMARY KEY,
    customer_id  INTEGER      NOT NULL
                               REFERENCES customers(customer_id)
                               ON DELETE RESTRICT,
    order_ts     TIMESTAMPTZ  NOT NULL,
    status       TEXT         NOT NULL,
    total_amount NUMERIC(12,2) NOT NULL,
    currency     CHAR(3)      NOT NULL DEFAULT 'ZAR',

    CONSTRAINT orders_status_check CHECK (
        status IN ('placed', 'shipped', 'cancelled', 'refunded')
    ),
    CONSTRAINT orders_total_amount_check CHECK (total_amount >= 0)
);

-- ----------------------------------------------------------------
-- 3. order_items
-- ----------------------------------------------------------------
CREATE TABLE IF NOT EXISTS order_items (
    order_id    BIGINT        NOT NULL
                               REFERENCES orders(order_id)
                               ON DELETE CASCADE,
    line_no     INTEGER       NOT NULL,
    sku         TEXT          NOT NULL,
    quantity    INTEGER       NOT NULL,
    unit_price  NUMERIC(12,2) NOT NULL,
    category    TEXT,

    PRIMARY KEY (order_id, line_no),

    CONSTRAINT order_items_quantity_positive   CHECK (quantity   > 0),
    CONSTRAINT order_items_unit_price_positive CHECK (unit_price > 0)
);
