"""Medallion pipeline: bronze (raw files) -> silver (clean, typed) -> gold (business-ready).

The silver and gold SQL is written in the common subset of DuckDB SQL and Databricks
Spark SQL, so the exact same statements build the local lakehouse and the Delta tables
in Unity Catalog (see databricks/notebooks/02_silver_gold.py).
"""

from __future__ import annotations

from pathlib import Path

BRONZE_TABLES = ["products", "stores", "suppliers", "sales", "inventory", "purchase_orders"]

SILVER_SQL = [
    """
    CREATE OR REPLACE TABLE silver_products AS
    SELECT DISTINCT TRIM(sku) AS sku, TRIM(product_name) AS product_name, TRIM(category) AS category,
           UPPER(TRIM(supplier_id)) AS supplier_id, CAST(unit_cost AS DOUBLE) AS unit_cost,
           CAST(unit_price AS DOUBLE) AS unit_price, CAST(shelf_life_days AS INT) AS shelf_life_days
    FROM bronze_products
    """,
    """
    CREATE OR REPLACE TABLE silver_stores AS
    SELECT DISTINCT UPPER(TRIM(store_id)) AS store_id, TRIM(store_name) AS store_name, TRIM(city) AS city,
           TRIM(region) AS region, TRIM(store_format) AS store_format
    FROM bronze_stores
    """,
    """
    CREATE OR REPLACE TABLE silver_suppliers AS
    SELECT DISTINCT UPPER(TRIM(supplier_id)) AS supplier_id, TRIM(supplier_name) AS supplier_name,
           TRIM(country) AS country, CAST(lead_time_days AS INT) AS lead_time_days,
           CAST(min_order_qty AS INT) AS min_order_qty, TRIM(payment_terms) AS payment_terms,
           TRIM(contract_doc) AS contract_doc
    FROM bronze_suppliers
    """,
    # Sales: normalise IDs, drop exact duplicates and impossible negative quantities.
    """
    CREATE OR REPLACE TABLE silver_sales AS
    SELECT DISTINCT CAST(sale_date AS DATE) AS sale_date, UPPER(TRIM(store_id)) AS store_id,
           TRIM(sku) AS sku, CAST(units_sold AS INT) AS units_sold, CAST(unit_price AS DOUBLE) AS unit_price,
           CAST(discount_pct AS DOUBLE) AS discount_pct, CAST(on_promo AS BOOLEAN) AS on_promo,
           CAST(revenue AS DOUBLE) AS revenue
    FROM bronze_sales
    WHERE CAST(units_sold AS INT) >= 0
    """,
    """
    CREATE OR REPLACE TABLE silver_inventory AS
    SELECT DISTINCT CAST(snapshot_date AS DATE) AS snapshot_date, UPPER(TRIM(store_id)) AS store_id,
           TRIM(sku) AS sku, CAST(on_hand_units AS INT) AS on_hand_units
    FROM bronze_inventory
    """,
    """
    CREATE OR REPLACE TABLE silver_purchase_orders AS
    SELECT DISTINCT TRIM(po_id) AS po_id, UPPER(TRIM(supplier_id)) AS supplier_id,
           UPPER(TRIM(store_id)) AS store_id, TRIM(sku) AS sku, CAST(quantity AS INT) AS quantity,
           CAST(unit_cost AS DOUBLE) AS unit_cost, CAST(order_date AS DATE) AS order_date,
           CAST(expected_date AS DATE) AS expected_date, CAST(received_date AS DATE) AS received_date,
           CAST(delay_days AS INT) AS delay_days, UPPER(TRIM(status)) AS status
    FROM bronze_purchase_orders
    """,
]

