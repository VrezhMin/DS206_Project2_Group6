"""
Orchestration of the dimensional data flow (DS 206 - Group Project 2, Group 6).

DimensionalDataFlow runs every task of tasks.py in a fixed order:

    1. load_staging_tables      Excel -> staging raw tables
    2. validate_staging_data    Pydantic checks (quarantine or halt)
    3. update_dim_*             8 dimensions (SCD1, SCD2, SCD3, SCD4)
    4. update_fact              FactOrders for [start_date, end_date]
    5. update_fact_error        fact_error for [start_date, end_date]

Dependency rule: a task only runs if every task before it returned
{'success': True}. As soon as one task fails, all later tasks are skipped
(and recorded as SKIPPED in audit.task_logs). The run itself is recorded in
audit.pipeline_runs (RUNNING -> SUCCESS / FAILED).
"""
from pathlib import Path

import utils
from logger import get_logger
from pipeline_dimensional_data import config, tasks


class DimensionalDataFlow:
    def __init__(self, db_config_path=config.DB_CONFIG_FILE, source_file=config.SOURCE_FILE):
        # Unique id of this run; it is written to every log line, to
        # audit.pipeline_runs / audit.task_logs and to DI_Job_ID in the tables.
        self.execution_id = utils.generate_execution_id()
        self.logger = get_logger(self.execution_id)
        self.db_config_path = Path(db_config_path)
        self.source_file = Path(source_file)
        self.task_results = []

    def _task_plan(self, conn, audit_conn, start_date, end_date):
        """The ordered list of (task name, source, target, function to run)."""
        eid, log = self.execution_id, self.logger
        plan = [
            ("load_staging_tables", self.source_file.name, "staging_raw_* (10 tables)",
             lambda: tasks.load_staging_tables(conn, audit_conn, eid, log, self.source_file)),
            ("validate_staging_data", "staging_raw_* (10 tables)", None,
             lambda: tasks.validate_staging_data(conn, audit_conn, eid, log)),
        ]
        for task_cfg in config.DIMENSION_TASKS:
            plan.append((task_cfg["name"], task_cfg["source"], task_cfg["table"],
                         lambda cfg=task_cfg: tasks.update_dimension(conn, audit_conn, eid, log, cfg)))
        plan.append((config.FACT_TASK["name"], config.FACT_TASK["source"], config.FACT_TASK["table"],
                     lambda: tasks.update_fact(conn, audit_conn, eid, log, start_date, end_date)))
        plan.append((config.FACT_ERROR_TASK["name"], config.FACT_ERROR_TASK["source"],
                     config.FACT_ERROR_TASK["table"],
                     lambda: tasks.update_fact_error(conn, audit_conn, eid, log, start_date, end_date)))
        return plan

    def exec(self, start_date, end_date) -> dict:
        """
        Run the whole flow for orders dated start_date..end_date (inclusive).
        Returns {'success': bool, 'execution_id': str, 'tasks': [task results]}.
        """
        log = self.logger
        self.task_results = []
        try:
            start = utils.parse_date(start_date)
            end = utils.parse_date(end_date)
            if start > end:
                raise ValueError(f"start_date {start} is after end_date {end}")
            db_config = utils.load_db_config(self.db_config_path, config.DB_CONFIG_SECTION)
        except (ValueError, FileNotFoundError) as exc:
            log.error("Run not started: %s", exc)
            return {"success": False, "execution_id": self.execution_id, "error": str(exc), "tasks": []}

        log.info("Run started for %s .. %s", start, end)
        conn = audit_conn = None
        run_registered = False
        try:
            conn = utils.get_connection(db_config, autocommit=False)        # ETL work
            audit_conn = utils.get_connection(db_config, autocommit=True)   # audit rows
            tasks.register_pipeline_run(audit_conn, self.execution_id, start, end)
            run_registered = True

            all_succeeded = True
            for name, source, target, run in self._task_plan(conn, audit_conn, start, end):
                if not all_succeeded:
                    # Prerequisite failed: do not run, just record the skip
                    tasks.log_skipped_task(audit_conn, self.execution_id, name, source, target)
                    log.warning("skipped because an earlier task failed", extra={"task": name})
                    self.task_results.append({"success": False, "task": name, "skipped": True})
                    continue
                result = run()
                self.task_results.append(result)
                all_succeeded = result.get("success") is True

            failed = [r["task"] for r in self.task_results if not r.get("success") and not r.get("skipped")]
            error_message = f"Failed task(s): {', '.join(failed)}" if failed else None
            tasks.finish_pipeline_run(audit_conn, self.execution_id,
                                      "SUCCESS" if all_succeeded else "FAILED", error_message)
            if all_succeeded:
                log.info("Run finished: SUCCESS")
            else:
                log.error("Run finished: FAILED (%s)", error_message)
            return {"success": all_succeeded, "execution_id": self.execution_id,
                    "error": error_message, "tasks": self.task_results}
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            log.error("Run aborted: %s", message)
            if run_registered:
                try:
                    tasks.finish_pipeline_run(audit_conn, self.execution_id, "FAILED", message)
                except Exception:
                    pass
            return {"success": False, "execution_id": self.execution_id, "error": message,
                    "tasks": self.task_results}
        finally:
            for connection in (conn, audit_conn):
                if connection is not None:
                    try:
                        connection.close()
                    except Exception:
                        pass
