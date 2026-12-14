"""Unit tests for pipeline_dimensional_data/tasks.py: pyodbc and files are mocked."""
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

import openpyxl
import pyodbc
import pytest

from pipeline_dimensional_data import config, tasks


@pytest.fixture
def audit_calls():
    """Replace the audit-table writers with mocks (the audit connection is tested separately)."""
    with patch.object(tasks, "start_task_log", return_value=42) as start, \
         patch.object(tasks, "finish_task_log") as finish:
        yield start, finish


# --- run_sql_script ------------------------------------------------------------------
def test_run_sql_script_fills_identifiers_and_passes_values(mock_conn, execution_id):
    with patch.object(tasks.utils, "read_sql_file",
                      return_value="SELECT * FROM [{database_name}].[{schema_name}].[{table_name}] WHERE x = ?;"):
        counts = tasks.run_sql_script(mock_conn, "update_dim_region.sql", "DimRegion", [execution_id])
    cursor = mock_conn.cursor.return_value
    cursor.execute.assert_called_once_with(
        "SELECT * FROM [ORDER_DDS].[dbo].[DimRegion] WHERE x = ?;", execution_id)
    assert counts == {"rows_read": 10, "rows_inserted": 4, "rows_updated": 3, "rows_deleted": 2}
    cursor.close.assert_called_once()


def test_run_sql_script_missing_query_file_raises(mock_conn, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "QUERIES_DIR", tmp_path)
    with pytest.raises(FileNotFoundError):
        tasks.run_sql_script(mock_conn, "missing.sql", "DimRegion", ["id"])
    mock_conn.cursor.assert_not_called()


# --- update_dimension / update_fact / update_fact_error ------------------------------
def test_update_dimension_success_commits_and_logs(mock_conn, audit_calls, execution_id, test_logger):
    start, finish = audit_calls
    task_cfg = config.DIMENSION_TASKS[0]
    result = tasks.update_dimension(mock_conn, MagicMock(), execution_id, test_logger, task_cfg)

    assert result["success"] is True
    assert result["rows_inserted"] == 4 and result["rows_deleted"] == 2
    mock_conn.commit.assert_called_once()
    mock_conn.rollback.assert_not_called()
    start.assert_called_once()
    assert finish.call_args.args[2] == "SUCCESS"


def test_update_dimension_pyodbc_error_rolls_back_and_reports_failure(mock_conn, audit_calls, execution_id,
                                                                     test_logger):
    _, finish = audit_calls
    mock_conn.cursor.return_value.execute.side_effect = pyodbc.Error("42000", "Invalid object name")
    result = tasks.update_dimension(mock_conn, MagicMock(), execution_id, test_logger, config.DIMENSION_TASKS[0])

    assert result["success"] is False
    assert "Invalid object name" in result["error"]
    mock_conn.rollback.assert_called_once()
    mock_conn.commit.assert_not_called()
    assert finish.call_args.args[2] == "FAILED"


def test_null_parameters_are_rejected_before_any_sql(mock_conn, audit_calls, execution_id, test_logger):
    """A NULL execution_id or date must never reach the database."""
    result = tasks.update_dimension(mock_conn, MagicMock(), None, test_logger, config.DIMENSION_TASKS[0])
    assert result["success"] is False and "must not be NULL" in result["error"]
    result = tasks.update_fact(mock_conn, MagicMock(), execution_id, test_logger, None, date(1998, 1, 1))
    assert result["success"] is False and "must not be NULL" in result["error"]
    mock_conn.cursor.return_value.execute.assert_not_called()


def test_update_fact_passes_execution_id_and_date_window(mock_conn, audit_calls, execution_id, test_logger):
    with patch.object(tasks, "run_sql_script", return_value={"rows_read": 5, "rows_inserted": 5}) as run:
        result = tasks.update_fact(mock_conn, MagicMock(), execution_id, test_logger,
                                   date(1996, 7, 1), date(1996, 12, 31))
    run.assert_called_once_with(mock_conn, "update_fact.sql", "FactOrders",
                                [execution_id, date(1996, 7, 1), date(1996, 12, 31)])
    assert result["success"] is True and result["rows_inserted"] == 5


