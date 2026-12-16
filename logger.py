"""
Structured logger for the dimensional data pipeline (DS 206 - Group Project 2, Group 6).

Named logger.py (not logging.py) so it does not shadow Python's built-in
logging module. Every record carries the run's execution_id and is written to
logs/logs_dimensional_data_pipeline.txt and to the console, e.g.

2026-12-13 14:20:01 | INFO     | execution_id=6f1c... | update_dim_customers | rows_inserted=91 ...
"""
import logging
from pathlib import Path

LOGGER_NAME = "dimensional_data_pipeline"
LOG_DIR = Path(__file__).resolve().parent / "logs"
LOG_FILE = LOG_DIR / "logs_dimensional_data_pipeline.txt"
LOG_FORMAT = "%(asctime)s | %(levelname)-8s | execution_id=%(execution_id)s | %(task)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


class ExecutionIdFilter(logging.Filter):
    """Adds execution_id (and a default task name) to every log record."""

    def __init__(self, execution_id: str = "-"):
        super().__init__()
        self.execution_id = execution_id

    def filter(self, record: logging.LogRecord) -> bool:
        record.execution_id = self.execution_id
        if not hasattr(record, "task"):
            record.task = "pipeline"
        return True


def get_logger(execution_id: str = "-", log_file=LOG_FILE, console: bool = True) -> logging.Logger:
    """
    Return the pipeline logger, tagged with execution_id.

    Calling it again (e.g. for a new run) only updates the execution_id, so
    handlers are never added twice. Use extra={"task": "<task name>"} to tag a
    message with the task it belongs to.
    """
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    existing = [f for f in logger.filters if isinstance(f, ExecutionIdFilter)]
    if existing:
        existing[0].execution_id = execution_id
        return logger

    logger.addFilter(ExecutionIdFilter(execution_id))
    formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)

    log_file = Path(log_file)
    log_file.parent.mkdir(parents=True, exist_ok=True)
    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    if console:
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(formatter)
        logger.addHandler(console_handler)
    return logger
