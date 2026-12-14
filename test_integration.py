"""
End-to-end tests against the Dockerized SQL Server.

They build a separate database, ORDER_DDS_TEST, from the same three DDL scripts
(so ORDER_DDS is never touched), write a small seeded Excel source, run the
real DimensionalDataFlow on it and check the results in the database:
  - first load, audit rows, Dim_SOR links
  - idempotency (a second identical run changes nothing)
  - SCD1, SCD1 with delete, SCD2 ("as was" fact keys), SCD3, SCD4 transitions
  - fact_error routing and Pydantic quarantine
  - halting on bad master data (downstream tasks SKIPPED)
  - the start_date / end_date window

Run:  python -m pytest -m integration      (the container must be running)
The tests are skipped automatically when SQL Server cannot be reached.
Set KEEP_TEST_DB=1 to keep ORDER_DDS_TEST afterwards for inspection.
"""
import copy
import logging
import os
import re
from datetime import datetime
from pathlib import Path

import openpyxl
import pyodbc
import pytest

import utils
from pipeline_dimensional_data import config, flow

pytestmark = pytest.mark.integration

TEST_DB = "ORDER_DDS_TEST"
DDL_DIR = Path(__file__).resolve().parent.parent / "infrastructure_initiation"
DDL_FILES = ["dimensional_db_creation.sql", "staging_raw_table_creation.sql", "dimensional_db_table_creation.sql"]
FULL_WINDOW = ("1996-01-01", "1998-12-31")


# --- seeded source data (one list of rows per Excel sheet, columns as in config.py) --------
def dt(*parts):
    return datetime(*parts)


SEED = {
    "Categories": [(1, "Beverages", "Soft drinks"), (2, "Condiments", "Sauces"), (3, "Seafood", "Fish")],
    "Customers": [
        ("ALFKI", "Alfreds Futterkiste", "Maria Anders", "Sales Representative", "Obere Str. 57", "Berlin",
         None, "12209", "Germany", "030-0074321", None),
        ("BONAP", "Bon app'", "Laurence Lebihan", "Owner", "12, rue des Bouchers", "Marseille",
         None, "13008", "France", "91.24.45.40", None),
    ],
    "Employees": [
        (1, "Davolio", "Nancy", "Sales Representative", "Ms.", dt(1948, 12, 8), dt(1992, 5, 1), "507 20th Ave",
         "Seattle", "WA", "98122", "USA", "(206) 555-9857", "5467", "BA in psychology", 2, "davolio.bmp"),
        (2, "Fuller", "Andrew", "Vice President, Sales", "Dr.", dt(1952, 2, 19), dt(1992, 8, 14), "908 Capital Way",
         "Tacoma", "WA", "98401", "USA", "(206) 555-9482", "3457", "PhD", None, "fuller.bmp"),
        (3, "Leverling", "Janet", "Sales Representative", "Ms.", dt(1963, 8, 30), dt(1992, 4, 1), "722 Moss Bay",
         "Kirkland", "WA", "98033", "USA", "(206) 555-3412", "3355", "BS in chemistry", 2, "leverling.bmp"),
    ],
    "OrderDetails": [(10248, 1, 18, 12, 0), (10248, 2, 19, 10, 0.05), (10249, 3, 10, 5, 0), (10250, 1, 18, 20, 0.1)],
    "Orders": [
        (10248, "ALFKI", 1, dt(1996, 7, 4), dt(1996, 8, 1), dt(1996, 7, 16), 1, 32.38, "Alfreds", "Obere Str. 57",
         "Berlin", None, "12209", "Germany", "01581"),
        (10249, "BONAP", 3, dt(1996, 7, 5), dt(1996, 8, 16), dt(1996, 7, 10), 2, 11.61, "Bon app'", "12, rue",
         "Marseille", None, "13008", "France", "98004"),
        (10250, "ALFKI", 3, dt(1997, 1, 8), dt(1997, 2, 5), None, 2, 65.83, "Alfreds", "Obere Str. 57",
         "Berlin", None, "12209", "Germany", "98004"),
    ],
    "Products": [(1, "Chai", 1, 1, "10 boxes x 20 bags", 18, 39, 0, 10, False),
                 (2, "Chang", 1, 1, "24 - 12 oz bottles", 19, 17, 40, 25, False),
                 (3, "Aniseed Syrup", 2, 2, "12 - 550 ml bottles", 10, 13, 70, 25, False)],
    "Region": [(1, "Eastern", "Gold", "High"), (2, "Western", "Silver", "Medium")],
    "Shippers": [(1, "Speedy Express", "(503) 555-9831"), (2, "United Package", "(503) 555-3199")],
    "Suppliers": [
        (1, "Exotic Liquids", "Charlotte Cooper", "Purchasing Manager", "49 Gilbert St.", "London", None,
         "EC1 4SD", "UK", "(171) 555-2222", None, None),
        (2, "New Orleans Cajun Delights", "Shelley Burke", "Order Administrator", "P.O. Box 78934",
         "New Orleans", "LA", "70117", "USA", "(100) 555-4822", None, "#CAJUN.HTM#"),
    ],
    "Territories": [("01581", "Westboro", "WE", 1), ("98004", "Bellevue", "BE", 2)],
}


