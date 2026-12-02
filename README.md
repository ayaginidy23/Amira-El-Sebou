# Project 4: AI-Powered Data Platform, BI & Multi-Agent Assistant

An end-to-end analytics platform built on a company's PostgreSQL database dump:
**AI-automated data cleaning with a local LLM**, a **medallion data warehouse (dbt)**,
a **governed semantic layer**, **five BI apps**, **forecasting with anomaly detection**,
and a **multi-agent AI assistant** exposed through an **MCP server**, with login and roles.

> **Privacy by design.** Every AI step runs on a **local model (Ollama)**. No data, column
> or value is ever sent to an online AI service. Profiling looks at value *shapes*
> (e.g. `9{11}` = eleven digits), never at the values themselves.

---

## Contents
1. [Architecture](#1-architecture)
2. [AI-automated preprocessing](#2-ai-automated-preprocessing)
3. [Data warehouse, quality and the semantic layer](#3-data-warehouse-quality-and-the-semantic-layer)
4. [The five BI apps](#4-the-five-bi-apps)
5. [Forecasting & anomaly detection](#5-forecasting--anomaly-detection)
6. [The AI assistant: multi-agent + MCP](#6-the-ai-assistant-multi-agent--mcp)
7. [Security](#7-security)
8. [Project structure](#8-project-structure)
9. [How to run](#9-how-to-run)
10. [Evaluation & documentation](#10-evaluation--documentation)

---

## 1. Architecture

<p align="center"><img src="docs/diagrams/architecture.png" alt="Architecture: SQL dump → Bronze → Silver (local AI) → Gold (dbt) → semantic layer, API, MCP, agents → React apps" width="720"></p>

**Medallion layers**

| Layer | Schema | Built by | Holds |
|---|---|---|---|
| Bronze | `public` | the SQL dump, loaded as is | raw tables, never modified |
| Silver | `silver` | Python + local AI | cleaned tables, `dq_flags`, AI mappings and labels, data-quality results |
| Staging | `staging` | dbt (views) | typed, renamed, joined to the AI results, Cairo time zone |
| Gold | `gold` | dbt (tables) + engines | facts, dimensions, daily marts, the outputs of each app, alerts |
| App | `app` | FastAPI | users (hashed passwords) and the assistant's chat log |

The whole ETL runs with one command: `python run_all.py` (see [How to run](#9-how-to-run)).

---

## 2. AI-automated preprocessing

The rule set by the brief: **no manual preprocessing** and **no uploading data to online AI**.
Every cleaning decision is made by code, rules first (cheap, explainable), the local LLM only
where rules cannot decide.

<p align="center"><img src="docs/diagrams/ai_preprocessing.png" alt="AI preprocessing: rules first, then embeddings, then a local LLM judge; unsure cases go to human review" width="560"></p>

| Step | Script | What the AI does |
|---|---|---|
| Profiling | `pipeline/profiling.py` | none: value shapes and JSON structure, written to `docs/profile_report.txt` |
| Rule cleaning | `pipeline/rule_cleaning.py` | none: Arabic/Persian digits, null tokens, phone/email validation, sentinel prices, empty columns dropped; every flagged value kept in `dq_flags` |
| Product matching | `pipeline/product_matching.py`, `product_matching_batch.py` | free-text invoice product names → catalog: exact key → embeddings (bge-m3, pgvector HNSW) → word-subset rule → **LLM judge** with structured output; resumable, batched |
| Text classification | `pipeline/text_classification.py` | the LLM **discovers a taxonomy**, then labels 8 free-text fields in batches (categories, expense / treasury / discount / cancel reasons, ...) |
| Customer enrichment | `pipeline/customer_enrichment.py` | the LLM classifies names (person / business / placeholder) and parses addresses; duplicates merged **only** when the name AND a specific address match |
| Quality checks | `pipeline/data_quality_checks.py` | none: financial consistency (totals, balances, payments, statuses, orphans) and business-rule compliance from the company's own `business_rules` table |

---

## 3. Data warehouse, quality and the semantic layer

- **dbt** (`dbt_project/`): staging views over silver, gold marts (`fct_sales`, `fct_invoice_items`,
  `fct_payments`, `fct_cash_movements`, `dim_customers`, `dim_customers_masked`, `dim_products`,
  `dim_sales_people`, `dim_date`, `agg_daily_sales`), **45 tests**, indexes and grants in config.
- **Data quality report**: `docs/data_quality_report.html`, generated from the pipeline tables
  by `analytics/dq_report.py` (inventory, profiling, cleaning, consistency checks, AI matching
  and classification, customer enrichment, final score).
- **Semantic layer** (`semantic/`): every metric (revenue, orders, collection rate, gross margin,
  cash flow, ...) is defined **once** in `metrics.yaml`. `query_metric()` turns a whitelisted
  request into **parameterized SQL**. Dashboards, the API and the assistant all use it, so a
  number is the same everywhere, and SQL injection is impossible by construction.

---

## 4. The five BI apps

| App | Page | Answers |
|---|---|---|
| 1. Executive Command Center | Overview | How are we doing, and what should we do? AI brief, 6 KPIs for any period vs the previous one, daily revenue, **root-cause** of the revenue change, alerts, data-quality score |
| 2. Pricing & Profitability | Pricing | Where do we earn and lose money? One category filter drives all KPIs and charts, top products, below-cost sales, suspicious catalog prices, **market-basket** pairs, names the AI could not match |
| 3. Customer 360 & Retention | Customers + Customer profile | Who are our customers, who comes back, who are we losing? Adapted **RFM**, 8 rule-based segments grouped into 4 actionable groups, **AI personas**, a full profile per customer |
| 4. Treasury Reconciliation | Treasury | Where is our cash and who owes us? Cash in / out and running balance by payment method, receivables aging, reconciliation status, top debtors, rule compliance |
| 5. Forecasting & Anomaly | Forecasting | What comes next and what is unusual? Model tournament, forecast with an 80% interval, unusual days / invoices / expenses explained |

All pages: English / Arabic (full right-to-left), light / dark, tables of 5 rows with arrows,
role-based access, and an error boundary so one failing page never blanks the app.

---

## 5. Forecasting & anomaly detection

- **Model tournament** (numpy only): naive, seasonal naive, 7-day moving average, weekday mean,
  day-of-week regression, Holt-Winters.
- **Rolling-origin backtesting** (8 origins × 14-day horizon), scored by **WAPE**; the winner
  makes the forecast, and its improvement over the naive baseline is reported.
- **Conformal 80% prediction interval** from the backtest errors.
- **Anomalies**: robust z-scores (median / MAD) on daily revenue, invoices and expenses.
  The local LLM explains each unusual day **from the computed facts only**.

---

## 6. The AI assistant: multi-agent + MCP

<p align="center"><img src="docs/diagrams/multi_agent.png" alt="Multi-agent assistant: memory, planner, data agent with 12 read-only tools, analyst, critic, reporter, chat log" width="560"></p>

- **Facts in, words out**: the model never sees raw tables, only small tool results; the
  **Critic is deterministic**, so it cannot hallucinate while checking.
- **Speed on a laptop**: a rule router handles common questions without an LLM planning call;
  verified answers are reused from memory; the model is warmed up when the API starts.
- **Guarded Text-to-SQL**: `sqlglot` accepts only ONE `SELECT` on `gold.*` tables, blocks
  dangerous functions, adds a row limit and a 5-second timeout, and runs as a read-only role.
- **MCP server** (`ai/mcp_server.py`, FastMCP, stdio): the same 12 tools for any MCP client
  (Claude Desktop, VS Code, MCP Inspector). `ai/mcp_client_test.py` checks it end to end,
  including that writes and access to `silver` are rejected.
- **Memory** (`app.chat_log`): every question and answer, tools, agent steps, timing, user;
  thumbs up / down; a user's saved questions can be reopened without asking the model again.

---

## 7. Security

<p align="center"><img src="docs/diagrams/security.png" alt="Security: login and roles, and one least-privilege database role per job" width="720"></p>

| Layer | Control |
|---|---|
| Users | passwords hashed with PBKDF2-HMAC-SHA256 (200,000 iterations, random salt); signed tokens; 5 wrong passwords → 60-second lock |
| Roles | **viewer**: Overview, Pricing, Treasury, Forecasting · **manager**: + Customers and the assistant · **admin**: + assistant log. Enforced by the API, not only hidden in the UI |
| Database | one role per job: `app_reader`, `app_auth`, `chatbot_reader`, `chatbot_writer`; none can write business data |
| Privacy | customers shown by ID, `dim_customers_masked` view, employee names replaced by IDs in AI texts (`analytics/anonymize_texts.py`), all AI local |
| Secrets | `backend/.app_secret`, `.env`, the SQL dump and data files are git-ignored |

---

## 8. Project structure

```
project4/
├── run_all.py                 one command for the whole ETL
├── db/                        security.sql (roles), app_schema.sql (users, chat log)
├── pipeline/                  Bronze → Silver: profiling, rules, AI matching / classification / enrichment, DQ
├── dbt_project/               Silver → Gold: staging views, marts, 45 tests
├── semantic/                  metrics.yaml + semantic_layer.py (+ tests)
├── analytics/                 engines: pricing, customers, treasury, forecasting, executive,
│                              English texts, anonymization, data quality report
├── backend/                   FastAPI: one endpoint per page, login, roles, chat
├── ai/                        tools, MCP server, multi-agent graph, memory, evaluation
├── frontend/                  React + Vite: 5 apps, assistant, admin, login (EN/AR, light/dark)
└── docs/                      diagrams/ (+ generated locally: data_quality_report.html, profile_report.txt, run_log.txt)
```

---

## 9. How to run

**Requirements**: Windows / macOS / Linux, Python 3.11+, Node 20+, Docker, [Ollama](https://ollama.com).

```powershell
# 1. Database (PostgreSQL + pgvector in Docker, port 4357), then load the dump
docker compose up -d
#    (the dump goes into the public schema; create the vector extension)

# 2. Python environment
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt

# 3. Local models
ollama pull bge-m3
ollama pull qwen3.5:4b            # the local chat model (OLLAMA_CHAT_MODEL overrides it)

# 4. Roles, users and the whole ETL
psql ... -f db/security.sql       # read-only roles
python run_all.py                 # first time: everything (the AI steps take a while)
python run_all.py --skip-ai       # later runs: reuse the saved AI results
python backend/setup_app.py       # app schema + demo users (passwords are typed, never stored)

# 5. Start
cd backend;  uvicorn main:app --port 8000        # API docs: http://localhost:8000/docs
cd frontend; npm install; npm run dev             # app: http://localhost:5173
```

Useful checks:

```powershell
python run_all.py --list                 # the 18 ETL steps
python ai/mcp_client_test.py             # MCP server: tools listed, reads OK, writes rejected
python ai/eval_chatbot.py                # assistant accuracy, verification, safety, latency
cd dbt_project; dbt build --profiles-dir .
```

---

## 10. Evaluation & documentation

| What | Where |
|---|---|
| Data quality report | `docs/data_quality_report.html` |
| AI product matching accuracy | `silver.match_eval_summary`, `match_eval_by_method` (section 5 of the report) |
| Forecast accuracy | backtest leaderboard on the Forecasting page (WAPE per model) |
| Assistant evaluation | `ai/eval_chatbot.py` → accuracy vs semantic-layer truth, critic verification rate, safety, latency, rule-routing rate |
| dbt tests | `dbt build` (45 tests) |
| ETL run log | `docs/run_log.txt` |

