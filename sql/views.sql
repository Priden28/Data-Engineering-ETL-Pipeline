-- =============================================================
-- views.sql  –  Analytics + data quality views (PostgreSQL 14+)
-- All views are non-materialised for simplicity.
-- Run via:  python main.py init  (called after schema.sql)
-- =============================================================

-- ----------------------------------------------------------------
-- ANALYTICS VIEWS
-- ----------------------------------------------------------------

-- 1. Daily metrics
CREATE OR REPLACE VIEW v_daily_metrics AS
SELECT
    order_ts::DATE                          AS date,
    COUNT(*)                                AS orders_count,
    SUM(total_amount)                       AS total_revenue,
    ROUND(AVG(total_amount), 2)             AS average_order_value
FROM orders
WHERE status NOT IN ('cancelled', 'refunded')  -- only revenue-generating statuses
GROUP BY order_ts::DATE
ORDER BY date;

-- ----------------------------------------------------------------
-- 2. Top 10 customers by lifetime spend
CREATE OR REPLACE VIEW v_top_customers AS
WITH customer_spend AS (
    SELECT
        o.customer_id,
        c.full_name,
        c.email,
        SUM(o.total_amount)                                              AS lifetime_spend,
        COUNT(o.order_id)                                                AS order_count,
        RANK() OVER (ORDER BY SUM(o.total_amount) DESC)                 AS spend_rank
    FROM orders o
    JOIN customers c ON c.customer_id = o.customer_id
    WHERE o.status NOT IN ('cancelled', 'refunded')
    GROUP BY o.customer_id, c.full_name, c.email
)
SELECT
    spend_rank,
    customer_id,
    full_name,
    email,
    lifetime_spend,
    order_count
FROM customer_spend
WHERE spend_rank <= 10
ORDER BY spend_rank;

-- ----------------------------------------------------------------
-- 3. Top 10 SKUs by revenue and units sold
CREATE OR REPLACE VIEW v_top_skus AS
WITH sku_stats AS (
    SELECT
        oi.sku,
        oi.category,
        SUM(oi.quantity)                                                 AS total_units_sold,
        SUM(oi.quantity * oi.unit_price)                                 AS total_revenue,
        RANK() OVER (ORDER BY SUM(oi.quantity * oi.unit_price) DESC)    AS revenue_rank
    FROM order_items oi
    JOIN orders o ON o.order_id = oi.order_id
    WHERE o.status NOT IN ('cancelled', 'refunded')
    GROUP BY oi.sku, oi.category
)
SELECT
    revenue_rank,
    sku,
    category,
    total_units_sold,
    total_revenue
FROM sku_stats
WHERE revenue_rank <= 10
ORDER BY revenue_rank;

-- ----------------------------------------------------------------
-- DATA QUALITY VIEWS
-- ----------------------------------------------------------------

-- DQ-1. Duplicate customers by lowercase email
--       (useful post-load to catch any ETL regression)
CREATE OR REPLACE VIEW v_dq_duplicate_emails AS
WITH email_counts AS (
    SELECT
        lower(email)            AS normalised_email,
        COUNT(*)                AS duplicate_count,
        array_agg(customer_id ORDER BY customer_id) AS customer_ids,
        MIN(signup_date)        AS earliest_signup
    FROM customers
    GROUP BY lower(email)
    HAVING COUNT(*) > 1
)
SELECT
    normalised_email,
    duplicate_count,
    customer_ids,
    earliest_signup
FROM email_counts
ORDER BY duplicate_count DESC, normalised_email;

-- ----------------------------------------------------------------
-- DQ-2. Orders referencing missing customers
--       (catches any FK bypass or quarantined-but-not-dropped rows)
CREATE OR REPLACE VIEW v_dq_orders_missing_customers AS
SELECT
    o.order_id,
    o.customer_id,
    o.order_ts,
    o.status,
    o.total_amount
FROM orders o
LEFT JOIN customers c ON c.customer_id = o.customer_id
WHERE c.customer_id IS NULL
ORDER BY o.order_id;

-- ----------------------------------------------------------------
-- OPTIONAL DQ VIEWS
-- ----------------------------------------------------------------

-- DQ-3. Order items with non-positive quantities or unit prices
CREATE OR REPLACE VIEW v_dq_nonpositive_items AS
SELECT
    order_id,
    line_no,
    sku,
    quantity,
    unit_price,
    category,
    CASE
        WHEN quantity   <= 0 THEN 'non-positive quantity'
        WHEN unit_price <= 0 THEN 'non-positive unit_price'
    END AS issue
FROM order_items
WHERE quantity <= 0 OR unit_price <= 0
ORDER BY order_id, line_no;

-- ----------------------------------------------------------------
-- DQ-4. Orders with a status outside the allowed set
--       (belt-and-suspenders; the CHECK constraint already blocks it)
CREATE OR REPLACE VIEW v_dq_invalid_status AS
SELECT
    order_id,
    customer_id,
    order_ts,
    status,
    total_amount
FROM orders
WHERE status NOT IN ('placed', 'shipped', 'cancelled', 'refunded')
ORDER BY order_id;
