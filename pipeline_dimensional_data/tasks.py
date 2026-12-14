"""
ETL tasks of the dimensional data flow (DS 206 - Group Project 2, Group 6).

Every task:
  - runs inside ONE transaction on the ETL connection: it either commits
    completely or is rolled back completely (atomicity),
  - can be re-run with the same input without changing the result
    (staging is emptied and reloaded; the SQL scripts use MERGE),
  - writes a row to audit.task_logs (on a separate autocommit connection, so
    the log survives a rollback),
  - returns a dict with 'success': True or False. The flow only starts a task
    if every task before it returned success True.
"""
from decimal import Decimal
from pathlib import Path

import openpyxl

import utils
from pipeline_dimensional_data import config
from pipeline_dimensional_data.validators import validate_records

COUNT_KEYS = ("rows_read", "rows_inserted", "rows_updated", "rows_deleted", "rows_quarantined")


# =============================================================================
# Audit logging (audit.pipeline_runs, audit.task_logs)
# =============================================================================
def register_pipeline_run(audit_conn, execution_id, start_date, end_date):
    """Insert the run into audit.pipeline_runs with status RUNNING."""
    cursor = audit_conn.cursor()
    cursor.execute(
        "INSERT INTO audit.pipeline_runs (execution_id, start_date_param, end_date_param, status) "
        "VALUES (?, ?, ?, N'RUNNING');",
        execution_id, start_date, end_date,
    )
    cursor.close()


def finish_pipeline_run(audit_conn, execution_id, status, error_message=None):
    """Close the run in audit.pipeline_runs with SUCCESS or FAILED."""
    cursor = audit_conn.cursor()
    cursor.execute(
        "UPDATE audit.pipeline_runs SET ended_at = SYSDATETIME(), status = ?, error_message = ? "
        "WHERE execution_id = ?;",
        status, error_message, execution_id,
    )
    cursor.close()


def start_task_log(audit_conn, execution_id, task_name, source_table=None, target_table=None) -> int:
    """Insert a RUNNING row into audit.task_logs and return its task_log_id."""
    cursor = audit_conn.cursor()
    cursor.execute(
        "SET NOCOUNT ON; "
        "INSERT INTO audit.task_logs (execution_id, task_name, source_table, target_table, status) "
        "OUTPUT INSERTED.task_log_id VALUES (?, ?, ?, ?, N'RUNNING');",
        execution_id, task_name, source_table, target_table,
    )
    task_log_id = cursor.fetchone()[0]
    cursor.close()
    return task_log_id


def finish_task_log(audit_conn, task_log_id, status, counts=None, error_message=None):
    """Close a task_logs row with its row counts and final status."""
    counts = counts or {}
    cursor = audit_conn.cursor()
    cursor.execute(
        "UPDATE audit.task_logs SET ended_at = SYSDATETIME(), rows_read = ?, rows_inserted = ?, "
        "rows_updated = ?, rows_deleted = ?, rows_quarantined = ?, status = ?, error_message = ? "
        "WHERE task_log_id = ?;",
        *[int(counts.get(key) or 0) for key in COUNT_KEYS], status, error_message, task_log_id,
    )
    cursor.close()


def log_skipped_task(audit_conn, execution_id, task_name, source_table=None, target_table=None,
                     reason="A prerequisite task did not succeed"):
    """Record a task that was not run because an earlier task failed."""
    cursor = audit_conn.cursor()
    cursor.execute(
        "INSERT INTO audit.task_logs (execution_id, task_name, source_table, target_table, "
        "ended_at, status, error_message) VALUES (?, ?, ?, ?, SYSDATETIME(), N'SKIPPED', ?);",
        execution_id, task_name, source_table, target_table, reason,
    )
    cursor.close()


def _normalise_counts(raw: dict) -> dict:
    return {key: int(raw.get(key) or 0) for key in COUNT_KEYS}


def _run_in_transaction(task_name, source_table, target_table, conn, audit_conn, execution_id, logger, work):
    """
    Run work() in one transaction and log it.
    work() returns the row counts; any exception rolls everything back.
    """
    extra = {"task": task_name}
    task_log_id = None
    try:
        task_log_id = start_task_log(audit_conn, execution_id, task_name, source_table, target_table)
        logger.info("started (source=%s, target=%s)", source_table, target_table, extra=extra)
        counts = _normalise_counts(work())
        conn.commit()
        finish_task_log(audit_conn, task_log_id, "SUCCESS", counts)
        logger.info("succeeded: %s", ", ".join(f"{k}={v}" for k, v in counts.items()), extra=extra)
        return {"success": True, "task": task_name, **counts}
    except Exception as exc:  # any failure: roll back, log, report
        try:
            conn.rollback()
        except Exception:
            pass
        message = f"{type(exc).__name__}: {exc}"
        logger.error("failed and was rolled back: %s", message, extra=extra)
        if task_log_id is not None:
            try:
                finish_task_log(audit_conn, task_log_id, "FAILED", error_message=message)
            except Exception as log_exc:
                logger.error("could not write the task log: %s", log_exc, extra=extra)
        return {"success": False, "task": task_name, "error": message}


