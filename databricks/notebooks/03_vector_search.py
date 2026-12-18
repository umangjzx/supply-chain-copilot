# Databricks notebook source
# MAGIC %md
# MAGIC # 03 · Contract and policy index (Mosaic AI Vector Search)
# MAGIC Chunks the supplier contracts and the replenishment policy into a Delta table, then builds a
# MAGIC **Delta Sync** vector index with Databricks-managed embeddings (`databricks-gte-large-en`).
# MAGIC Re-running syncs the index after documents change.
# MAGIC
# MAGIC If Vector Search is not available in your workspace, skip this notebook: the agent falls back to
# MAGIC local BM25 keyword search over the same documents.

# COMMAND ----------

# MAGIC %pip install -q -U databricks-vectorsearch
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "workspace")
dbutils.widgets.text("schema", "supply_chain")
dbutils.widgets.text("vs_endpoint", "copilot-vs")
catalog = dbutils.widgets.get("catalog")
schema = dbutils.widgets.get("schema")
endpoint = dbutils.widgets.get("vs_endpoint")
source_table = f"{catalog}.{schema}.doc_chunks"
index_name = f"{catalog}.{schema}.doc_chunks_index"

import os
import sys
from dataclasses import asdict

sys.path.append(os.path.abspath("../../src"))
from copilot.rag import load_chunks  # noqa: E402

# COMMAND ----------

chunks = load_chunks(f"/Volumes/{catalog}/{schema}/raw/docs")
spark.createDataFrame([asdict(c) for c in chunks]).write.mode("overwrite").saveAsTable(source_table)
spark.sql(f"ALTER TABLE {source_table} SET TBLPROPERTIES (delta.enableChangeDataFeed = true)")
print(f"{len(chunks)} chunks -> {source_table}")

# COMMAND ----------

from databricks.vector_search.client import VectorSearchClient

vsc = VectorSearchClient(disable_notice=True)
if endpoint not in [e["name"] for e in vsc.list_endpoints().get("endpoints", [])]:
    vsc.create_endpoint_and_wait(name=endpoint, endpoint_type="STANDARD")

try:
    index = vsc.get_index(endpoint_name=endpoint, index_name=index_name)
    index.sync()
    print("Index exists; sync triggered")
except Exception:  # index does not exist yet
    index = vsc.create_delta_sync_index_and_wait(
        endpoint_name=endpoint,
        index_name=index_name,
        source_table_name=source_table,
        pipeline_type="TRIGGERED",
        primary_key="chunk_id",
        embedding_source_column="text",
        embedding_model_endpoint_name="databricks-gte-large-en",
    )
    print("Index created")

# COMMAND ----------

hits = index.similarity_search(query_text="GreenLeaf penalty for late delivery",
                               columns=["doc", "section", "text"], num_results=3)
display(hits["result"]["data_array"])
print(f"Set VECTOR_SEARCH_INDEX={index_name} for the agent")
