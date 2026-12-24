# PLAN.md — Build Plan

How to use: put `CLAUDE.md` and `PLAN.md` in an empty repo. Open Claude Code, start each phase with "Execute Phase N of PLAN.md" (use plan mode for phases 2, 5, 6, 7). Review, commit, clear context, next phase.

---

## Key design decisions (locked)

| Decision | Choice | Why |
|---|---|---|
| Data source | Deterministic synthetic generator + real FX API (Frankfurter, ECB rates, no key) | Full control over realism, seasonality, and injected data-quality issues; API gives a genuine extract step |
| Time span | 2023-01-01 → 2026-08-31 | 3+ full years for YoY |
| Scale | ~8k customers, ~400 products, ~60k orders, ~180k order lines | Big enough to be credible, small enough for CI |
| `fact_sales` grain | One row per order line | Supports product, customer, and order-level KPIs |
| `fact_returns` grain | One row per returned order line | Links back to originating sale |
| `dim_customer` | SCD Type 2 via dbt snapshot | Customers change segment/region; history preserved |
| `dim_product` | SCD Type 2 via dbt snapshot | List price and cost change over time; margin must use cost at time of sale |
| Facts | Incremental models (merge on order line id) | Shows production pattern |
| BI | Power BI only (drop Tableau) | Depth over breadth |

---

## Phase 0 — Scaffold

**Prompt:** Scaffold the repo per CLAUDE.md layout. Set up `uv` with pyproject.toml (psycopg[binary], sqlalchemy, pandas, faker, numpy, httpx, typer, python-dotenv, pytest, ruff), pre-commit (ruff, sqlfluff, end-of-file, trailing-whitespace, detect-private-key), .gitignore, .env.example, Makefile stubs, and a README skeleton.

**Done when:** `uv sync` works, `pre-commit run --all-files` passes, first commit made.

---

## Phase 1 — Docker + Postgres

**Prompt:** Create docker-compose.yml with Postgres 16 (named volume, healthcheck, port from .env) and an init SQL script creating schemas `raw, staging, intermediate, marts, kpi, audit` plus a read-only `bi_reader` role for Power BI. Wire `make up/down/psql`.

**Done when:** `make up` starts a healthy container; schemas and role exist.

---

## Phase 2 — Synthetic data generator

**Prompt:** Build `ingestion/generate/` producing CSVs in `data/raw/`: customers, products, product_price_history, regions, orders, order_lines, returns. Requirements:
- Fixed random seed; configurable scale via CLI
- Regions: country → region → sales territory; US plus CA, UK, DE, MX with local currencies
- Products: categories/subcategories, brand, list price, unit cost; price/cost changes over time in price_history
- Customers: signup date, segment (Consumer/SMB/Enterprise), acquisition channel; ~5% change segment or region mid-period (with change timestamps)
- Orders: Q4 seasonal peak, ~12–18% YoY growth, cohort retention that decays realistically, discounts
- Returns: 6–12% rate varying by category, return date after order date, reason codes
- Inject documented dirty data (~1–2%): duplicate order lines, inconsistent casing/whitespace, null emails, negative quantities, orphan product ids, late-arriving orders. Write a `data_quality_injections.md` manifest listing exactly what was injected.

**Done when:** `make generate` produces all CSVs; pytest checks row counts, seed determinism, and that injected issues exist.

---

## Phase 3 — Ingestion

**Prompt:** Build `ingestion/extract/fx.py` (Frankfurter API daily rates for order-date range, retries, backoff) and `ingestion/load/` to load CSVs + FX into `raw` schema. Requirements:
- Raw tables are text-typed, as-is, plus `_loaded_at`, `_source_file`, `_batch_id`
- Idempotent: rerun replaces the batch, never duplicates
- `audit.load_log` table: batch id, table, row count, status, duration, error
- Typer CLI: `ingest all|csv|fx`
- Structured logging

**Done when:** `make ingest` loads everything; rerun leaves counts unchanged; pytest covers the loader (use a test Postgres or testcontainers) and mocks the API.

---

## Phase 4 — dbt staging

**Prompt:** Init dbt project in `warehouse/` (profiles via env vars). Install dbt_utils, dbt_expectations, dbt_date. Define sources with freshness checks on `_loaded_at`. Build `stg_` models (views) that cast types, trim/lowercase, dedupe, and rename. Rows failing hard rules (negative qty, orphan FKs) go to `stg_*_rejected` models rather than silently disappearing.

**Done when:** `dbt build --select staging` passes; rejected-row counts match the injection manifest.

---

## Phase 5 — Dimensions

**Prompt:** Build snapshots for customers and products (check strategy on changing columns). Build:
- `dim_customer` (SCD2: valid_from, valid_to, is_current; first_order_date, cohort_month)
- `dim_product` (SCD2 with list_price and unit_cost)
- `dim_region` (country → region → territory, currency)
- `dim_date` (dbt_date spine: fiscal + calendar attributes, is_weekend, holiday flag, same-day-last-year key)
Include unknown-member rows (key = -1) for late-arriving references.

**Done when:** All dims tested (PK unique/not_null, SCD2 no-overlap test on valid ranges, exactly one current row per natural key).