def test_update_fact_error_uses_its_own_script_and_table(mock_conn, audit_calls, execution_id, test_logger):
    with patch.object(tasks, "run_sql_script", return_value={}) as run:
        tasks.update_fact_error(mock_conn, MagicMock(), execution_id, test_logger,
                                date(1997, 1, 1), date(1997, 1, 31))
    assert run.call_args.args[1:3] == ("update_fact_error.sql", "fact_error")


def test_task_log_failure_is_reported_not_raised(mock_conn, execution_id, test_logger):
    with patch.object(tasks, "start_task_log", side_effect=pyodbc.Error("08S01", "link failure")):
        result = tasks.update_dimension(mock_conn, MagicMock(), execution_id, test_logger,
                                        config.DIMENSION_TASKS[0])
    assert result["success"] is False


# --- audit helpers -----------------------------------------------------------------------------
def test_register_and_finish_pipeline_run_write_expected_values(cursor_factory, execution_id):
    audit_conn = MagicMock()
    cursor = cursor_factory()
    audit_conn.cursor.return_value = cursor
    tasks.register_pipeline_run(audit_conn, execution_id, date(1996, 7, 1), date(1998, 5, 31))
    tasks.finish_pipeline_run(audit_conn, execution_id, "FAILED", "boom")
    first, second = cursor.execute.call_args_list
    assert "INSERT INTO audit.pipeline_runs" in first.args[0]
    assert first.args[1:] == (execution_id, date(1996, 7, 1), date(1998, 5, 31))
    assert "UPDATE audit.pipeline_runs" in second.args[0]
    assert second.args[1:] == ("FAILED", "boom", execution_id)


def test_start_task_log_returns_new_id(cursor_factory, execution_id):
    audit_conn = MagicMock()
    audit_conn.cursor.return_value = cursor_factory(["task_log_id"], (7,))
    assert tasks.start_task_log(audit_conn, execution_id, "update_dim_region", "src", "DimRegion") == 7


def test_finish_task_log_writes_all_counts(cursor_factory):
    audit_conn = MagicMock()
    cursor = cursor_factory()
    audit_conn.cursor.return_value = cursor
    tasks.finish_task_log(audit_conn, 7, "SUCCESS", {"rows_read": 9, "rows_inserted": 1, "rows_quarantined": 2})
    assert cursor.execute.call_args.args[1:] == (9, 1, 0, 0, 2, "SUCCESS", None, 7)


# --- staging load ------------------------------------------------------------------------------
def test_convert_value_rounds_decimals_and_keeps_text():
    assert tasks._convert_value("Discount", 0.05000000074505806) == Decimal("0.05")
    assert tasks._convert_value("UnitPrice", 18) == Decimal("18")
    assert tasks._convert_value("Quantity", 12.0) == 12
    assert tasks._convert_value("TerritoryID", "01581") == "01581"
    assert tasks._convert_value("ShippedDate", None) is None


def _write_workbook(path, drop_sheet=None, drop_column=None):
    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for sheet_name, table_cfg in config.STAGING_TABLES.items():
        if sheet_name == drop_sheet:
            continue
        sheet = workbook.create_sheet(sheet_name)
        sheet.append([c for c in table_cfg["columns"] if c != drop_column])
    workbook["Region"].append([1, "Eastern", "Gold", "High"])
    workbook.save(path)


def test_read_source_sheets_reads_rows_in_config_order(tmp_path):
    path = tmp_path / "source.xlsx"
    _write_workbook(path)
    data = tasks.read_source_sheets(path)
    assert set(data) == set(config.STAGING_TABLES)
    assert data["Region"] == [(1, "Eastern", "Gold", "High")]
    assert data["Orders"] == []


def test_read_source_sheets_missing_file_raises():
    with pytest.raises(FileNotFoundError):
        tasks.read_source_sheets("no_such_file.xlsx")


def test_read_source_sheets_missing_sheet_or_column_raises(tmp_path):
    path = tmp_path / "source.xlsx"
    _write_workbook(path, drop_sheet="Shippers")
    with pytest.raises(ValueError, match="Shippers"):
        tasks.read_source_sheets(path)
    _write_workbook(path, drop_column="OrderDate")
    with pytest.raises(ValueError, match="OrderDate"):
        tasks.read_source_sheets(path)


