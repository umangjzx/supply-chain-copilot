# Databricks notebook source
# MAGIC %md
# MAGIC # 04 · Run, evaluate and deploy the agent
# MAGIC 1. Run the copilot **inside Databricks** (Spark backend + a Foundation Model API endpoint) with MLflow tracing.
# MAGIC 2. **Evaluate** it on `evals/eval_set.jsonl` and log the scores to an MLflow experiment.
# MAGIC 3. **Log** it as an MLflow `ResponsesAgent`, **register** it in Unity Catalog and **deploy** it to a
# MAGIC    Model Serving endpoint with the Agent Framework (review app included).
# MAGIC
# MAGIC Steps 1-2 work on Free Edition. Step 3 needs Model Serving and a SQL warehouse; Free Edition has
# MAGIC limits on serving, so skip it there if it is not available.

# COMMAND ----------

# MAGIC %pip install -q -U "mlflow>=3.1" databricks-agents databricks-sdk databricks-vectorsearch openai httpx
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "workspace")
dbutils.widgets.text("schema", "supply_chain")
dbutils.widgets.text("llm_endpoint", "databricks-meta-llama-3-3-70b-instruct")
dbutils.widgets.text("warehouse_id", "")
dbutils.widgets.text("vector_search_index", "")
cfg = {k: dbutils.widgets.get(k) for k in ["catalog", "schema", "llm_endpoint", "warehouse_id", "vector_search_index"]}

import os
import sys

sys.path.append(os.path.abspath("../../src"))
os.environ.update({
    "COPILOT_BACKEND": "spark", "LLM_PROVIDER": "databricks", "LLM_MODEL": cfg["llm_endpoint"],
    "DATABRICKS_CATALOG": cfg["catalog"], "DATABRICKS_SCHEMA": cfg["schema"],
    "VECTOR_SEARCH_INDEX": cfg["vector_search_index"],
    "DOCS_DIR": f"/Volumes/{cfg['catalog']}/{cfg['schema']}/raw/docs",
})

import mlflow  # noqa: E402

mlflow.openai.autolog()
from copilot.agent import build_agent  # noqa: E402

agent = build_agent(spark=spark)
print("retriever:", agent.ctx.retriever.kind, "| model:", agent.model)

# COMMAND ----------

# MAGIC %md ## 1 · Try it (open the MLflow trace below the cell to see every tool call)

# COMMAND ----------

result = agent.run("Which items are at HIGH stockout risk and what should we do about the worst one?")
print(result.tools_used)
displayHTML(f"<div style='font-family:sans-serif'>{result.answer.replace(chr(10), '<br>')}</div>")

# COMMAND ----------

# MAGIC %md ## 2 · Evaluate

# COMMAND ----------

from copilot.evaluation import load_cases, run_eval  # noqa: E402

username = spark.sql("SELECT current_user()").collect()[0][0]
mlflow.set_experiment(f"/Users/{username}/supply-chain-copilot-experiment")
with mlflow.start_run(run_name=f"eval-{cfg['llm_endpoint']}"):
    summary = run_eval(agent, load_cases("../../evals/eval_set.jsonl"))
    mlflow.log_params({"llm_endpoint": cfg["llm_endpoint"], "retriever": agent.ctx.retriever.kind})
    mlflow.log_metrics({"pass_rate": summary["pass_rate"], "check_pass_rate": summary["check_pass_rate"],
                        "avg_seconds": summary["avg_seconds"]})
    mlflow.log_dict(summary, "eval_results.json")
print(f"pass rate {summary['pass_rate']:.0%}")

# COMMAND ----------

# MAGIC %md ## 3 · Log, register and deploy
# MAGIC Serving has no Spark session, so the served agent reads Delta tables through a **SQL warehouse**
# MAGIC (`databricks_sql` backend). The `resources` list gives the endpoint automatic credentials for them.

# COMMAND ----------

import json  # noqa: E402

eval_digest = json.dumps({k: summary[k] for k in ["cases", "passed", "pass_rate", "avg_seconds", "model"]}
                         | {"failed": [r["id"] for r in summary["results"] if not r["passed"]]})
if not cfg["warehouse_id"]:
    # No SQL warehouse given: stop after evaluation (set the warehouse_id widget to deploy).
    dbutils.notebook.exit(eval_digest)

from mlflow.models.resources import (  # noqa: E402
    DatabricksServingEndpoint, DatabricksSQLWarehouse, DatabricksTable, DatabricksVectorSearchIndex)

fq = lambda t: f"{cfg['catalog']}.{cfg['schema']}.{t}"  # noqa: E731
tables = ["gold_inventory_health", "gold_sales_daily", "gold_supplier_scorecard", "silver_sales",
          "silver_inventory", "silver_purchase_orders", "silver_products", "silver_stores", "silver_suppliers",
          "proposed_purchase_orders"]
resources = [DatabricksServingEndpoint(endpoint_name=cfg["llm_endpoint"]),
             DatabricksSQLWarehouse(warehouse_id=cfg["warehouse_id"])]
resources += [DatabricksTable(table_name=fq(t)) for t in tables]
if cfg["vector_search_index"]:
    resources.append(DatabricksVectorSearchIndex(index_name=cfg["vector_search_index"]))

model_config = {"backend": "databricks_sql", "llm_provider": "databricks", "llm_model": cfg["llm_endpoint"],
                "catalog": cfg["catalog"], "schema": cfg["schema"], "warehouse_id": cfg["warehouse_id"],
                "vector_search_index": cfg["vector_search_index"]}

with mlflow.start_run(run_name="log-agent"):
    info = mlflow.pyfunc.log_model(
        name="agent",
        python_model="../agent_model.py",
        code_paths=["../../src/copilot"],
        model_config=model_config,
        resources=resources,
        input_example={"input": [{"role": "user", "content": "Which supplier is least reliable?"}]},
        pip_requirements=["mlflow>=3.1", "openai>=1.50", "httpx>=0.27","pandas>=2.2", "numpy>=1.26", "duckdb>=1.1",
                          "databricks-sdk>=0.40", "databricks-vectorsearch>=0.40"],
    )

# Smoke-test the logged model before registering it
loaded = mlflow.pyfunc.load_model(info.model_uri)
print(loaded.predict({"input": [{"role": "user", "content": "Which supplier has the worst on-time rate?"}]}))

# COMMAND ----------

mlflow.set_registry_uri("databricks-uc")
uc_model = fq("supply_chain_copilot")
registered = mlflow.register_model(info.model_uri, uc_model)

from databricks import agents  # noqa: E402

deployment = agents.deploy(uc_model, registered.version, tags={"project": "supply-chain-copilot"})
print("Endpoint:", deployment.endpoint_name)
print("Review app:", deployment.review_app_url)
dbutils.notebook.exit(json.dumps(json.loads(eval_digest) | {"endpoint": deployment.endpoint_name,
                                                            "review_app": deployment.review_app_url}))
