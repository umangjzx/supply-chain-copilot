# 📦 Supply Chain Copilot: an agentic AI planner on a Databricks lakehouse

Retail chains lose sales to empty shelves and tie up cash in stock that does not move. Planners spend
hours joining sales, inventory, supplier performance and contract terms just to decide *what to order,
where and how much*.

**Supply Chain Copilot** is an LLM agent that does that work end to end. Ask it in plain English and it
plans, calls tools, checks its own results and answers with numbers it actually computed:

> **"Replenish Coconut Water at Delhi Central following our policy."**
> → queries the gold inventory table → forecasts demand for the next 60 days → finds the supplier's MOQ and
> lead time in the contract → applies the safety-stock policy → drafts a purchase order of the right size
> with status **PENDING_APPROVAL** and tells you which manager must approve it.

Nothing reaches a supplier until a human clicks **Approve**.

## What makes it agentic

| Capability | How |
|---|---|
| **Plans and uses tools** | Tool-calling loop over 6 tools: `list_tables`, `describe_table`, `run_sql`, `forecast_demand`, `search_documents`, `draft_purchase_order` |
| **Grounded in data** | Text-to-SQL on bronze/silver/gold Delta tables (DuckDB locally, Spark / Databricks SQL in the cloud) |
| **Reasons over documents** | RAG over supplier contracts and the internal replenishment SOP (Mosaic AI Vector Search, embeddings or BM25) |
| **Does real maths** | Damped-trend exponential smoothing with weekly seasonality, safety stock, order-up-to policy, MOQ, shelf-life caps, unreliable-supplier buffers |
| **Takes action safely** | Can only *propose* POs; approval matrix by value; human-in-the-loop approvals UI; one write per turn |
| **Guardrails** | SQL firewall (single read-only statement, no file/URL functions, forced row limit); refuses destructive requests |
| **Self-corrects** | Tool errors go back to the model, which fixes its query and retries |
| **Evaluated** | 10-case eval set (accuracy, tool use, safety, prompt injection) + 27 unit tests; MLflow tracing and eval on Databricks |

## Architecture

```mermaid
flowchart LR
  subgraph Sources
    POS[POS sales] --> L
    WMS[Inventory] --> L
    PROC[Purchase orders] --> L
    DOCS[Contracts + SOP] --> L
  end
  L[(Landing<br/>UC Volume)] --> B[Bronze<br/>raw Delta]
  B --> S[Silver<br/>clean, typed, deduped]
  S --> G[Gold<br/>inventory health · sales · supplier scorecard]
  DOCS --> VS[(Vector Search<br/>index)]

  U[Planner] -->|question| UI[Streamlit chat /<br/>Model Serving endpoint]
  UI --> A{{LLM agent<br/>tool-calling loop}}
  A -->|run_sql| G
  A -->|forecast_demand| F[Forecast +<br/>replenishment maths]
  F --> S
  A -->|search_documents| VS
  A -->|draft_purchase_order| P[(proposed_purchase_orders<br/>PENDING_APPROVAL)]
  P --> H[Human approval<br/>Approvals tab]
  A -.traces.-> M[MLflow tracing<br/>+ evaluation]
```

The **same SQL** (`src/copilot/pipeline.py`) builds the medallion tables in DuckDB on your laptop and in
Delta/Unity Catalog on Databricks, so local tests prove the cloud pipeline.

## Quickstart (local, about 2 minutes)

```powershell
python -m venv .venv
```
```powershell
.venv\Scripts\python -m pip install -e ".[ui,dev]"
```
```powershell
Copy-Item .env.example .env
```
Edit `.env` and set your LLM key (see below). Then build the lakehouse:
```powershell
.venv\Scripts\copilot setup
```
```powershell
.venv\Scripts\copilot ask "Which items are at HIGH stockout risk and why?"
```
```powershell
.venv\Scripts\python -m streamlit run app/streamlit_app.py
```
Other commands: `copilot chat` (multi-turn), `copilot eval` (run the eval set), `copilot status`,
`python -m pytest` (tests, no API key needed).

> DuckDB allows one process at a time, so close the Streamlit app before running `copilot` commands.

## Choose your LLM

Any model with OpenAI-style function calling works. Set these in `.env`:

| Provider | Settings |
|---|---|
| **OpenAI** | `LLM_PROVIDER=openai`, `LLM_API_KEY=sk-...`, `LLM_MODEL=gpt-4.1-mini` |
| **Azure OpenAI** (Azure for Students credits) | `LLM_PROVIDER=azure`, `LLM_BASE_URL=https://<resource>.openai.azure.com`, `LLM_API_KEY=<key>`, `LLM_MODEL=<deployment name>` |
| **Databricks Foundation Models** | `LLM_PROVIDER=databricks`, `LLM_MODEL=databricks-meta-llama-3-3-70b-instruct`, plus `DATABRICKS_HOST` / `DATABRICKS_TOKEN` |
| Groq, Together, Ollama, ... | `LLM_PROVIDER=openai`, `LLM_BASE_URL=<their OpenAI-compatible URL>` |