# =============================================================================
# Task 1: load the Excel source into the staging raw tables
# =============================================================================
def _convert_value(column, value):
    """Excel value -> value for the staging column."""
    if value is None:
        return None
    if column in config.DECIMAL_SCALE and isinstance(value, (int, float)):
        return Decimal(str(round(value, config.DECIMAL_SCALE[column])))
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def read_source_sheets(source_file) -> dict:
    """
    Read every configured sheet of the Excel source.
    Returns {sheet_name: [tuple of values in config column order, ...]}.
    Raises FileNotFoundError, or ValueError if a sheet or column is missing.
    """
    source_file = Path(source_file)
    if not source_file.is_file():
        raise FileNotFoundError(f"Source file not found: {source_file}")
    workbook = openpyxl.load_workbook(source_file, read_only=True, data_only=True)
    try:
        data = {}
        for sheet_name, table_cfg in config.STAGING_TABLES.items():
            if sheet_name not in workbook.sheetnames:
                raise ValueError(f"Sheet '{sheet_name}' is missing from {source_file.name}")
            rows = workbook[sheet_name].iter_rows(values_only=True)
            header = [str(h).strip() if h is not None else "" for h in next(rows, [])]
            missing = [c for c in table_cfg["columns"] if c not in header]
            if missing:
                raise ValueError(f"Sheet '{sheet_name}' is missing column(s): {', '.join(missing)}")
            positions = [header.index(c) for c in table_cfg["columns"]]
            data[sheet_name] = [
                tuple(_convert_value(c, row[p]) for c, p in zip(table_cfg["columns"], positions))
                for row in rows
                if row is not None and any(v is not None for v in row)
            ]
        return data
    finally:
        workbook.close()


def load_staging_tables(conn, audit_conn, execution_id, logger, source_file=config.SOURCE_FILE) -> dict:
    """Empty every staging raw table and reload it from the Excel source (one transaction)."""
    def work():
        sheets = read_source_sheets(source_file)
        cursor = conn.cursor()
        total = 0
        for sheet_name, table_cfg in config.STAGING_TABLES.items():
            table = f"[{config.DATABASE_NAME}].[{config.SCHEMA_NAME}].[{table_cfg['table']}]"
            columns = table_cfg["columns"] + ["DI_Job_ID"]
            rows = [values + (execution_id,) for values in sheets[sheet_name]]
            # TRUNCATE also resets staging_raw_id_sk, so a reload gives the same ids
            cursor.execute(f"TRUNCATE TABLE {table};")
            if rows:
                placeholders = ", ".join("?" for _ in columns)
                cursor.executemany(
                    f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders});", rows)
            total += len(rows)
            logger.info("%s -> %s: %d rows", sheet_name, table_cfg["table"], len(rows),
                        extra={"task": "load_staging_tables"})
        cursor.close()
        return {"rows_read": total, "rows_inserted": total}

    return _run_in_transaction("load_staging_tables", Path(source_file).name, "staging_raw_* (10 tables)",
                               conn, audit_conn, execution_id, logger, work)


# =============================================================================
# Task 2: Pydantic validation of the staging data
# =============================================================================
def _fetch_staging_rows(conn, table_cfg) -> list:
    columns = ["staging_raw_id_sk"] + table_cfg["columns"]
    cursor = conn.cursor()
    cursor.execute(
        f"SELECT {', '.join(columns)} FROM [{config.DATABASE_NAME}].[{config.SCHEMA_NAME}]."
        f"[{table_cfg['table']}] ORDER BY staging_raw_id_sk;")
    rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
    cursor.close()
    return rows


def _write_quality_issues(conn, execution_id, issues):
    if not issues:
        return
    cursor = conn.cursor()
    cursor.executemany(
        "INSERT INTO audit.data_quality_errors (execution_id, source_table, staging_raw_id_sk, record_key, "
        "field_name, error_message, severity, action_taken, raw_record) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);",
        [(execution_id, i.source_table, i.staging_raw_id_sk, i.record_key, i.field_name,
          i.error_message[:1000], i.severity, i.action_taken, i.raw_record) for i in issues],
    )
    cursor.close()