def test_load_staging_tables_truncates_and_inserts_every_table(mock_conn, audit_calls, execution_id, test_logger):
    sheets = {name: [] for name in config.STAGING_TABLES}
    sheets["Region"] = [(1, "Eastern", "Gold", "High"), (2, "Western", "Silver", "Medium")]
    with patch.object(tasks, "read_source_sheets", return_value=sheets):
        result = tasks.load_staging_tables(mock_conn, MagicMock(), execution_id, test_logger, "x.xlsx")
    cursor = mock_conn.cursor.return_value
    truncates = [c.args[0] for c in cursor.execute.call_args_list if c.args[0].startswith("TRUNCATE")]
    assert len(truncates) == 10                      # every staging table is emptied first
    sql, rows = cursor.executemany.call_args.args    # only Region has rows
    assert "staging_raw_Region" in sql and rows[0] == (1, "Eastern", "Gold", "High", execution_id)
    assert result["success"] is True and result["rows_inserted"] == 2
    mock_conn.commit.assert_called_once()


def test_load_staging_tables_rolls_back_when_source_is_missing(mock_conn, audit_calls, execution_id, test_logger):
    result = tasks.load_staging_tables(mock_conn, MagicMock(), execution_id, test_logger, "no_such_file.xlsx")
    assert result["success"] is False and "FileNotFoundError" in result["error"]
    mock_conn.rollback.assert_called_once()


# --- validation task ---------------------------------------------------------------------------
def _staging_rows(columns, rows):
    cursor = MagicMock()
    cursor.fetchall.return_value = rows
    cursor.rowcount = 1
    return cursor


def test_validate_staging_table_quarantines_bad_order_lines(audit_calls, execution_id, test_logger):
    conn = MagicMock()
    good = (1, 10248, 11, Decimal("14"), 12, Decimal("0"))
    bad = (2, 10248, 42, Decimal("9.8"), 0, Decimal("0"))          # Quantity 0
    conn.cursor.return_value = _staging_rows(None, [good, bad])
    _, finish = audit_calls
    result = tasks.validate_staging_table(conn, MagicMock(), execution_id, test_logger, "OrderDetails")

    assert result["success"] is True and result["rows_quarantined"] == 1
    executed = [c.args[0] for c in conn.cursor.return_value.execute.call_args_list]
    assert any(sql.startswith("DELETE FROM") and "staging_raw_OrderDetails" in sql for sql in executed)
    conn.cursor.return_value.executemany.assert_called_once()     # issue written to audit.data_quality_errors
    conn.commit.assert_called_once()
    assert finish.call_args.args[2] == "SUCCESS"


def test_validate_staging_table_halts_on_bad_master_row(audit_calls, execution_id, test_logger):
    conn = MagicMock()
    bad_region = (1, 1, "", None, None)                              # empty RegionDescription
    conn.cursor.return_value = _staging_rows(None, [bad_region])
    _, finish = audit_calls
    result = tasks.validate_staging_table(conn, MagicMock(), execution_id, test_logger, "Region")

    assert result["success"] is False and "CRITICAL" in result["error"]
    executed = [c.args[0] for c in conn.cursor.return_value.execute.call_args_list]
    assert not any(sql.startswith("DELETE") for sql in executed)     # nothing is quarantined on a halt
    conn.commit.assert_called_once()                                 # the audit rows are kept
    assert finish.call_args.args[2] == "FAILED"


def test_validate_staging_data_fails_if_any_table_fails(execution_id, test_logger):
    def fake(conn, audit_conn, eid, logger, sheet):
        return {"success": sheet != "Customers", "task": f"validate_{sheet}", "rows_read": 1}
    with patch.object(tasks, "validate_staging_table", side_effect=fake) as validate:
        result = tasks.validate_staging_data(MagicMock(), MagicMock(), execution_id, test_logger)
    assert validate.call_count == 10                                 # every table is still checked
    assert result["success"] is False and "validate_Customers" in result["error"]