`EMBEDDING_MODEL` turns on dense retrieval; leave it empty to use the free, offline BM25 search.

**Azure OpenAI with student credits:** in the Azure portal create an *Azure OpenAI* resource (or an Azure AI
Foundry project), deploy `gpt-4.1-mini` (and optionally `text-embedding-3-small`), then copy the endpoint and
key from *Keys and Endpoint*. A full eval run costs well under $0.05.

## Run it on Databricks

**Recommended: Databricks Free Edition** (free, serverless, includes Unity Catalog and Foundation Model APIs).

1. Sign up for Databricks Free Edition and push this repo to GitHub.
2. In the workspace: *Workspace → Create → Git folder* and paste your repo URL.
3. Run the notebooks in `databricks/notebooks/` in order:
   - `01_bronze_ingest`: landing files in a UC Volume → `bronze_*` Delta tables
   - `02_silver_gold`: shared SQL → silver/gold, data-quality checks, UC table comments
   - `03_vector_search`: chunk docs → Delta → Vector Search index with managed embeddings
   - `04_agent_eval_deploy`: run the agent with MLflow tracing, evaluate, log as an MLflow `ResponsesAgent`, register in UC and deploy with the Agent Framework (review app included)
4. Optional: deploy the pipeline as a scheduled job with Asset Bundles: `databricks bundle deploy -t dev`.

**Azure Databricks** works the same way (set the catalog to yours). With a $100 student credit, use the
14-day Premium trial or the smallest single-node cluster with auto-termination at 10-15 minutes, and delete
the workspace when you finish: clusters bill both DBUs and the VM. Student subscriptions also have low vCPU quotas.

## Evaluation

`copilot eval` runs `evals/eval_set.jsonl`: data questions, contract questions, forecasting, a full
replenishment flow, a destructive request and a SQL-injection attempt. It checks tool use, answer content
and that the data is unchanged.

| Model | Pass rate | Avg latency |
|---|---|---|
| gpt-4.1-mini (OpenAI) | **10 / 10** | 3.6 s |

## Project structure

```
src/copilot/
  agent.py            tool-calling loop, system prompt, step tracing
  tools.py            6 tools + JSON schemas + human approval function
  guardrails.py       SQL firewall
  forecasting.py      demand forecast + replenishment policy maths
  rag.py              doc chunking; BM25 / embeddings / Vector Search retrievers
  warehouse.py        DuckDB | Spark | Databricks SQL behind one interface
  pipeline.py         bronze → silver → gold SQL (shared by DuckDB and Spark)
  data_generator.py   realistic synthetic data with demand surges, delays, dirty rows
  llm.py              OpenAI / Azure OpenAI / Databricks client factory
  evaluation.py       eval runner and scoring
  cli.py              `copilot` command
app/streamlit_app.py  chat + tool-call viewer, risk dashboard, approvals
databricks/           notebooks 01-04 and the MLflow agent entry point
evals/                eval cases
tests/                27 unit tests (guardrails, forecasting, tools, agent loop with a fake LLM)
data/docs/            internal replenishment policy (contracts are generated by `copilot setup`)
```

## The data

182 days × 8 stores × 40 SKUs (58k sales rows) from 5 suppliers, with weekly seasonality, promotions,
trends, and some deliberate stories for the agent to find: a viral surge in Chocolate Bar demand in Mumbai
and Bengaluru, an unreliable snack supplier (≈66% on-time), overstocked slow movers, and dirty bronze rows
(duplicates, negative quantities, messy IDs) that the silver layer cleans. All companies are fictional.

## Resume bullets

- Built an **agentic AI supply-chain copilot** (LLM tool calling, text-to-SQL, RAG, forecasting) on a **Databricks lakehouse** (Delta, Unity Catalog, Vector Search, MLflow, Model Serving) that turns plain-English questions into stock-out risk analysis and policy-compliant purchase orders.
- Designed a **medallion pipeline** (bronze/silver/gold) whose SQL runs unchanged on DuckDB and Spark, with data-quality checks and scheduled Asset Bundle jobs.
- Added **guardrails and human-in-the-loop approval** (read-only SQL firewall, approval matrix, injection tests) and an **evaluation harness** (10/10 pass on gpt-4.1-mini, 27 unit tests).

## Ideas to extend

- Genie space on the gold tables for business users; AI/BI dashboard
- Train per-SKU forecasts with MLflow and serve them as a tool
- Inter-store transfer tool for overstock items
- Email or Slack notification when a proposal is approved
- On-behalf-of-user auth on the serving endpoint so writes are attributed to the planner
