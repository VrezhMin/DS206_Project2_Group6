"""
Command-line entry point (DS 206 - Group Project 2, Group 6).

Usage (from the repository root, with the Docker SQL Server running):
    python main.py --start_date=1996-07-01 --end_date=1998-05-31

Loads raw_data_source.xlsx into staging, validates it, updates all
dimensions and loads FactOrders / fact_error for orders dated
start_date..end_date (both inclusive). Exit code 0 = success, 1 = failure.
"""
import argparse
import sys

import utils
from pipeline_dimensional_data import config
from pipeline_dimensional_data.flow import DimensionalDataFlow


def _date_argument(value):
    try:
        return utils.parse_date(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Run the ORDER_DDS dimensional data pipeline.")
    parser.add_argument("--start_date", required=True, type=_date_argument,
                        help="first OrderDate to load into FactOrders (YYYY-MM-DD)")
    parser.add_argument("--end_date", required=True, type=_date_argument,
                        help="last OrderDate to load into FactOrders (YYYY-MM-DD)")
    parser.add_argument("--config", default=str(config.DB_CONFIG_FILE),
                        help="database config file (default: sql_server_config.cfg)")
    parser.add_argument("--source_file", default=str(config.SOURCE_FILE),
                        help="Excel source (default: data/raw_data_source.xlsx)")
    args = parser.parse_args(argv)
    if args.start_date > args.end_date:
        parser.error("--start_date must not be after --end_date")
    return args


def main(argv=None) -> int:
    args = parse_args(argv)
    flow = DimensionalDataFlow(db_config_path=args.config, source_file=args.source_file)
    result = flow.exec(args.start_date, args.end_date)

    print()
    print(f"execution_id: {result['execution_id']}")
    for task in result["tasks"]:
        if task.get("skipped"):
            state = "SKIPPED"
        else:
            state = "OK" if task["success"] else "FAILED"
        counts = ", ".join(f"{k.replace('rows_', '')}={task[k]}" for k in
                           ("rows_read", "rows_inserted", "rows_updated", "rows_deleted", "rows_quarantined")
                           if task.get(k))
        print(f"  {state:<8} {task['task']:<26} {counts}")
    print(f"Result: {'SUCCESS' if result['success'] else 'FAILED'}")
    if result.get("error"):
        print(f"Error: {result['error']}")
    return 0 if result["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
