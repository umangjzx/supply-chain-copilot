# 📦 Supply Chain Copilot: an agentic AI planner on a Databricks lakehouse

[![CI](https://github.com/umangjzx/supply-chain-copilot/actions/workflows/ci.yml/badge.svg)](https://github.com/umangjzx/supply-chain-copilot/actions/workflows/ci.yml)

**Live demo:** https://supply-chain-copilot.thankfulhill-66967e69.eastasia.azurecontainerapps.io (public, rate-limited; synthetic data; Llama 3.3 70B on Databricks; the first visit after a quiet spell takes a few seconds while the app scales up)

Retail chains lose sales to empty shelves and tie up cash in stock that does not move. Planners spend
hours joining sales, inventory, supplier performance and contract terms just to decide *what to order,
where and how much*.

**Supply Chain Copilot** is an LLM agent that does that work end to end. Ask it in plain English and it
plans, calls tools, checks its own results and answers with numbers it actually computed:

> **"Replenish Coconut Water at Delhi Central following our policy."**
> → queries the gold inventory table → forecasts demand for the next 60 days → finds the supplier's MOQ and
> lead time in the contract → applies the safety-stock policy → drafts a purchase order of the right size
> with status **PENDING_APPROVAL** and tells you which manager must approve it.

Nothing reaches a supplier until a human clicks **Approve** in the dashboard.

## What makes it agentic

| Capability | How |
|---|---|
| **Plans and uses tools** | Tool-calling loop over 6 tools: `list_tables`, `describe_table`, `run_sql`, `forecast_demand`, `search_documents`, `draft_purchase_order` |
| **Grounded in data** | Text-to-SQL on bronze/silver/gold Delta tables (DuckDB locally, Spark / Databricks SQL in the cloud) |
| **Reasons over documents** | RAG over supplier contracts and the internal replenishment SOP (Mosaic AI Vector Search, embeddings or BM25) |
| **Does real maths** | Exponential smoothing fitted per series, with weekly seasonality and a damped trend when it is significant; backtested against baselines; safety stock, order-up-to policy, MOQ, shelf-life caps, unreliable-supplier buffers |
| **Takes action safely** | Can only *propose* POs; approval matrix by value; human-in-the-loop approvals; one write per turn |
| **Guardrails** | SQL firewall (single read-only statement, no file/URL functions, forced row limit); refuses destructive requests |
| **Self-corrects** | Tool errors go back to the model, which fixes its query and retries |
| **Shows its work** | The dashboard streams every tool call (SQL, forecast, document search) live as the agent runs |
| **Evaluated** | 10-case eval set (accuracy, tool use, safety, prompt injection): 10/10 on GPT-4.1-mini and on Llama 3.3 70B; forecast backtest; 39 tests in CI; MLflow tracing on Databricks |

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

  U[Planner] --> UI[Next.js dashboard]
  UI <-->|REST + SSE| API[FastAPI]
  API --> A{{LLM agent<br/>tool-calling loop}}
  MS[Model Serving<br/>endpoint] --> A
  A -->|run_sql| G
  A -->|forecast_demand| F[Forecast +<br/>replenishment maths]
  F --> S
  A -->|search_documents| VS
  A -->|draft_purchase_order| P[(proposed_purchase_orders<br/>PENDING_APPROVAL)]
  P --> H[Human approval<br/>in the dashboard]
  A -.traces.-> M[MLflow tracing<br/>+ evaluation]
```

The **same SQL** (`src/copilot/pipeline.py`) builds the medallion tables in DuckDB on your laptop and in
Delta/Unity Catalog on Databricks. Both produce identical results (verified: same row counts, same 11
high-risk items, same supplier scores).

## The dashboard (Next.js + FastAPI)

| Page | What it shows |
|---|---|
| **Overview** | KPIs (risk counts, inventory value, 30-day revenue vs prior period, pending approvals), revenue by category, risk by store, a sortable *needs attention* list with one-click "Ask the copilot", and a supplier scorecard |
| **Copilot** | Multi-turn chat. Each tool call streams in as it happens (with the generated SQL), answers render as markdown tables, and drafted orders link straight to approvals |
| **Approvals** | Pending purchase-order proposals with the agent's reasoning, cost and required approver; approve or reject with a note; full decision history |

Stack: Next.js 16 (App Router, React 19, TypeScript, Tailwind CSS 4), Recharts, react-markdown; FastAPI with
Server-Sent Events for streaming.

## Quickstart (local)

Backend:
```powershell
python -m venv .venv
```
```powershell
.venv\Scripts\python -m pip install -e ".[api,dev]"
```
```powershell
Copy-Item .env.example .env
```
Edit `.env` and set your LLM key (see below). Then build the lakehouse and start the API:
```powershell
.venv\Scripts\copilot setup
```
```powershell
.venv\Scripts\copilot serve
```
Frontend (second terminal):
```powershell
cd web; npm install; npm run dev
```
Open http://localhost:3000. API docs are at http://localhost:8000/docs.

Other commands: `copilot ask "..."`, `copilot chat`, `copilot eval`, `copilot backtest`, `copilot status`, `python -m pytest`.

> DuckDB allows one process at a time: stop `copilot serve` before running other `copilot` commands.

## Public demo (Azure Container Apps)

The demo runs as **one Docker container** (`Dockerfile`): the Next.js dashboard is exported as static files
and served by FastAPI, next to the API, on one URL. The lakehouse is the synthetic DuckDB one built into the
image, and the agent uses **Llama 3.3 70B on Databricks Foundation Model APIs**. Because the URL is public:

- questions are limited per visitor (10 per hour) and in total (150 per day), and inputs to 600 characters
  (`DEMO_MODE=1`, tunable with `DEMO_QUESTIONS_PER_HOUR` / `DEMO_QUESTIONS_PER_DAY`);
- the Databricks token is stored only as a Container Apps secret, never in the image or the repo;
- visitors' approvals change only the running container's copy of the data, which resets on restart;
- it runs in East Asia (one of the regions Azure for Students allows) on one 0.5 vCPU / 1 GiB replica and
  scales to zero when idle, so it costs nothing between visits (the first request after a quiet
  spell takes a few seconds longer).

Delivery is continuous: CI builds and smoke-tests the image on every push. After CI passes on `main`,
`.github/workflows/deploy.yml` publishes the image to `ghcr.io/umangjzx/supply-chain-copilot`, rolls it out
to the Container App and waits until `/api/status` on the live site reports the new commit. GitHub signs in
to Azure with OpenID Connect: the deploy identity has no password or key, trusts only this repo's `main`
branch, and has Contributor rights on the demo app alone.

Run the same container locally:
```powershell
docker run -p 7860:7860 -e DATABRICKS_HOST=https://<workspace>.cloud.databricks.com -e DATABRICKS_TOKEN=<token> ghcr.io/umangjzx/supply-chain-copilot
```

## Choose your LLM

Any model with OpenAI-style function calling works. Set these in `.env`:

| Provider | Settings |
|---|---|
| **OpenAI** | `LLM_PROVIDER=openai`, `LLM_API_KEY=sk-...`, `LLM_MODEL=gpt-4.1-mini` |
| **Azure OpenAI** (Azure for Students credits) | `LLM_PROVIDER=azure`, `LLM_BASE_URL=https://<resource>.openai.azure.com`, `LLM_API_KEY=<key>`, `LLM_MODEL=<deployment name>` |
| **Databricks Foundation Models** (free on Free Edition) | `LLM_PROVIDER=databricks`, `LLM_MODEL=databricks-meta-llama-3-3-70b-instruct`, plus `DATABRICKS_HOST` |
| Groq, Together, Ollama, ... | `LLM_PROVIDER=openai`, `LLM_BASE_URL=<their OpenAI-compatible URL>` |

`EMBEDDING_MODEL` turns on dense retrieval; leave it empty to use the free, offline BM25 search.
`VECTOR_SEARCH_INDEX` uses the Databricks index instead (see below).

## Run it on Databricks Free Edition

Free Edition is free and serverless, and includes Unity Catalog, Vector Search, MLflow and Foundation Model APIs.

1. **Sign up** at databricks.com/learn/free-edition.
2. **Connect your laptop.** In `.env` set `DATABRICKS_HOST=https://<your-workspace>.cloud.databricks.com` and
   `DATABRICKS_AUTH_TYPE=external-browser`. The first Databricks call opens a browser to sign in (OAuth, no tokens
   to copy), and the login is cached afterwards.
3. **Add the repo** in the workspace: *Workspace → Create → Git folder*, paste your GitHub URL.
4. **Run the notebooks**, in the workspace or from your laptop:
   ```powershell
   .venv\Scripts\python databricks\run_notebook.py 01_bronze_ingest --pull
   ```
   | Notebook | What it does | Time on Free Edition |
   |---|---|---|
   | `01_bronze_ingest` | landing files in a UC Volume → `bronze_*` Delta tables | ~1 min |
   | `02_silver_gold` | shared SQL → silver/gold, data-quality checks, UC table comments | ~1 min |
   | `03_vector_search` | chunk docs → Delta → Vector Search index with managed `databricks-gte-large-en` embeddings | ~20 min (first run creates the endpoint) |
   | `04_agent_eval_deploy` | run the agent with MLflow tracing, run the eval set, log scores to an MLflow experiment; with a `warehouse_id` it also logs a `ResponsesAgent`, registers it in UC and deploys it | ~2.5 min |
   
   Pass widget values with `--param`, for example `--param vector_search_index=workspace.supply_chain.doc_chunks_index`.
5. **Point the app at Databricks** (optional): in `.env` set `COPILOT_BACKEND=databricks_sql`,
   `DATABRICKS_WAREHOUSE_ID=<Serverless Starter Warehouse id>` and `VECTOR_SEARCH_INDEX=workspace.supply_chain.doc_chunks_index`.
   With `LLM_PROVIDER=databricks` the whole app then runs on your workspace at no cost.
6. **Schedule the pipeline** with Asset Bundles (optional): `databricks bundle deploy -t dev`.

**Azure Databricks** works the same way (set the catalog to yours). With a $100 student credit, use the
14-day Premium trial or the smallest single-node cluster with auto-termination at 10-15 minutes, and delete
the workspace when you finish: clusters bill both DBUs and the VM. Student subscriptions also have low vCPU quotas.

## Evaluation

`copilot eval` (and notebook 04 on Databricks) runs `evals/eval_set.jsonl`: data questions, contract
questions, forecasting, a full replenishment flow, a destructive request and a SQL-injection attempt. It
checks tool use, answer content and that the data is unchanged.

| Model | Where | Pass rate | Avg latency |
|---|---|---|---|
| gpt-4.1-mini | OpenAI API, local DuckDB | **10 / 10** | 3.6 s |
| Llama 3.3 70B Instruct | Databricks Foundation Model API, Delta tables, Vector Search | **10 / 10** | 5.1 s |

### Forecast accuracy (backtest)

An agent is only as good as the numbers its tools return, so the forecast is tested on past data with
`copilot backtest` (it also runs in CI on every push). For four cut-off dates, everything after the cut-off
is hidden, every store × SKU is forecast 14 days ahead and compared with what actually sold: 320 series,
17,920 daily forecasts. A separate **shift scenario** cuts one week before the end and scores only the
series whose demand just moved by more than 30% (20 series, including all four planted surges), 7 days ahead.

Error is WAPE (total absolute error ÷ total units sold; lower is better). *14-day WAPE* compares the total
over the period, which is what sets the order quantity.

| Method | Daily WAPE | 14-day WAPE | Bias | Shift scenario |
|---|---|---|---|---|
| **Copilot forecast** (alpha fitted per series, trend only when significant) | **21.9%** | 7.3% | −0.5% | **21.1%** |
| Copilot v1 (fixed alpha 0.35, always-on trend) | 24.2% | 13.0% | −0.6% | 26.5% |
| 28-day average | 23.3% | **7.1%** | −0.6% | 36.6% |
| 7-day average | 24.3% | 10.1% | −0.6% | 31.0% |
| Seasonal naive (same weekday last week) | 28.6% | 10.1% | −0.6% | 31.0% |

What this shows:
- **The backtest caught a bad first model.** v1 reacted to the last few days and extrapolated noise, so it
  was nearly twice as wrong as a plain 28-day average over 14 days. Fitting the smoothing factor to each
  series' own history (and dropping trends that are not statistically clear) fixed it. Parameters are
  chosen from each series' history only, and the result holds on the first two cut-offs and the last two
  separately, so it is not tuned to one period.
- **On stable items it ties the best simple baseline** (7.3% vs 7.1%) and is the most accurate day by day,
  because it learns the weekday pattern; that matters for *when* an item stocks out.
- **When demand shifts, it is far better** (21% vs 31-37%). A 28-day average would under-forecast the
  Chocolate Bar surge at ST03 by about 40% (47/day vs about 80/day actual), which means an empty shelf.

## Project structure

```
src/copilot/
  agent.py            tool-calling loop (streaming generator), system prompt with live schema
  tools.py            6 tools + JSON schemas + human approval function
  guardrails.py       SQL firewall
  forecasting.py      demand forecast + replenishment policy maths
  backtest.py         rolling-origin forecast backtest vs baselines
  rag.py              doc chunking; BM25 / embeddings / Databricks Vector Search retrievers
  warehouse.py        DuckDB | Spark | Databricks SQL behind one interface
  pipeline.py         bronze → silver → gold SQL (shared by DuckDB and Spark)
  data_generator.py   realistic synthetic data with demand surges, delays, dirty rows
  llm.py              OpenAI / Azure OpenAI / Databricks client factory
  api.py              FastAPI: overview, SSE chat, proposals, approvals
  evaluation.py       eval runner and scoring
  cli.py              `copilot` command
web/                  Next.js dashboard (app/, components/, lib/api.ts)
databricks/           notebooks 01-04, MLflow agent entry point, run_notebook.py
Dockerfile            one-container public demo (static dashboard + API)
evals/                eval cases
tests/                39 tests (guardrails, forecasting, backtest, tools, agent loop and API with a fake LLM)
data/docs/            supplier contracts and the internal replenishment policy
```

## The data

182 days × 8 stores × 40 SKUs (58k sales rows) from 5 suppliers, with weekly seasonality, promotions,
trends, and some deliberate stories for the agent to find: a viral surge in Chocolate Bar demand in Mumbai
and Bengaluru, an unreliable snack supplier (≈66% on-time), overstocked slow movers, and dirty bronze rows
(duplicates, negative quantities, messy IDs) that the silver layer cleans. All companies are fictional.

## Troubleshooting

- **`CERTIFICATE_VERIFY_FAILED` / `self-signed certificate in certificate chain`**: antivirus HTTPS scanning
  (e.g. Kaspersky) or a corporate proxy. Python already trusts the Windows certificate store via `truststore`;
  for npm run `$env:NODE_OPTIONS="--use-system-ca"` before `npm install`. Certificate checks stay on.
- **"The local lakehouse is open in another program"**: DuckDB allows one process; stop `copilot serve` first.
- **Slow `npm run dev` inside OneDrive**: OneDrive keeps syncing the thousands of files in `node_modules`.
  Keep the project in a folder outside OneDrive (for example `C:\dev`).

## Resume bullets

- Built an **agentic AI supply-chain copilot** (LLM tool calling, text-to-SQL, RAG, forecasting) on a **Databricks lakehouse** (Delta, Unity Catalog, Vector Search, MLflow, Foundation Model APIs) that turns plain-English questions into stock-out risk analysis and policy-compliant purchase orders.
- Designed a **medallion pipeline** (bronze/silver/gold) whose SQL runs unchanged on DuckDB and Spark, with data-quality checks and Asset Bundle jobs; verified identical results on both engines.
- Shipped a **Next.js + FastAPI** dashboard that streams the agent's tool calls live and enforces **human-in-the-loop approval**, backed by guardrails (read-only SQL firewall, approval matrix, injection tests) and an **evaluation harness** (10/10 on GPT-4.1-mini and Llama 3.3 70B; 39 tests in GitHub Actions CI).
- **Backtested the demand forecast** on 17,920 forecasts against four baselines; found the first model was worse than a 28-day average, fixed it with per-series parameter fitting, and cut error on demand surges from 37% to 21%.

## Ideas to extend

- Genie space on the gold tables for business users; AI/BI dashboard
- Train a global ML forecast (e.g. LightGBM across all series) with MLflow and keep it only if it beats this backtest
- Run the backtest on a public dataset (M5 / Walmart) to test on real demand
- Inter-store transfer tool for overstock items
- On-behalf-of-user auth on the serving endpoint so writes are attributed to the planner
