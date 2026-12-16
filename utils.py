"""
Flow-agnostic helper functions (DS 206 - Group Project 2, Group 6).

Nothing in this module knows about a specific pipeline: it reads config files
and SQL files, builds database connections, generates ids and parses dates.
"""
import configparser
import os
import re
import uuid
from datetime import date, datetime
from pathlib import Path

import pyodbc

# No ODBC connection pooling: a pooled connection can come back with the
# autocommit setting of its previous user, which would leave the audit rows of
# the autocommit "audit" connection uncommitted (and lock the ETL connection).
pyodbc.pooling = False

# Settings every config file must provide, and the environment variable that
# can override each one (e.g. when a container uses a different port).
DB_CONFIG_KEYS = {
    "driver": "DB_DRIVER",
    "server": "DB_SERVER",
    "port": "DB_PORT",
    "database": "DB_DATABASE",
    "username": "DB_USERNAME",
    "password": "DB_PASSWORD",
}
OPTIONAL_DB_CONFIG_KEYS = {
    "encrypt": "DB_ENCRYPT",
    "trust_server_certificate": "DB_TRUST_SERVER_CERTIFICATE",
}

# SQL identifiers that may be formatted into a query: letters, digits, underscore
_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def generate_execution_id() -> str:
    """Return a new unique id (UUID4) for one pipeline run."""
    return str(uuid.uuid4())


def load_db_config(config_path, section: str = "SQL_SERVER") -> dict:
    """
    Read the database settings from an INI file (sql_server_config.cfg).

    Environment variables (DB_SERVER, DB_PORT, ...) override the file.
    Raises FileNotFoundError if the file does not exist and ValueError if the
    section or a required setting is missing or empty.
    """
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"Config file not found: {path}")

    parser = configparser.ConfigParser(interpolation=None)  # a "%" in a password is not special
    parser.read(path, encoding="utf-8")
    if not parser.has_section(section):
        raise ValueError(f"Config file {path} has no [{section}] section")

    config = {}
    for key, env_var in {**DB_CONFIG_KEYS, **OPTIONAL_DB_CONFIG_KEYS}.items():
        value = os.environ.get(env_var) or parser.get(section, key, fallback="")
        config[key] = value.strip()

    missing = [key for key in DB_CONFIG_KEYS if not config[key]]
    if missing:
        raise ValueError(f"Missing database setting(s) in {path}: {', '.join(missing)}")
    return config


def build_connection_string(config: dict, database: str = None) -> str:
    """Build an ODBC connection string from a config dict (see load_db_config)."""
    parts = [
        f"DRIVER={{{config['driver']}}}",
        f"SERVER={config['server']},{config['port']}",
        f"DATABASE={database or config['database']}",
        f"UID={config['username']}",
        f"PWD={{{config['password']}}}",
    ]
    if config.get("encrypt"):
        parts.append(f"Encrypt={config['encrypt']}")
    if config.get("trust_server_certificate"):
        parts.append(f"TrustServerCertificate={config['trust_server_certificate']}")
    return ";".join(parts) + ";"


def get_connection(config: dict, autocommit: bool = False, timeout: int = 15):
    """Open a pyodbc connection. autocommit=False means the caller commits or rolls back."""
    connection = pyodbc.connect(build_connection_string(config), autocommit=autocommit, timeout=timeout)
    connection.autocommit = autocommit   # always set explicitly, never inherited
    return connection


def read_sql_file(path) -> str:
    """Return the text of a .sql file. Raises FileNotFoundError / ValueError (empty file)."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"SQL file not found: {path}")
    sql = path.read_text(encoding="utf-8")
    if not sql.strip():
        raise ValueError(f"SQL file is empty: {path}")
    return sql


def render_sql(sql: str, **identifiers) -> str:
    """
    Fill the {placeholders} of a parametrized SQL script with identifiers
    (database, schema and table names). Only plain identifiers are accepted,
    so nothing else can be injected into the script. Values such as dates are
    NOT formatted in: they are passed to cursor.execute() as ? parameters.
    """
    for name, value in identifiers.items():
        if value is None or not _IDENTIFIER_RE.match(str(value)):
            raise ValueError(f"Invalid SQL identifier for {{{name}}}: {value!r}")
    try:
        return sql.format(**identifiers)
    except KeyError as missing:
        raise ValueError(f"No value given for placeholder {missing} in the SQL script") from None


def parse_date(value) -> date:
    """Turn 'YYYY-MM-DD' (or a date) into a date. Raises ValueError otherwise."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not value:
        raise ValueError("A date is required (format YYYY-MM-DD)")
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").date()
    except ValueError:
        raise ValueError(f"Invalid date {value!r}: expected format YYYY-MM-DD") from None


def fetch_result_row(cursor) -> dict:
    """
    Return the first row of the first result set of the last execute() as a dict
    (e.g. the rows_read / rows_inserted ... summary of our scripts), then read
    through any remaining result sets so errors raised later in the batch
    are not silently skipped.
    """
    result = {}
    while cursor.description is None:
        if not cursor.nextset():
            return result
    columns = [column[0] for column in cursor.description]
    row = cursor.fetchone()
    if row is not None:
        result = dict(zip(columns, row))
    while cursor.nextset():
        pass
    return result
