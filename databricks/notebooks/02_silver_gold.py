# Databricks notebook source
# MAGIC %md
# MAGIC # 02 · Silver and gold
# MAGIC Runs the **same SQL** as the local DuckDB lakehouse (`src/copilot/pipeline.py`), so what you test on
# MAGIC your laptop is what runs here. Silver cleans and types the data; gold produces the business tables the
# MAGIC agent queries. Then it checks data quality and documents the tables in Unity Catalog.

# COMMAND ----------

dbutils.widgets.text("catalog", "workspace")
dbutils.widgets.text("schema", "supply_chain")
catalog = dbutils.widgets.get("catalog")
schema = dbutils.widgets.get("schema")

import os
import sys

sys.path.append(os.path.abspath("../../src"))
from copilot.pipeline import transformation_sql  # noqa: E402
from copilot.tools import TABLE_DOCS  # noqa: E402

spark.sql(f"USE CATALOG {catalog}")
spark.sql(f"USE SCHEMA {schema}")

# COMMAND ----------

for statement in transformation_sql():
    target = statement.split("TABLE", 1)[1].split()[0] if "TABLE" in statement else "?"
    target = target if target != "IF" else statement.split("EXISTS", 1)[1].split()[0]
    spark.sql(statement)
    print("built", target)

# COMMAND ----------

# MAGIC %md
# MAGIC ## Data-quality checks
# MAGIC Fail the job loudly if the pipeline produced something wrong.

# COMMAND ----------

def scalar(sql):
    return spark.sql(sql).collect()[0][0]

checks = {
    "no negative sales": scalar("SELECT COUNT(*) FROM silver_sales WHERE units_sold < 0") == 0,
    "no duplicate sales rows": scalar(
        "SELECT COUNT(*) - COUNT(DISTINCT sale_date, store_id, sku) FROM silver_sales") == 0,
    "store ids normalised": scalar("SELECT COUNT(*) FROM silver_sales WHERE store_id <> UPPER(TRIM(store_id))") == 0,
    "every inventory row in gold": scalar("SELECT COUNT(*) FROM silver_inventory") == scalar(
        "SELECT COUNT(*) FROM gold_inventory_health"),
    "risk classified": scalar("SELECT COUNT(*) FROM gold_inventory_health WHERE stockout_risk IS NULL") == 0,
}
for name, ok in checks.items():
    print(("PASS " if ok else "FAIL ") + name)
assert all(checks.values()), "Data-quality checks failed"

# COMMAND ----------

# Document tables in Unity Catalog (also helps Genie and the agent's describe_table)
for table, doc in TABLE_DOCS.items():
    spark.sql(f"COMMENT ON TABLE {table} IS '{doc.replace(chr(39), '')}'")

display(spark.sql("SELECT stockout_risk, COUNT(*) AS items FROM gold_inventory_health GROUP BY 1 ORDER BY 2 DESC"))

# COMMAND ----------

display(spark.sql("""
  SELECT store_name, sku, product_name, on_hand_units, avg_daily_demand_7d, days_of_cover, lead_time_days, supplier_name
  FROM gold_inventory_health WHERE stockout_risk = 'HIGH' ORDER BY days_of_cover
"""))