---

## Phase 6 — Facts

**Prompt:** Build incremental `fact_sales` (order line grain: date_key, customer_key, product_key, region_key as of order date; quantity, gross_amount, discount_amount, net_revenue_usd, cogs_usd, gross_margin_usd, local currency and fx_rate) and `fact_returns` (return line grain, linked to originating sale line; returned_qty, refund_usd, reason). SCD2 joins must pick the dim version valid at transaction time.

**Done when:** Singular tests pass: (1) sum of fact net revenue reconciles to cleaned staging within $0.01, (2) no returned qty exceeds sold qty per line, (3) every fact FK resolves, (4) incremental run after new late-arriving batch produces same totals as full refresh.

---

## Phase 7 — KPI layer

**Prompt:** Write `docs/kpi_definitions.md` first using the definitions below, then build `kpi_` models (monthly grain, sliceable by region/category/segment) and a `kpi_executive_summary` model.

| KPI | Definition |
|---|---|
| Revenue | Σ net_revenue_usd (after discounts, before returns); also Net Revenue after refunds |
| Gross margin % | (Revenue − COGS) / Revenue, COGS at cost valid on order date |
| Units sold | Σ quantity |
| Average order value | Revenue / count distinct orders |
| Customer acquisition | Customers whose first order falls in the period |
| Customer retention | Customers who ordered in both prior and current period / customers who ordered in prior period |
| Return rate | Returned units / units sold (by order-date cohort); also refund $ / revenue |
| YoY growth | (Current period − same period prior year) / same period prior year |

**Done when:** KPI models tested with dbt_expectations (ranges, not-null, row per month), plus 2–3 hand-calculated fixture tests on a tiny known dataset.

---

## Phase 8 — Data quality hardening

**Prompt:** Add: source freshness in CI, dbt_expectations distribution checks (e.g., daily revenue within expected range, return rate 0–30%), row-count anomaly test vs previous batch, test severity levels (warn vs error), and an `audit.dq_results` table populated from `run_results.json` via a post-run Python script.

**Done when:** Deliberately breaking data triggers the expected failures; DQ results queryable in SQL.

---

## Phase 9 — CI/CD

**Prompt:** GitHub Actions workflow: on PR, spin up Postgres service, `uv sync`, ruff, sqlfluff, pytest, generate small-scale data, ingest, `dbt build`, `dbt docs generate`. Publish dbt docs to GitHub Pages on main.

**Done when:** Green run on a PR; docs site live.

---

## Phase 10 — Power BI layer

Claude Code can't build the .pbix visuals. It produces everything around them; you build the report.

**Prompt:** Create `bi/powerbi/`: (1) `measures.dax` implementing every KPI in kpi_definitions.md with time intelligence (YTD, prior year, YoY %), (2) `theme.json`, (3) `dashboard_spec.md` with page-by-page wireframes: Executive Overview (KPI cards + trend), Sales Performance (region/category drill), Customers (acquisition, retention cohort matrix), Returns (rate by category/reason), (4) setup guide for connecting Power BI to Postgres as `bi_reader`, star schema relationships, and marking dim_date as the date table.

**Me:** Build the report in Desktop, save as PBIP (text-based, git-diffable), commit, add screenshots to README. Validate Power BI totals match `kpi_executive_summary`.

---

## Phase 11 — Documentation & polish

**Prompt:** Finish README: problem statement, Mermaid architecture diagram, ERD of the star schema, quickstart (`make all` from clone to dashboard-ready in one command), screenshots, KPI table, testing strategy, design decisions. Write ADRs in `docs/adr/` for: synthetic data, SCD2 choice, incremental facts, rejected-rows pattern. Generate `data_dictionary.md` from dbt YAML.

**Done when:** A stranger can clone and run `make all` successfully following only the README.

---

## Remaining for v1

As of 2026-12-23. Phases 0-8 and 11 are committed, apart from the README
screenshots. Phases 9 and 10 are written but not finished: CI has never run on
GitHub, and the report has not been opened in Power BI Desktop.

- [x] Merge `phase-5-dimensions` into `main` (it holds everything from Phase 5 on)
- [x] Create the GitHub repo, add it as `origin` and push `main`
- [ ] Enable Pages with source "GitHub Actions" and set the repo variable `PUBLISH_DOCS=true` (needs a public repo or a paid plan)
- [ ] Get a green CI run on a PR and confirm the dbt docs site is live (Phase 9)
- [x] Scaffold the four report pages and the model as a PBIP project
- [ ] Open `SalesAnalytics.pbip` in Power BI Desktop, refresh, and fix whatever does not render (Phase 10)
- [ ] Validate report totals against `kpi_executive_summary` (`setup_guide.md` step 6)
- [ ] Save from Desktop and commit the result
- [ ] Add screenshots to `bi/powerbi/screenshots/` and embed them in the README
- [x] Follow the README from a fresh clone and confirm `make all` succeeds (Phase 11)

---

## Stretch (after v1 ships)
- Orchestration with Dagster (asset graph over ingestion + dbt)
- Semantic layer via dbt MetricFlow
- Simple forecast model (revenue next 6 months) feeding a forecast page
- Row-level security in Power BI by region
