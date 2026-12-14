"""
Unit tests for DimensionalDataFlow.exec(): every task and the database are mocked.
Main point: a task only runs if all earlier tasks returned {'success': True}.
"""
from datetime import date
from unittest.mock import MagicMock, patch

import pyodbc
import pytest

from pipeline_dimensional_data import config, flow

ALL_TASKS = (["load_staging_tables", "validate_staging_data"]
             + [t["name"] for t in config.DIMENSION_TASKS]
             + [config.FACT_TASK["name"], config.FACT_ERROR_TASK["name"]])


@pytest.fixture
def mocked(test_logger):
    """Mock the DB connection, the audit writers and every task; collect the order tasks run in."""
    ran = []

    def ok(name):
        def run(*args, **kwargs):
            ran.append(name)
            return {"success": True, "task": name}
        return run

    with patch.object(flow, "get_logger", return_value=test_logger), \
         patch.object(flow.utils, "load_db_config", return_value={"database": "ORDER_DDS"}), \
         patch.object(flow.utils, "get_connection", return_value=MagicMock()) as get_connection, \
         patch.object(flow.utils, "generate_execution_id", return_value="fixed-execution-id"), \
         patch.object(flow.tasks, "register_pipeline_run") as register, \
         patch.object(flow.tasks, "finish_pipeline_run") as finish, \
         patch.object(flow.tasks, "log_skipped_task") as skipped, \
         patch.object(flow.tasks, "load_staging_tables", side_effect=ok("load_staging_tables")) as load, \
         patch.object(flow.tasks, "validate_staging_data", side_effect=ok("validate_staging_data")) as validate, \
         patch.object(flow.tasks, "update_dimension",
                      side_effect=lambda c, a, e, l, cfg: ok(cfg["name"])()) as update_dimension, \
         patch.object(flow.tasks, "update_fact", side_effect=ok("update_fact")) as update_fact, \
         patch.object(flow.tasks, "update_fact_error", side_effect=ok("update_fact_error")) as update_fact_error:
        yield {
            "ran": ran, "get_connection": get_connection, "register": register, "finish": finish,
            "skipped": skipped, "load": load, "validate": validate, "update_dimension": update_dimension,
            "update_fact": update_fact, "update_fact_error": update_fact_error,
        }


def test_execution_id_is_generated_in_init(mocked):
    data_flow = flow.DimensionalDataFlow()
    assert data_flow.execution_id == "fixed-execution-id"


def test_all_tasks_run_in_order_when_everything_succeeds(mocked):
    result = flow.DimensionalDataFlow().exec("1996-07-01", "1998-05-31")
    assert result["success"] is True
    assert mocked["ran"] == ALL_TASKS
    mocked["register"].assert_called_once()
    assert mocked["register"].call_args.args[1:] == ("fixed-execution-id", date(1996, 7, 1), date(1998, 5, 31))
    assert mocked["finish"].call_args.args[2] == "SUCCESS"
    mocked["skipped"].assert_not_called()


def test_fact_tasks_receive_the_date_window(mocked):
    flow.DimensionalDataFlow().exec("1997-01-01", "1997-12-31")
    assert mocked["update_fact"].call_args.args[4:] == (date(1997, 1, 1), date(1997, 12, 31))
    assert mocked["update_fact_error"].call_args.args[4:] == (date(1997, 1, 1), date(1997, 12, 31))


def test_validation_failure_skips_every_downstream_task(mocked):
    mocked["validate"].side_effect = lambda *a, **k: {"success": False, "task": "validate_staging_data"}
    result = flow.DimensionalDataFlow().exec("1996-07-01", "1998-05-31")

    assert result["success"] is False
    mocked["update_dimension"].assert_not_called()
    mocked["update_fact"].assert_not_called()
    mocked["update_fact_error"].assert_not_called()
    skipped_names = [c.args[2] for c in mocked["skipped"].call_args_list]
    assert skipped_names == ALL_TASKS[2:]                       # 8 dimensions + fact + fact_error
    assert mocked["finish"].call_args.args[2] == "FAILED"
    assert "validate_staging_data" in mocked["finish"].call_args.args[3]


def test_staging_load_failure_skips_validation_and_all_updates(mocked):
    mocked["load"].side_effect = lambda *a, **k: {"success": False, "task": "load_staging_tables"}
    result = flow.DimensionalDataFlow().exec("1996-07-01", "1998-05-31")
    assert result["success"] is False
    mocked["validate"].assert_not_called()
    assert len(mocked["skipped"].call_args_list) == len(ALL_TASKS) - 1


def test_dimension_failure_skips_later_dimensions_and_facts(mocked):
    failing = config.DIMENSION_TASKS[3]["name"]                  # update_dim_suppliers

    def update_dimension(conn, audit_conn, eid, logger, cfg):
        mocked["ran"].append(cfg["name"])
        return {"success": cfg["name"] != failing, "task": cfg["name"]}

    mocked["update_dimension"].side_effect = update_dimension
    result = flow.DimensionalDataFlow().exec("1996-07-01", "1998-05-31")

    assert result["success"] is False
    assert mocked["ran"][-1] == failing                          # nothing ran after the failure
    mocked["update_fact"].assert_not_called()
    statuses = {t["task"]: t for t in result["tasks"]}
    assert statuses["update_dim_territories"]["skipped"] is True
    assert statuses["update_fact"]["skipped"] is True


def test_task_result_without_success_true_counts_as_failure(mocked):
    mocked["load"].side_effect = lambda *a, **k: {"task": "load_staging_tables"}   # no 'success' key
    result = flow.DimensionalDataFlow().exec("1996-07-01", "1998-05-31")
    assert result["success"] is False
    mocked["validate"].assert_not_called()


def test_invalid_dates_stop_before_connecting(mocked):
    result = flow.DimensionalDataFlow().exec("1998-05-31", "1996-07-01")    # start after end
    assert result["success"] is False and "after" in result["error"]
    mocked["get_connection"].assert_not_called()
    result = flow.DimensionalDataFlow().exec("not-a-date", "1996-07-01")
    assert result["success"] is False
    result = flow.DimensionalDataFlow().exec(None, "1996-07-01")
    assert result["success"] is False


def test_missing_config_file_stops_before_connecting(mocked):
    with patch.object(flow.utils, "load_db_config", side_effect=FileNotFoundError("no cfg")):
        result = flow.DimensionalDataFlow().exec("1996-07-01", "1998-05-31")
    assert result["success"] is False and "no cfg" in result["error"]
    mocked["get_connection"].assert_not_called()


def test_connection_failure_is_reported_not_raised(mocked):
    mocked["get_connection"].side_effect = pyodbc.Error("08001", "server not reachable")
    result = flow.DimensionalDataFlow().exec("1996-07-01", "1998-05-31")
    assert result["success"] is False and "server not reachable" in result["error"]
    mocked["load"].assert_not_called()
    mocked["finish"].assert_not_called()                         # the run was never registered


def test_unexpected_exception_marks_run_failed(mocked):
    mocked["update_fact"].side_effect = RuntimeError("unexpected")
    result = flow.DimensionalDataFlow().exec("1996-07-01", "1998-05-31")
    assert result["success"] is False
    assert mocked["finish"].call_args.args[2] == "FAILED"
