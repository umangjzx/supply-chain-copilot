# Databricks notebook source
# MAGIC %md
# MAGIC # 01 · Bronze ingest
# MAGIC Generates the source files into a Unity Catalog **Volume** (our "landing zone") and loads them,
# MAGIC unchanged, into `bronze_*` Delta tables with ingestion metadata.
# MAGIC
# MAGIC Works on **Databricks Free Edition** (serverless) and on Azure Databricks.
# MAGIC Run this notebook from a Git folder that contains the whole repo, so `../../src` is importable.

# COMMAND ----------

dbutils.widgets.text("catalog", "workspace")
dbutils.widgets.text("schema", "supply_chain")
catalog = dbutils.widgets.get("catalog")
schema = dbutils.widgets.get("schema")

# COMMAND ----------

import os
import shutil
import sys

sys.path.append(os.path.abspath("../../src"))
from copilot.data_generator import generate, write_bronze  # noqa: E402
from copilot.pipeline import BRONZE_TABLES  # noqa: E402

spark.sql(f"CREATE SCHEMA IF NOT EXISTS {catalog}.{schema}")
spark.sql(f"CREATE VOLUME IF NOT EXISTS {catalog}.{schema}.raw")
volume = f"/Volumes/{catalog}/{schema}/raw"

# COMMAND ----------

# MAGIC %md
# MAGIC ## Land the raw files
# MAGIC In a real deployment these would arrive from a POS system, a WMS and procurement (via Auto Loader,
# MAGIC Lakeflow Connect or partner ingestion). Here we generate them.

# COMMAND ----------

write_bronze(generate(seed=42), f"{volume}/landing", f"{volume}/docs")
shutil.copy("../../data/docs/inventory_replenishment_policy.md", f"{volume}/docs/")
display(dbutils.fs.ls(f"{volume}/landing"))

# COMMAND ----------

from pyspark.sql import functions as F

for name in BRONZE_TABLES:
    df = (
        spark.read.option("header", True).option("inferSchema", True)
        .csv(f"{volume}/landing/{name}.csv")
        .withColumn("_ingested_at", F.current_timestamp())
        .withColumn("_source_file", F.col("_metadata.file_path"))
    )
    df.write.mode("overwrite").option("overwriteSchema", True).saveAsTable(f"{catalog}.{schema}.bronze_{name}")
    print(f"bronze_{name}: {df.count():,} rows")