def validate_staging_table(conn, audit_conn, execution_id, logger, sheet_name) -> dict:
    """
    Validate one staging raw table. Every failure is logged (row id + field +
    reason) to the log file and to audit.data_quality_errors.
    ERROR rows are quarantined (deleted from staging, kept as JSON in the audit
    table); a CRITICAL issue fails the task, which halts the batch.
    """
    table_cfg = config.STAGING_TABLES[sheet_name]
    task_name = f"validate_{table_cfg['table']}"
    extra = {"task": task_name}
    task_log_id = None
    try:
        task_log_id = start_task_log(audit_conn, execution_id, task_name, table_cfg["table"], None)
        rows = _fetch_staging_rows(conn, table_cfg)
        result = validate_records(table_cfg["table"], rows, table_cfg["primary_key"], table_cfg["kind"])

        for issue in result.issues:
            logger.warning("%s row staging_raw_id_sk=%s key=%s field=%s: %s -> %s",
                           issue.severity, issue.staging_raw_id_sk, issue.record_key, issue.field_name,
                           issue.error_message, issue.action_taken, extra=extra)
        _write_quality_issues(conn, execution_id, result.issues)

        quarantined = 0
        if not result.halt and result.quarantine_ids:
            cursor = conn.cursor()
            ids = sorted(i for i in result.quarantine_ids if i is not None)
            for start in range(0, len(ids), 1000):
                chunk = ids[start:start + 1000]
                cursor.execute(
                    f"DELETE FROM [{config.DATABASE_NAME}].[{config.SCHEMA_NAME}].[{table_cfg['table']}] "
                    f"WHERE staging_raw_id_sk IN ({', '.join('?' for _ in chunk)});", *chunk)
                quarantined += cursor.rowcount
            cursor.close()
        conn.commit()  # keeps the audit rows even when the batch is halted below

        counts = {"rows_read": result.rows_read, "rows_quarantined": quarantined}
        if result.halt:
            critical = sum(1 for i in result.issues if i.severity == config.SEVERITY_CRITICAL)
            message = f"{critical} CRITICAL data quality issue(s) in {table_cfg['table']}; batch halted"
            finish_task_log(audit_conn, task_log_id, "FAILED", counts, message)
            logger.error(message, extra=extra)
            return {"success": False, "task": task_name, "error": message, **_normalise_counts(counts)}

        finish_task_log(audit_conn, task_log_id, "SUCCESS", counts)
        logger.info("rows_read=%d, rows_quarantined=%d", result.rows_read, quarantined, extra=extra)
        return {"success": True, "task": task_name, **_normalise_counts(counts)}
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        message = f"{type(exc).__name__}: {exc}"
        logger.error("failed and was rolled back: %s", message, extra=extra)
        if task_log_id is not None:
            try:
                finish_task_log(audit_conn, task_log_id, "FAILED", error_message=message)
            except Exception as log_exc:
                logger.error("could not write the task log: %s", log_exc, extra=extra)
        return {"success": False, "task": task_name, "error": message}


def validate_staging_data(conn, audit_conn, execution_id, logger) -> dict:
    """Validate every staging table; fails (halts the batch) if any table has a CRITICAL issue."""
    results = [validate_staging_table(conn, audit_conn, execution_id, logger, sheet)
               for sheet in config.STAGING_TABLES]
    failed = [r["task"] for r in results if not r["success"]]
    summary = {
        "success": not failed,
        "task": "validate_staging_data",
        "rows_read": sum(r.get("rows_read", 0) for r in results),
        "rows_quarantined": sum(r.get("rows_quarantined", 0) for r in results),
        "tables": results,
    }
    if failed:
        summary["error"] = f"Validation failed for: {', '.join(failed)}"
    return summary


# =============================================================================
# Tasks 3-5: dimension, fact and fact_error SQL scripts
# =============================================================================
def run_sql_script(conn, query_file, table_name, params) -> dict:
    """
    Read a parametrized script from the queries folder, fill in the
    identifiers, run it with the given ? values and return its result row.
    Does NOT commit: the calling task decides.
    """
    if any(value is None for value in params):
        raise ValueError(f"{query_file}: parameter values (execution_id, dates) must not be NULL")
    sql = utils.render_sql(
        utils.read_sql_file(config.QUERIES_DIR / query_file),
        database_name=config.DATABASE_NAME, schema_name=config.SCHEMA_NAME, table_name=table_name,
    )
    cursor = conn.cursor()
    try:
        cursor.execute(sql, *params)
        return utils.fetch_result_row(cursor)
    finally:
        cursor.close()


def update_dimension(conn, audit_conn, execution_id, logger, task_cfg) -> dict:
    """Run one update_dim_*.sql script (SCD1-SCD4) in its own transaction."""
    return _run_in_transaction(
        task_cfg["name"], task_cfg["source"], task_cfg["table"], conn, audit_conn, execution_id, logger,
        lambda: run_sql_script(conn, task_cfg["query"], task_cfg["table"], [execution_id]),
    )


def update_fact(conn, audit_conn, execution_id, logger, start_date, end_date) -> dict:
    """MERGE the order lines of [start_date, end_date] into FactOrders."""
    task_cfg = config.FACT_TASK
    return _run_in_transaction(
        task_cfg["name"], task_cfg["source"], task_cfg["table"], conn, audit_conn, execution_id, logger,
        lambda: run_sql_script(conn, task_cfg["query"], task_cfg["table"],
                               [execution_id, start_date, end_date]),
    )


def update_fact_error(conn, audit_conn, execution_id, logger, start_date, end_date) -> dict:
    """Route the order lines of [start_date, end_date] that cannot enter FactOrders to fact_error."""
    task_cfg = config.FACT_ERROR_TASK
    return _run_in_transaction(
        task_cfg["name"], task_cfg["source"], task_cfg["table"], conn, audit_conn, execution_id, logger,
        lambda: run_sql_script(conn, task_cfg["query"], task_cfg["table"],
                               [execution_id, start_date, end_date]),
    )