GOLD_SQL = [
    """
    CREATE OR REPLACE TABLE gold_sales_daily AS
    SELECT s.sale_date, s.store_id, st.store_name, st.region, s.sku, p.product_name, p.category,
           s.units_sold, s.revenue, ROUND(s.revenue - s.units_sold * p.unit_cost, 2) AS gross_margin,
           s.on_promo
    FROM silver_sales s
    JOIN silver_products p ON s.sku = p.sku
    JOIN silver_stores st ON s.store_id = st.store_id
    """,
    """
    CREATE OR REPLACE TABLE gold_inventory_health AS
    WITH snap AS (SELECT MAX(sale_date) AS d FROM silver_sales),
    demand AS (
        SELECT s.store_id, s.sku,
               SUM(CASE WHEN s.sale_date > snap.d - INTERVAL 28 DAYS THEN s.units_sold ELSE 0 END) / 28.0
                   AS avg_daily_demand_28d,
               SUM(CASE WHEN s.sale_date > snap.d - INTERVAL 7 DAYS THEN s.units_sold ELSE 0 END) / 7.0
                   AS avg_daily_demand_7d
        FROM silver_sales s CROSS JOIN snap
        GROUP BY s.store_id, s.sku
    ),
    open_po AS (
        SELECT store_id, sku, SUM(quantity) AS on_order_units, MIN(expected_date) AS next_delivery_date
        FROM silver_purchase_orders WHERE status = 'OPEN'
        GROUP BY store_id, sku
    ),
    base AS (
        SELECT i.snapshot_date, i.store_id, st.store_name, st.region, i.sku, p.product_name, p.category,
               p.supplier_id, sp.supplier_name, sp.lead_time_days, p.shelf_life_days,
               i.on_hand_units, COALESCE(o.on_order_units, 0) AS on_order_units, o.next_delivery_date,
               ROUND(d.avg_daily_demand_28d, 2) AS avg_daily_demand_28d,
               ROUND(d.avg_daily_demand_7d, 2) AS avg_daily_demand_7d,
               ROUND(d.avg_daily_demand_7d / NULLIF(d.avg_daily_demand_28d, 0), 2) AS demand_trend_ratio,
               GREATEST(d.avg_daily_demand_7d, d.avg_daily_demand_28d) AS planning_demand,
               ROUND(i.on_hand_units * p.unit_cost, 2) AS inventory_value
        FROM silver_inventory i
        JOIN silver_products p ON i.sku = p.sku
        JOIN silver_stores st ON i.store_id = st.store_id
        JOIN silver_suppliers sp ON p.supplier_id = sp.supplier_id
        LEFT JOIN demand d ON i.store_id = d.store_id AND i.sku = d.sku
        LEFT JOIN open_po o ON i.store_id = o.store_id AND i.sku = o.sku
    ),
    covered AS (
        SELECT *,
               ROUND(on_hand_units / NULLIF(planning_demand, 0), 1) AS days_of_cover,
               ROUND((on_hand_units + on_order_units) / NULLIF(planning_demand, 0), 1)
                   AS days_of_cover_incl_on_order
        FROM base
    )
    SELECT snapshot_date, store_id, store_name, region, sku, product_name, category, supplier_id,
           supplier_name, lead_time_days, shelf_life_days, on_hand_units, on_order_units,
           next_delivery_date, avg_daily_demand_28d, avg_daily_demand_7d, demand_trend_ratio,
           days_of_cover, days_of_cover_incl_on_order, inventory_value,
           CASE WHEN days_of_cover_incl_on_order < lead_time_days THEN 'HIGH'
                WHEN days_of_cover_incl_on_order < lead_time_days + 7 THEN 'MEDIUM'
                WHEN days_of_cover > 60 THEN 'OVERSTOCK'
                ELSE 'LOW' END AS stockout_risk
    FROM covered
    """,
    """
    CREATE OR REPLACE TABLE gold_supplier_scorecard AS
    SELECT sp.supplier_id, sp.supplier_name, sp.lead_time_days, sp.min_order_qty, sp.payment_terms,
           COUNT(po.po_id) AS total_pos,
           SUM(CASE WHEN po.status = 'RECEIVED' THEN 1 ELSE 0 END) AS received_pos,
           SUM(CASE WHEN po.status = 'OPEN' THEN 1 ELSE 0 END) AS open_pos,
           ROUND(AVG(CASE WHEN po.status = 'RECEIVED'
                          THEN CASE WHEN po.delay_days <= 0 THEN 1.0 ELSE 0.0 END END), 3) AS on_time_rate,
           ROUND(AVG(CASE WHEN po.status = 'RECEIVED' THEN po.delay_days END), 2) AS avg_delay_days,
           MAX(po.delay_days) AS max_delay_days,
           ROUND(SUM(po.quantity * po.unit_cost), 2) AS total_spend
    FROM silver_suppliers sp
    LEFT JOIN silver_purchase_orders po ON sp.supplier_id = po.supplier_id
    GROUP BY sp.supplier_id, sp.supplier_name, sp.lead_time_days, sp.min_order_qty, sp.payment_terms
    """,
]

# Where the agent writes its proposals. Created once and never overwritten by the pipeline.
PROPOSALS_DDL = """
CREATE TABLE IF NOT EXISTS proposed_purchase_orders (
    proposal_id STRING, created_at TIMESTAMP, store_id STRING, sku STRING, supplier_id STRING,
    quantity INT, unit_cost DOUBLE, total_cost DOUBLE, reason STRING, approval_level STRING,
    status STRING, decided_by STRING, decided_at TIMESTAMP, decision_note STRING
)
"""


def transformation_sql() -> list[str]:
    """Every silver and gold statement, in dependency order."""
    return [s.strip() for s in SILVER_SQL + GOLD_SQL] + [PROPOSALS_DDL.strip()]


def build_lakehouse_duckdb(con, raw_dir: Path) -> dict[str, int]:
    """Load bronze CSVs into DuckDB, run silver/gold, return row counts per table."""
    raw_dir = Path(raw_dir)
    for name in BRONZE_TABLES:
        path = (raw_dir / f"{name}.csv").as_posix().replace("'", "''")
        con.execute(f"CREATE OR REPLACE TABLE bronze_{name} AS SELECT * FROM read_csv_auto('{path}', header=true)")
    for statement in transformation_sql():
        con.execute(statement)
    tables = [r[0] for r in con.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main' ORDER BY 1").fetchall()]
    return {t: con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}
