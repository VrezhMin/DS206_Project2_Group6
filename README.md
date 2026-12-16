# DS 206 – Group Project 2 (Group 6): ORDER_DDS Dimensional Data Store

A reproducible ETL pipeline that loads the Northwind-style order data in
`data/raw_data_source.xlsx` into a dimensional data store (`ORDER_DDS`) on a
Dockerized SQL Server. It is built from staging tables, Pydantic data-quality
checks, eight slowly changing dimensions (SCD1–SCD4), a snapshot fact table, a
`fact_error` table and a full audit trail.

```bash
docker compose -f docker/docker-compose.yml up -d --wait     # SQL Server + all DDL
python main.py --start_date=1996-07-01 --end_date=1998-05-31  # run the pipeline
python -m pytest                                              # unit + integration tests
```

---

## Contents
1. [Architecture overview](#1-architecture-overview)
2. [Repository structure](#2-repository-structure)
3. [Setup: Docker](#3-setup-docker)
4. [Setup: Python environment](#4-setup-python-environment)
5. [Running the pipeline (CLI)](#5-running-the-pipeline-cli)
6. [Dimensional model (Group 6)](#6-dimensional-model-group-6)
7. [Data quality rules (Pydantic)](#7-data-quality-rules-pydantic)
8. [fact_error](#8-fact_error)
9. [Audit schema and audit queries](#9-audit-schema-and-audit-queries)
10. [Logging](#10-logging)
11. [Testing](#11-testing)
12. [Troubleshooting](#12-troubleshooting)
13. [Power BI dashboard (extra credit)](#13-power-bi-dashboard-extra-credit)

---

## 1. Architecture overview

```mermaid
flowchart LR
    X[data/raw_data_source.xlsx<br/>10 sheets] -->|1 load_staging_tables| S[(staging_raw_* tables<br/>staging_raw_id_sk)]
    S -->|2 validate_staging_data<br/>Pydantic| Q{severity}
    Q -->|CRITICAL| H[halt batch<br/>later tasks SKIPPED]
    Q -->|ERROR| QT[row quarantined<br/>audit.data_quality_errors]
    Q -->|valid| D[3 update_dim_*<br/>8 dimensions SCD1-4]
    D -->|4 update_fact<br/>MERGE, date window| F[(FactOrders)]
    D -->|5 update_fact_error| E[(fact_error)]
    subgraph audit schema
      R[audit.pipeline_runs]
      T[audit.task_logs]
      DQ[audit.data_quality_errors]
    end
```

| Step | Task (tasks.py) | What it does |
|---|---|---|
| 1 | `load_staging_tables` | Empties every staging raw table (TRUNCATE also resets `staging_raw_id_sk`) and reloads it from the Excel source. |
| 2 | `validate_staging_data` | Validates every staging row with strict Pydantic models. Bad transactional rows are quarantined; bad master data halts the batch. |
| 3 | `update_dimension` × 8 | Runs `update_dim_{table}.sql` (SCD1, SCD1 with delete, SCD2, SCD3 with delete, SCD4). |
| 4 | `update_fact` | MERGEs the order lines with `OrderDate` in `[start_date, end_date]` into `FactOrders`. |
| 5 | `update_fact_error` | Writes the order lines of the same window that could not enter `FactOrders` to `fact_error`. |

**Orchestration.** `DimensionalDataFlow` (`pipeline_dimensional_data/flow.py`) generates a unique
`execution_id` (UUID4) in `__init__` and registers the run in `audit.pipeline_runs`.
Its `exec(start_date, end_date)` method runs the tasks in this order. A task only runs if every
earlier task returned `{'success': True}`. After the first failure, every later task
is skipped and recorded as `SKIPPED` in `audit.task_logs`.

**Atomicity and idempotency.**
- **One transaction per task.** Each task runs in its own transaction on the ETL
  connection (`autocommit=False`): it commits completely or is rolled back completely.
  Audit rows are written on a second, autocommit connection, so they survive a rollback.
- **Safe re-runs.** Staging is reloaded from scratch, the dimension and fact scripts use
  `MERGE` / change detection, and `fact_error` is replaced for the processed window.
  Running the same command twice therefore gives the same result: the second run
  reports 0 inserted, updated and deleted rows.

**Parametrized SQL.** The scripts in `pipeline_dimensional_data/queries/` contain the
identifier placeholders `{database_name}`, `{schema_name}` and `{table_name}`.
`utils.render_sql()` fills them in, and only accepts plain identifiers.
Values (`execution_id`, `start_date`, `end_date`) are never formatted into the SQL: they
are bound as `?` parameters through pyodbc.

---

## 2. Repository structure

```
DS206_Project2_Group6/
├── README.md
├── main.py                       # CLI entry point
├── utils.py                      # flow-agnostic helpers (config, SQL files, connections, UUIDs, dates)
├── logger.py                     # structured logger (execution_id on every record)
├── sql_server_config.cfg         # database connection settings
├── requirements.txt              # pinned dependencies (pydantic, pytest, pyodbc, openpyxl)
├── pytest.ini
├── data/
│   └── raw_data_source.xlsx      # source data (10 sheets)
├── docker/
│   ├── docker-compose.yml        # SQL Server 2022 container
│   └── init_db.sh                # starts SQL Server and runs the DDL scripts on every start
├── infrastructure_initiation/
│   ├── dimensional_db_creation.sql          # CREATE DATABASE ORDER_DDS
│   ├── staging_raw_table_creation.sql       # 10 staging raw tables
│   └── dimensional_db_table_creation.sql    # Dim_SOR, sequences, dimensions, facts, fact_error, audit schema
├── pipeline_dimensional_data/
│   ├── config.py                 # flow configuration (paths, sheet -> staging map, task list)
│   ├── validators.py             # Pydantic staging models + validate_records()
│   ├── tasks.py                  # staging load, validation, SQL tasks, audit logging
│   ├── flow.py                   # DimensionalDataFlow
│   └── queries/
│       ├── update_dim_categories.sql   update_dim_customers.sql   update_dim_employees.sql
│       ├── update_dim_products.sql     update_dim_region.sql      update_dim_shippers.sql
│       ├── update_dim_suppliers.sql    update_dim_territories.sql
│       ├── update_fact.sql
│       └── update_fact_error.sql
├── logs/
│   └── logs_dimensional_data_pipeline.txt
├── dashboard/
│   └── group6_dashboard.pbix     # Power BI dashboard (extra credit)
└── tests/
    ├── conftest.py   test_utils.py   test_validators.py
    └── test_tasks.py test_flow.py    test_integration.py
```

---

## 3. Setup: Docker

**Requirements:** Docker Desktop (with Docker Compose v2).

**Apple Silicon Mac:** SQL Server only ships an Intel image. Open Docker Desktop and go to
**Settings → General**, tick **"Use Rosetta for x86_64/amd64 emulation on Apple Silicon"**,
then click **Apply & restart**. `docker-compose.yml` already sets `platform: linux/amd64`.

Start SQL Server from the repository root:

```bash
docker compose -f docker/docker-compose.yml up -d --wait
```

What happens:
1. The SQL Server 2022 container `ds206_group6_sqlserver` starts on port **1433**.
2. `docker/init_db.sh` waits until SQL Server accepts logins, then runs
   `dimensional_db_creation.sql` → `staging_raw_table_creation.sql` →
   `dimensional_db_table_creation.sql`.
3. The container reports **healthy** only after all three scripts succeeded, so
   `--wait` returns when `ORDER_DDS` is ready.

All three DDL scripts only create objects that do not exist yet, so they run again on
every container start without touching existing data.

```bash
docker logs ds206_group6_sqlserver 2>&1 | grep init_db   # see the init steps
docker compose -f docker/docker-compose.yml down          # stop (data is kept in a volume)
docker compose -f docker/docker-compose.yml down -v       # stop and delete all data (fresh start)
```

Connect with any SQL client (Azure Data Studio, VS Code, DBeaver):
server `localhost,1433`, user `sa`, password `Group6_DS206_Pass`.
Or connect from the terminal:

```bash
docker exec -it ds206_group6_sqlserver /opt/mssql-tools18/bin/sqlcmd -C -S localhost -U sa -P Group6_DS206_Pass -d ORDER_DDS
```

**Changing the password or port.** Set `MSSQL_SA_PASSWORD` / `MSSQL_PORT` before
`docker compose up`, and the same values as `DB_PASSWORD` / `DB_PORT` for Python (see below).

> Timestamps written by SQL Server (`GETDATE()`, `SYSDATETIME()`) use the container's
> time zone, which is UTC. Timestamps in the log file use your computer's local time.

---

## 4. Setup: Python environment

**Requirements:** Python 3.10+ and the **Microsoft ODBC Driver 18 for SQL Server** (pyodbc needs it).

### ODBC driver
| OS | Install |
|---|---|
| macOS (Homebrew) | `brew tap microsoft/mssql-release https://github.com/Microsoft/homebrew-mssql-release`<br/>`brew trust microsoft/mssql-release` *(newer Homebrew versions only)*<br/>`HOMEBREW_ACCEPT_EULA=Y brew install msodbcsql18` |
| Windows | Download and install "ODBC Driver 18 for SQL Server" from Microsoft |
| Ubuntu/Debian | Follow Microsoft's "Install the ODBC driver for SQL Server (Linux)" guide, package `msodbcsql18` |

Check: `odbcinst -q -d` (macOS/Linux) lists `[ODBC Driver 18 for SQL Server]`.

### Virtual environment
```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### Connection configuration: `sql_server_config.cfg`
```ini
[SQL_SERVER]
driver = ODBC Driver 18 for SQL Server
server = localhost
port = 1433
database = ORDER_DDS
username = sa
password = Group6_DS206_Pass
encrypt = yes
trust_server_certificate = yes
```
Every value can be overridden with an environment variable: `DB_DRIVER`, `DB_SERVER`,
`DB_PORT`, `DB_DATABASE`, `DB_USERNAME`, `DB_PASSWORD`, `DB_ENCRYPT`,
`DB_TRUST_SERVER_CERTIFICATE`.

---

## 5. Running the pipeline (CLI)

```bash
python main.py --start_date=YYYY-MM-DD --end_date=YYYY-MM-DD [--config FILE] [--source_file FILE]
```

| Argument | Required | Meaning |
|---|---|---|
| `--start_date` | yes | First `OrderDate` loaded into `FactOrders` / checked for `fact_error` (inclusive) |
| `--end_date` | yes | Last `OrderDate` (inclusive); must not be before `--start_date` |
| `--config` | no | Database config file (default `sql_server_config.cfg`) |
| `--source_file` | no | Excel source (default `data/raw_data_source.xlsx`) |

Examples:
```bash
# everything (the source covers 1996-07-04 .. 1998-05-06)
python main.py --start_date=1996-07-01 --end_date=1998-05-31

# only 1997 (dimensions are always fully updated; the fact window is 1997)
python main.py --start_date=1997-01-01 --end_date=1997-12-31
```

The command prints one line per task and ends with `Result: SUCCESS` (exit code 0)
or `Result: FAILED` (exit code 1):
```
execution_id: 619170d2-0b97-4982-8491-6d9b5495c22c
  OK       load_staging_tables        read=3259, inserted=3259
  OK       validate_staging_data      read=3259
  OK       update_dim_categories      read=8, inserted=8
  ...
  OK       update_fact                read=2155, inserted=2155
  OK       update_fact_error          read=2155
Result: SUCCESS
```

**What the date window controls.** Dimensions always reflect the full source. Only
`FactOrders` and `fact_error` are limited to the window:
- order lines in the window are inserted or updated;
- fact lines in the window that are no longer valid in the source are removed (snapshot);
- fact lines outside the window are never touched.

---

## 6. Dimensional model (Group 6)

### Tables
| Table | Type | Keys |
|---|---|---|
| `Dim_SOR` | system-of-record dimension | `SOR_SK` (PK), `staging_raw_table_name` (unique), `source_table_name`, `SOR_Name` |
| `DimCategories` | **SCD1 with delete** | `category_id_sk_durable` (PK), `category_id_nk` |
| `DimCustomers` | **SCD2** | `customer_id_sk_table` (PK), `customer_id_sk_durable`, `customer_id_nk`, `ValidFrom`, `ValidTo`, `IsCurrent` |
| `DimEmployees` | **SCD1 with delete** | `employee_id_sk_durable` (PK), `employee_id_nk`, `reports_to_id_nk` |
| `DimProducts` | **SCD2** | `product_id_sk_table` (PK), `product_id_sk_durable`, `product_id_nk`, `supplier_id_nk`, `category_id_nk`, `ValidFrom`, `ValidTo`, `IsCurrent` |
| `DimRegion` | **SCD1** | `region_id_sk_durable` (PK), `region_id_nk` |
| `DimShippers` | **SCD1** | `shipper_id_sk_durable` (PK), `shipper_id_nk` |
| `DimSuppliers` + `DimSuppliers_History` | **SCD4** | current: `supplier_id_sk_durable` (PK), `supplier_id_nk`, `ValidFrom`; history: `supplier_id_sk_table` (PK), `supplier_id_sk_durable`, `ValidFrom`, `ValidTo` |
| `DimTerritories` | **SCD3 with delete** | `territory_id_sk_durable` (PK), `territory_id_nk`, `region_id_nk`; tracked attribute `TerritoryDescription` + `TerritoryDescription_Prev1` + `TerritoryDescription_Prev1_ValidTo` |
| `FactOrders` | **snapshot fact**, grain = one order line | `fact_order_sk` (PK), unique (`order_id_nk`, `product_id_nk`) |
| `fact_error` | rejected order lines | `fact_error_sk` (PK) |

**Key naming** (Lecture 9 SCD templates, Midterm 2 answer key):
- **`<entity>_id_sk_table`**: surrogate key of one row version (IDENTITY). Used by SCD2 and the SCD4 history table.
- **`<entity>_id_sk_durable`**: durable key that stays the same for every version of an
  entity. Each dimension has its own **SEQUENCE** (`dbo.<entity>_id_sk_durable_seq`).
- **`<entity>_id_nk`**: natural key from the source.
- **`SOR_SK` + `staging_raw_id_nk`**: every dimension row points to its `Dim_SOR` row and
  to the staging row it was loaded from. The fact tables carry `SOR_SK` + `staging_raw_id_sk`.
- **Audit columns** on every table (Lecture 11): `DI_Job_ID` (= `execution_id`),
  `DI_Create_Date`, `DI_Modified_Date`.

### SCD behaviour
| SCD type | New entity | Changed entity | Entity removed from source |
|---|---|---|---|
| SCD1 | insert | overwrite | kept |
| SCD1 with delete | insert | overwrite | **deleted** |
| SCD2 | insert (new durable key) | old version closed (`ValidTo`, `IsCurrent = 0`) + new version with the **same durable key** | current version closed (history kept) |
| SCD3 with delete | insert | `TerritoryDescription` → `_Prev1` with `_Prev1_ValidTo`; other columns overwritten | **deleted** |
| SCD4 | insert into current table | old version copied to `DimSuppliers_History`, current row overwritten | **removed from the current table, kept in history** |

### FactOrders
- **Grain:** one row per order line (`OrderID` + `ProductID`), with dates, measures
  (`UnitPrice`, `Quantity`, `Discount`, computed `SalesAmount = UnitPrice × Quantity × (1 − Discount)`),
  `Freight` and the ship-to details.
- **SCD2 links ("as was").** Links to SCD2 dimensions use the `*_sk_table` of the version
  that was current when the line was first loaded. That version stays on the line even
  after the customer or product changes.
- **Other links.** SCD1 and SCD3 dimensions are linked by their durable key.
- **Deletes.** `DimEmployees` and `DimTerritories` are "with delete" dimensions, so their
  foreign keys use `ON DELETE SET NULL`. A delete never fails, and the next fact run
  moves those lines to `fact_error`.
- **Freight.** `Freight` is an order-level value repeated on every line of the order, so
  aggregate it per order, not per line.

---

## 7. Data quality rules (Pydantic)

`pipeline_dimensional_data/validators.py` defines one **strict** Pydantic model per staging
table. Strict means no silent type conversion: `"12"` is not accepted as an integer. The
rules run right after staging is loaded and before any dimension or fact table is touched.

| Entity | Rules |
|---|---|
| all | correct data types; primary key present (not NULL); text lengths fit the target columns |
| Categories, Region, Shippers, Suppliers | ID > 0; name/description not empty |
| Customers | `CustomerID` 1–10 letters/digits; `CompanyName` not empty |
| Employees | `EmployeeID` > 0; first/last name not empty; `BirthDate` 1900..today; `HireDate` after `BirthDate`, not in the future; `ReportsTo` > 0 and not the employee themselves |
| Products | `ProductID` > 0; name not empty; `UnitPrice` > 0; stock/order/reorder levels ≥ 0; `Discontinued` is a boolean |
| Territories | `TerritoryID` digits only (text, leading zeros kept); description not empty; `RegionID` > 0 |
| Orders | `OrderID` > 0; `OrderDate` required and between 1990-01-01 and today; `RequiredDate` / `ShippedDate` not before `OrderDate` (`ShippedDate` may be empty = not shipped); `Freight` ≥ 0; `TerritoryID` digits only |
| Order Details | `OrderID`, `ProductID` > 0; `UnitPrice` > 0; `Quantity` > 0; `Discount` between 0 and 1 |
| every table | not empty; no duplicate primary keys |

**Severity: quarantine or halt.**
| Severity | When | Action |
|---|---|---|
| `CRITICAL` | empty table, duplicate primary key, or any invalid row in **master data** (Categories, Customers, Employees, Products, Region, Shippers, Suppliers, Territories) | **Halt the batch.** The validation task fails, and all dimension and fact tasks are `SKIPPED`. Dropping a master row would look like a deletion to the "with delete" dimensions, so the batch stops instead. |
| `ERROR` | invalid row in **transactional data** (Orders, Order Details) | **Quarantine the row.** The row is removed from staging and kept as JSON in `audit.data_quality_errors`; the rest of the batch continues. |

Every failure is logged with the row identifier (`staging_raw_id_sk` and the natural key),
the field and the reason. It goes to the log file and to `audit.data_quality_errors`. The
number of quarantined rows per table is stored in `audit.task_logs.rows_quarantined`.

Whether a natural key *matches* a dimension (e.g. an order for an unknown customer) is
not a validation error. `fact_error` handles that case.

---

## 8. fact_error

`update_fact_error.sql` uses the same rules as `update_fact.sql`, the other way round. An
order line goes to `fact_error` when:
- **a natural key is missing or unknown:** the order, customer, employee, product,
  shipper or territory has no matching (current) dimension row;
- **a measure is out of range:** `Quantity` ≤ 0, `UnitPrice` < 0, or `Discount` not
  between 0 and 1;
- **the line is a duplicate** in staging.

`error_reason` lists every problem, e.g. `Unknown employee_id_nk; Unknown territory_id_nk`.
Each staging order line in the window ends up in exactly one of `FactOrders` or `fact_error`.
Lines without a usable date (their order is missing) are checked on every run.

---

## 9. Audit schema and audit queries

### `audit.pipeline_runs` (one row per run)
| Column | Type | Meaning |
|---|---|---|
| `execution_id` | UNIQUEIDENTIFIER, **PK** | run id (UUID4, generated in `DimensionalDataFlow.__init__`) |
| `start_date_param`, `end_date_param` | DATE | the CLI window |
| `started_at`, `ended_at` | DATETIME2 | run start / end |
| `status` | NVARCHAR | `RUNNING`, `SUCCESS` or `FAILED` |
| `error_message` | NVARCHAR(MAX) | failed task(s) or the error that stopped the run |

### `audit.task_logs` (one row per task per run)
| Column | Type | Meaning |
|---|---|---|
| `task_log_id` | INT IDENTITY, **PK** | |
| `execution_id` | UNIQUEIDENTIFIER, **FK** → `pipeline_runs` | |
| `task_name` | NVARCHAR | e.g. `load_staging_tables`, `validate_staging_raw_Orders`, `update_dim_customers`, `update_fact` |
| `source_table`, `target_table` | NVARCHAR | |
| `started_at`, `ended_at` | DATETIME2 | |
| `rows_read`, `rows_inserted`, `rows_updated`, `rows_deleted`, `rows_quarantined` | INT | row counts |
| `status` | NVARCHAR | `RUNNING`, `SUCCESS`, `FAILED` or `SKIPPED` (a prerequisite failed) |
| `error_message` | NVARCHAR(MAX) | |

For SCD2, `rows_updated` counts versions closed because the entity changed, and
`rows_deleted` counts versions closed because the entity left the source.

### `audit.data_quality_errors` (one row per failed check)
`dq_error_id` (PK), `execution_id` (FK), `source_table`, `staging_raw_id_sk`, `record_key`,
`field_name`, `error_message`, `severity` (`CRITICAL`/`ERROR`), `action_taken`
(`HALTED`/`QUARANTINED`), `raw_record` (the row as JSON), `logged_at`.

### Useful queries
```sql
USE ORDER_DDS;

-- Latest runs
SELECT TOP 10 execution_id, start_date_param, end_date_param, started_at, ended_at, status, error_message
FROM audit.pipeline_runs ORDER BY started_at DESC;

-- Tasks of the latest run, in order
SELECT t.task_name, t.status, t.rows_read, t.rows_inserted, t.rows_updated, t.rows_deleted,
       t.rows_quarantined, DATEDIFF(MILLISECOND, t.started_at, t.ended_at) AS duration_ms, t.error_message
FROM audit.task_logs AS t
WHERE t.execution_id = (SELECT TOP 1 execution_id FROM audit.pipeline_runs ORDER BY started_at DESC)
ORDER BY t.task_log_id;

-- Data quality problems of the latest run
SELECT source_table, staging_raw_id_sk, record_key, field_name, error_message, severity, action_taken
FROM audit.data_quality_errors
WHERE execution_id = (SELECT TOP 1 execution_id FROM audit.pipeline_runs ORDER BY started_at DESC);

-- Why order lines were rejected
SELECT error_reason, COUNT(*) AS lines FROM dbo.fact_error GROUP BY error_reason ORDER BY lines DESC;

-- Full SCD2 history of one customer
SELECT customer_id_sk_table, customer_id_sk_durable, City, ValidFrom, ValidTo, IsCurrent
FROM dbo.DimCustomers WHERE customer_id_nk = 'ALFKI' ORDER BY ValidFrom;

-- Which run created / last changed each fact row
SELECT f.order_id_nk, f.product_id_nk, r.started_at, r.status
FROM dbo.FactOrders AS f JOIN audit.pipeline_runs AS r ON r.execution_id = f.DI_Job_ID;
```

---

## 10. Logging

`logger.py` writes to `logs/logs_dimensional_data_pipeline.txt` and to the console. Every
line carries a timestamp, the level, the run's `execution_id` and the task name:

```
2026-12-13 14:23:11 | INFO     | execution_id=ba22516a-8bc6-4ae0-b0b0-02d017eb0c91 | update_dim_customers | succeeded: rows_read=91, rows_inserted=91, rows_updated=0, rows_deleted=0, rows_quarantined=0
2026-12-13 14:23:11 | WARNING  | execution_id=... | validate_staging_raw_OrderDetails | ERROR row staging_raw_id_sk=2156 key=10249|1 field=Quantity: Input should be greater than 0 -> QUARANTINED
```

The module is called `logger.py`, not `logging.py`, so that it does not shadow Python's
built-in `logging` module.

---

## 11. Testing

```bash
python -m pytest                    # everything (integration tests skip themselves if SQL Server is down)
python -m pytest -m "not integration"  # unit tests only, no database needed
python -m pytest -m integration -v     # integration tests only (container must be running)
```

| File | What it covers |
|---|---|
| `test_utils.py` | Config parsing (env overrides, missing file → `FileNotFoundError`, empty config → `ValueError`), connection string, `pyodbc.Error` propagation, SQL file reading with a mocked file system, identifier validation (injection and `None` rejected), date parsing, result-set handling |
| `test_validators.py` | Every Pydantic model accepts a valid record and rejects wrong data types, missing primary keys, out-of-range values (prices, quantities, discount [0, 1]) and invalid date ranges; severity rules (halt vs quarantine, duplicates, empty table) |
| `test_tasks.py` | Tasks with mocked pyodbc: commit on success, rollback and `FAILED` log on `pyodbc.Error`, NULL parameters rejected before any SQL, parameter passing for the date window, staging load (TRUNCATE + insert, missing file/sheet/column), quarantine vs halt, audit SQL |
| `test_flow.py` | `DimensionalDataFlow.exec()` gating: all tasks run in order on success; after a failure (staging, validation, a dimension, a missing `success` key) every downstream task is skipped and logged as `SKIPPED`; invalid dates, missing config and connection errors are reported, not raised |
| `test_integration.py` | End-to-end against Docker: builds a separate `ORDER_DDS_TEST` database from the DDL scripts and runs the real flow on a seeded Excel file. Checks the first load, audit rows and `Dim_SOR` links; idempotency; SCD1 / SCD1-delete / SCD2 (incl. "as was" fact keys) / SCD3 / SCD4 transitions; `fact_error` routing; quarantine; halting on bad master data; the date window |

The integration tests never touch `ORDER_DDS`. They drop `ORDER_DDS_TEST` at the end;
set `KEEP_TEST_DB=1` to keep it for inspection.

---

## 12. Troubleshooting

| Problem | Fix |
|---|---|
| `Library not loaded: .../libodbc.2.dylib` or `Can't open lib 'ODBC Driver 18 for SQL Server'` | Install the ODBC driver (section 4). |
| `Refusing to load formula ... from untrusted tap` (Homebrew) | `brew trust microsoft/mssql-release`, then install again. |
| Container never becomes healthy | `docker logs ds206_group6_sqlserver`; on Apple Silicon enable Rosetta in Docker Desktop. |
| Port 1433 already in use | Stop the other SQL Server container, or `MSSQL_PORT=1434 docker compose ... up -d` and `DB_PORT=1434 python main.py ...` |
| `Login timeout expired` | The container is still starting; wait for `healthy` (`docker ps`). |
| Start over with an empty database | `docker compose -f docker/docker-compose.yml down -v && docker compose -f docker/docker-compose.yml up -d --wait` |

---

## 13. Power BI dashboard (extra credit)

`dashboard/group6_dashboard.pbix` imports `ORDER_DDS` (FactOrders and the nine dimension
tables) through two Power Query parameters, `SqlServer` and `SqlDatabase`. The file
already contains the loaded data, so it opens with every visual filled. To refresh it
against your own container: run the pipeline, then in Power BI Desktop go to
**Transform data → Edit parameters**, set `SqlServer` to `localhost,1433`, click
**Refresh**, and sign in on the **Database** tab with the credentials from
`sql_server_config.cfg`.

| Page | Content |
|---|---|
| Sales Overview | Year / Category / Region slicers, Reset all slicers button, 4 cards, monthly sales vs. same month last year (line), sales by category (bar, shows the Category Tooltip on hover), sales by customer country and year (matrix) |
| Customers & Employees | Year / Customer country slicers, Reset all slicers button, customer table (drill-through source), sales by employee (bar), sales by shipper (donut), orders placed vs. orders shipped per month (line) |
| Customer Details | Drill-through page (right-click a customer → Drill through → Customer Details) with a Back button, Year / Category slicers, Reset all slicers button, 4 cards, order lines (table), sales by category (bar) |
| Category Tooltip | Hidden tooltip page with 4 cards for the hovered category |

**Model.** Every table keeps its key: `fact_order_sk` and the dimension surrogate keys
from the DDS, plus `DimDate[date_id_pk_sk]` (YYYYMMDD). FactOrders links to DimDate
through `order_date_id_fk_sk` (active) and `shipped_date_id_fk_sk` (inactive, used with
`USERELATIONSHIP`). DimProducts links to DimCategories and DimSuppliers, and
DimTerritories to DimRegion, through their natural keys. DimDate is a calendar for
1996–1998 marked as the date table.

**Measures.** All 28 measures are in the `KeyMeasures` table, in three display folders:

| Folder | Measures |
|---|---|
| Base (8) | total sales, total quantity, order count, average order value, gross sales, discount amount, average discount %, total freight |
| Date Intelligence (13) | YTD, QTD, MTD, previous year, YoY change, YoY %, previous-year YTD, previous month, MoM change, MoM %, rolling 3 months, running total at date level, orders shipped by ship date |
| Calculate Filter (7) | discounted sales, late orders, late order %, unshipped orders, high-value orders (> 2,000), sales of discontinued products, sales in Gold regions |

Expected values with no slicer selected: total sales 1,265,793.04, 830 orders,
51,317 units, 37 late orders, 21 unshipped orders.