def write_source(path, data):
    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for sheet_name, table_cfg in config.STAGING_TABLES.items():
        sheet = workbook.create_sheet(sheet_name)
        sheet.append(table_cfg["columns"])
        for row in data[sheet_name]:
            sheet.append(list(row))
    workbook.save(path)


def replace_row(rows, key, new_row):
    return [new_row if row[0] == key else row for row in rows]


# --- test database and helpers -----------------------------------------------------------
class IntegrationDatabase:
    def __init__(self, db_config, work_dir):
        self.config = {**db_config, "database": TEST_DB}
        self.work_dir = work_dir
        self.cfg_file = work_dir / "test_db.cfg"
        self.cfg_file.write_text("[SQL_SERVER]\n" + "\n".join(f"{k} = {v}" for k, v in self.config.items()) + "\n")
        self.source_file = work_dir / "test_source.xlsx"
        self.conn = None

    def build(self):
        master = utils.get_connection({**self.config, "database": "master"}, autocommit=True, timeout=5)
        self._drop(master)
        for name in DDL_FILES:
            sql = (DDL_DIR / name).read_text(encoding="utf-8").replace("ORDER_DDS", TEST_DB)
            for batch in re.split(r"^\s*GO\s*;?\s*$", sql, flags=re.MULTILINE | re.IGNORECASE):
                if batch.strip():
                    master.cursor().execute(batch)
        master.close()
        self.conn = utils.get_connection(self.config, autocommit=True)

    def drop(self):
        if self.conn is not None:
            self.conn.close()
        master = utils.get_connection({**self.config, "database": "master"}, autocommit=True, timeout=5)
        self._drop(master)
        master.close()

    @staticmethod
    def _drop(master):
        master.cursor().execute(
            f"USE master; IF DB_ID('{TEST_DB}') IS NOT NULL BEGIN "
            f"ALTER DATABASE [{TEST_DB}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE [{TEST_DB}]; END;")

    def scalar(self, sql, *params):
        return self.conn.cursor().execute(sql, *params).fetchone()[0]

    def rows(self, sql, *params):
        cursor = self.conn.cursor().execute(sql, *params)
        columns = [c[0] for c in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def run(self, data, start=FULL_WINDOW[0], end=FULL_WINDOW[1]):
        write_source(self.source_file, data)
        return flow.DimensionalDataFlow(db_config_path=self.cfg_file, source_file=self.source_file).exec(start, end)


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    try:
        db_config = utils.load_db_config(config.DB_CONFIG_FILE)
        utils.get_connection({**db_config, "database": "master"}, autocommit=True, timeout=5).close()
    except (pyodbc.Error, FileNotFoundError, ValueError) as exc:
        pytest.skip(f"SQL Server is not reachable, integration tests skipped: {exc}")

    quiet = logging.getLogger("tests.integration")
    quiet.handlers, quiet.propagate = [logging.NullHandler()], False
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(config, "DATABASE_NAME", TEST_DB)          # scripts and tasks use the test database
        mp.setattr(flow, "get_logger", lambda execution_id: quiet)
        database = IntegrationDatabase(db_config, tmp_path_factory.mktemp("integration"))
        database.build()
        yield database
        if os.environ.get("KEEP_TEST_DB") != "1":
            database.drop()


def task(result, name):
    return next(t for t in result["tasks"] if t["task"] == name)


def no_changes(result, name):
    t = task(result, name)
    return t["success"] and t["rows_inserted"] == t["rows_updated"] == t["rows_deleted"] == 0


# --- 1. first load ---------------------------------------------------------------------------
def test_first_load_populates_every_table(db):
    result = db.run(SEED)
    assert result["success"] is True, result

    counts = {table: db.scalar(f"SELECT COUNT(*) FROM dbo.{table}") for table in (
        "DimCategories", "DimCustomers", "DimEmployees", "DimProducts", "DimRegion", "DimShippers",
        "DimSuppliers", "DimSuppliers_History", "DimTerritories", "FactOrders", "fact_error")}
    assert counts == {"DimCategories": 3, "DimCustomers": 2, "DimEmployees": 3, "DimProducts": 3,
                      "DimRegion": 2, "DimShippers": 2, "DimSuppliers": 2, "DimSuppliers_History": 0,
                      "DimTerritories": 2, "FactOrders": 4, "fact_error": 0}


def test_first_load_writes_audit_rows(db):
    run = db.rows("SELECT TOP 1 * FROM audit.pipeline_runs ORDER BY started_at DESC")[0]
    assert run["status"] == "SUCCESS" and run["ended_at"] is not None
    assert str(run["start_date_param"]) == FULL_WINDOW[0]
    logs = db.rows("SELECT task_name, status FROM audit.task_logs WHERE execution_id = ?", run["execution_id"])
    assert len(logs) == 21 and {log["status"] for log in logs} == {"SUCCESS"}
    # the run id is stamped on the loaded rows (DI_Job_ID)
    assert db.scalar("SELECT COUNT(*) FROM dbo.FactOrders WHERE DI_Job_ID = ?", run["execution_id"]) == 4


def test_dimensions_and_fact_point_to_the_right_dim_sor_row(db):
    wrong = db.scalar("""
        SELECT COUNT(*) FROM dbo.DimProducts d JOIN dbo.Dim_SOR s ON s.SOR_SK = d.SOR_SK
        WHERE s.staging_raw_table_name <> 'staging_raw_Products'""")
    assert wrong == 0
    assert db.scalar("""
        SELECT COUNT(*) FROM dbo.FactOrders f JOIN dbo.Dim_SOR s ON s.SOR_SK = f.SOR_SK
        WHERE s.staging_raw_table_name = 'staging_raw_OrderDetails'""") == 4


def test_territory_ids_keep_leading_zeros(db):
    assert db.scalar("SELECT COUNT(*) FROM dbo.DimTerritories WHERE territory_id_nk = '01581'") == 1


# --- 2. idempotency -----------------------------------------------------------------------------
def test_second_identical_run_changes_nothing(db):
    before = db.rows("SELECT order_id_nk, product_id_nk, customer_id_sk_table, product_id_sk_table, SalesAmount "
                     "FROM dbo.FactOrders ORDER BY order_id_nk, product_id_nk")
    result = db.run(SEED)
    assert result["success"] is True
    for name in [t["name"] for t in config.DIMENSION_TASKS] + ["update_fact"]:
        assert no_changes(result, name), task(result, name)
    after = db.rows("SELECT order_id_nk, product_id_nk, customer_id_sk_table, product_id_sk_table, SalesAmount "
                    "FROM dbo.FactOrders ORDER BY order_id_nk, product_id_nk")
    assert before == after


# --- 3. SCD transitions, fact_error and quarantine -------------------------------------------------
CHANGED = copy.deepcopy(SEED)
CHANGED["Customers"] = replace_row(CHANGED["Customers"], "ALFKI",
                                   CHANGED["Customers"][0][:5] + ("Yerevan",) + CHANGED["Customers"][0][6:])
CHANGED["Products"] = replace_row(CHANGED["Products"], 1, (1, "Chai", 1, 1, "10 boxes x 20 bags", 20, 39, 0, 10, False))
CHANGED["Territories"] = replace_row(CHANGED["Territories"], "01581", ("01581", "Westborough", "WE", 1))
CHANGED["Suppliers"] = [CHANGED["Suppliers"][0][:9] + ("(374) 10-000000",) + CHANGED["Suppliers"][0][10:]]
CHANGED["Categories"] = [row for row in CHANGED["Categories"] if row[0] != 3]
CHANGED["Shippers"] = replace_row(CHANGED["Shippers"], 2, (2, "United Package Ltd", "(503) 555-3199"))
CHANGED["Region"] = replace_row(CHANGED["Region"], 2, (2, "Western", "Silver", "High"))
CHANGED["Employees"] = [row for row in CHANGED["Employees"] if row[0] != 3]
CHANGED["OrderDetails"] = CHANGED["OrderDetails"] + [(10248, 99, 5, 1, 0),     # unknown product -> fact_error
                                                     (10249, 1, 18, 0, 0)]     # Quantity 0 -> quarantined


@pytest.fixture(scope="module")
def changed_run(db):
    keys_before = {
        "alfki_sk_table": db.scalar("SELECT customer_id_sk_table FROM dbo.DimCustomers WHERE customer_id_nk = 'ALFKI'"),
        "alfki_sk_durable": db.scalar("SELECT customer_id_sk_durable FROM dbo.DimCustomers WHERE customer_id_nk = 'ALFKI'"),
        "chai_sk_table": db.scalar("SELECT product_id_sk_table FROM dbo.DimProducts WHERE product_id_nk = 1"),
        "supplier2_durable": db.scalar("SELECT supplier_id_sk_durable FROM dbo.DimSuppliers WHERE supplier_id_nk = 2"),
        "shipper2_durable": db.scalar("SELECT shipper_id_sk_durable FROM dbo.DimShippers WHERE shipper_id_nk = 2"),
    }
    result = db.run(CHANGED)
    return result, keys_before


def test_changed_run_succeeds(changed_run):
    result, _ = changed_run
    assert result["success"] is True, result


def test_scd2_customer_change_adds_a_version_with_the_same_durable_key(db, changed_run):
    _, before = changed_run
    versions = db.rows("SELECT * FROM dbo.DimCustomers WHERE customer_id_nk = 'ALFKI' ORDER BY customer_id_sk_table")
    assert len(versions) == 2
    old, new = versions
    assert old["City"] == "Berlin" and old["IsCurrent"] is False and old["ValidTo"] is not None
    assert new["City"] == "Yerevan" and new["IsCurrent"] is True and new["ValidTo"] is None
    assert old["customer_id_sk_durable"] == new["customer_id_sk_durable"] == before["alfki_sk_durable"]


def test_fact_keeps_the_scd2_version_that_was_current_when_loaded(db, changed_run):
    _, before = changed_run
    line = db.rows("SELECT * FROM dbo.FactOrders WHERE order_id_nk = 10248 AND product_id_nk = 1")[0]
    assert line["customer_id_sk_table"] == before["alfki_sk_table"]     # "as was": still the Berlin version
    assert line["product_id_sk_table"] == before["chai_sk_table"]       # still the old Chai price version
    assert db.scalar("SELECT COUNT(*) FROM dbo.DimProducts WHERE product_id_nk = 1") == 2


def test_scd3_territory_keeps_current_and_prior_value(db, changed_run):
    row = db.rows("SELECT * FROM dbo.DimTerritories WHERE territory_id_nk = '01581'")[0]
    assert row["TerritoryDescription"] == "Westborough"
    assert row["TerritoryDescription_Prev1"] == "Westboro"
    assert row["TerritoryDescription_Prev1_ValidTo"] is not None
    assert db.scalar("SELECT COUNT(*) FROM dbo.DimTerritories") == 2      # no new rows for SCD3


def test_scd4_supplier_change_and_delete_go_to_history(db, changed_run):
    _, before = changed_run
    current = db.rows("SELECT * FROM dbo.DimSuppliers")
    assert [(r["supplier_id_nk"], r["Phone"]) for r in current] == [(1, "(374) 10-000000")]
    history = db.rows("SELECT * FROM dbo.DimSuppliers_History ORDER BY supplier_id_nk")
    assert [(r["supplier_id_nk"], r["Phone"]) for r in history] == [(1, "(171) 555-2222"), (2, "(100) 555-4822")]
    assert history[1]["supplier_id_sk_durable"] == before["supplier2_durable"]
    assert all(r["ValidTo"] is not None for r in history)


def test_scd1_change_overwrites_and_scd1_delete_removes(db, changed_run):
    _, before = changed_run
    shipper = db.rows("SELECT * FROM dbo.DimShippers WHERE shipper_id_nk = 2")[0]
    assert shipper["CompanyName"] == "United Package Ltd"
    assert shipper["shipper_id_sk_durable"] == before["shipper2_durable"]  # overwritten in place
    assert db.scalar("SELECT RegionImportance FROM dbo.DimRegion WHERE region_id_nk = 2") == "High"
    assert db.scalar("SELECT COUNT(*) FROM dbo.DimCategories WHERE category_id_nk = 3") == 0
    assert db.scalar("SELECT COUNT(*) FROM dbo.DimEmployees WHERE employee_id_nk = 3") == 0


def test_lines_with_unknown_keys_move_from_fact_to_fact_error(db, changed_run):
    # employee 3 was deleted: both of her order lines leave the fact table
    assert db.scalar("SELECT COUNT(*) FROM dbo.FactOrders") == 2
    errors = db.rows("SELECT order_id_nk, product_id_nk, error_reason FROM dbo.fact_error "
                     "ORDER BY order_id_nk, product_id_nk")
    assert [(e["order_id_nk"], e["product_id_nk"], e["error_reason"]) for e in errors] == [
        (10248, 99, "Unknown product_id_nk"),
        (10249, 3, "Unknown employee_id_nk"),
        (10250, 1, "Unknown employee_id_nk"),
    ]
    assert db.scalar("SELECT COUNT(*) FROM dbo.FactOrders WHERE employee_id_sk_durable IS NULL") == 0


def test_invalid_line_is_quarantined_and_logged(db, changed_run):
    result, _ = changed_run
    issue = db.rows("SELECT * FROM audit.data_quality_errors WHERE execution_id = ?", result["execution_id"])
    assert len(issue) == 1
    assert (issue[0]["source_table"], issue[0]["field_name"], issue[0]["action_taken"]) == \
           ("staging_raw_OrderDetails", "Quantity", "QUARANTINED")
    assert db.scalar("SELECT rows_quarantined FROM audit.task_logs WHERE execution_id = ? "
                     "AND task_name = 'validate_staging_raw_OrderDetails'", result["execution_id"]) == 1
    # every remaining staging line is in exactly one of FactOrders / fact_error
    staging = db.scalar("SELECT COUNT(*) FROM dbo.staging_raw_OrderDetails")
    assert staging == 5
    assert db.scalar("SELECT COUNT(*) FROM dbo.FactOrders") + db.scalar("SELECT COUNT(*) FROM dbo.fact_error") == staging


def test_rerun_of_changed_data_is_idempotent(db, changed_run):
    fact_error_before = db.rows("SELECT order_id_nk, product_id_nk, error_reason FROM dbo.fact_error "
                                "ORDER BY order_id_nk, product_id_nk")
    result = db.run(CHANGED)
    assert result["success"] is True
    for name in [t["name"] for t in config.DIMENSION_TASKS] + ["update_fact"]:
        assert no_changes(result, name), task(result, name)
    assert db.scalar("SELECT COUNT(*) FROM dbo.DimSuppliers_History") == 2
    assert db.rows("SELECT order_id_nk, product_id_nk, error_reason FROM dbo.fact_error "
                   "ORDER BY order_id_nk, product_id_nk") == fact_error_before


# --- 4. bad master data halts the batch -------------------------------------------------------
def test_invalid_master_data_halts_and_skips_downstream_tasks(db):
    customers_before = db.scalar("SELECT COUNT(*) FROM dbo.DimCustomers")
    bad = copy.deepcopy(CHANGED)
    bad["Customers"] = bad["Customers"] + [("NEWCU", None, None, None, None, "Paris", None, None, "France",
                                            None, None)]               # CompanyName missing
    result = db.run(bad)

    assert result["success"] is False
    run = db.rows("SELECT * FROM audit.pipeline_runs WHERE execution_id = ?", result["execution_id"])[0]
    assert run["status"] == "FAILED" and "validate_staging_data" in run["error_message"]
    statuses = {r["task_name"]: r["status"] for r in db.rows(
        "SELECT task_name, status FROM audit.task_logs WHERE execution_id = ?", result["execution_id"])}
    assert statuses["validate_staging_raw_Customers"] == "FAILED"
    assert all(statuses[t["name"]] == "SKIPPED" for t in config.DIMENSION_TASKS)
    assert statuses["update_fact"] == statuses["update_fact_error"] == "SKIPPED"
    assert db.scalar("SELECT COUNT(*) FROM dbo.DimCustomers") == customers_before      # nothing changed
    halted = db.rows("SELECT * FROM audit.data_quality_errors WHERE execution_id = ? AND action_taken = 'HALTED'",
                     result["execution_id"])
    assert halted and halted[0]["record_key"] == "NEWCU" and halted[0]["field_name"] == "CompanyName"


# --- 5. the start_date / end_date window --------------------------------------------------------
def test_fact_load_only_touches_the_given_window(db):
    # Order 10248 (1996) disappears from the source ...
    without_10248 = copy.deepcopy(CHANGED)
    without_10248["Orders"] = [o for o in without_10248["Orders"] if o[0] != 10248]
    without_10248["OrderDetails"] = [d for d in without_10248["OrderDetails"] if d[0] != 10248]

    # ... a 1997-only run must leave the 1996 fact lines alone
    result = db.run(without_10248, "1997-01-01", "1997-12-31")
    assert result["success"] is True
    assert db.scalar("SELECT COUNT(*) FROM dbo.FactOrders WHERE order_id_nk = 10248") == 2

    # ... and a run covering 1996 removes them (the snapshot mirrors the source window)
    result = db.run(without_10248, "1996-01-01", "1996-12-31")
    assert result["success"] is True
    assert db.scalar("SELECT COUNT(*) FROM dbo.FactOrders WHERE order_id_nk = 10248") == 0
    assert task(result, "update_fact")["rows_deleted"] == 2
