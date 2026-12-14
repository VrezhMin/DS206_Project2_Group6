"""Unit tests for utils.py: file system and pyodbc are mocked, no database needed."""
import uuid
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

import pyodbc
import pytest

import utils

VALID_CONFIG = """
[SQL_SERVER]
driver = ODBC Driver 18 for SQL Server
server = localhost
port = 1433
database = ORDER_DDS
username = sa
password = secret_Pass1
encrypt = yes
trust_server_certificate = yes
"""


@pytest.fixture(autouse=True)
def no_db_env(monkeypatch):
    """Make sure DB_* environment variables of the machine do not leak into tests."""
    for env_var in list(utils.DB_CONFIG_KEYS.values()) + list(utils.OPTIONAL_DB_CONFIG_KEYS.values()):
        monkeypatch.delenv(env_var, raising=False)


# --- generate_execution_id ----------------------------------------------------------
def test_generate_execution_id_is_a_uuid4():
    value = utils.generate_execution_id()
    assert uuid.UUID(value).version == 4


def test_generate_execution_id_is_unique():
    assert len({utils.generate_execution_id() for _ in range(100)}) == 100


# --- load_db_config ---------------------------------------------------------------------
def test_load_db_config_reads_all_settings(tmp_path):
    cfg = tmp_path / "db.cfg"
    cfg.write_text(VALID_CONFIG)
    config = utils.load_db_config(cfg)
    assert config["server"] == "localhost"
    assert config["port"] == "1433"
    assert config["database"] == "ORDER_DDS"
    assert config["trust_server_certificate"] == "yes"


def test_load_db_config_environment_overrides_file(tmp_path, monkeypatch):
    cfg = tmp_path / "db.cfg"
    cfg.write_text(VALID_CONFIG)
    monkeypatch.setenv("DB_PORT", "1434")
    assert utils.load_db_config(cfg)["port"] == "1434"


def test_load_db_config_missing_file_raises_file_not_found():
    with patch("utils.Path.is_file", return_value=False):
        with pytest.raises(FileNotFoundError):
            utils.load_db_config("does_not_exist.cfg")


def test_load_db_config_empty_file_raises_value_error(tmp_path):
    cfg = tmp_path / "empty.cfg"
    cfg.write_text("")
    with pytest.raises(ValueError, match="no \\[SQL_SERVER\\] section"):
        utils.load_db_config(cfg)


def test_load_db_config_empty_values_raise_value_error(tmp_path):
    cfg = tmp_path / "db.cfg"
    cfg.write_text("[SQL_SERVER]\ndriver =\nserver =\nport =\ndatabase =\nusername =\npassword =\n")
    with pytest.raises(ValueError, match="Missing database setting"):
        utils.load_db_config(cfg)


# --- build_connection_string / get_connection ----------------------------------------
def _config():
    return {"driver": "ODBC Driver 18 for SQL Server", "server": "localhost", "port": "1433",
            "database": "ORDER_DDS", "username": "sa", "password": "p;w", "encrypt": "yes",
            "trust_server_certificate": "yes"}


def test_build_connection_string_contains_every_part():
    conn_str = utils.build_connection_string(_config())
    assert "DRIVER={ODBC Driver 18 for SQL Server}" in conn_str
    assert "SERVER=localhost,1433" in conn_str
    assert "DATABASE=ORDER_DDS" in conn_str
    assert "PWD={p;w}" in conn_str           # braces protect special characters
    assert "TrustServerCertificate=yes" in conn_str


def test_build_connection_string_database_override():
    assert "DATABASE=master" in utils.build_connection_string(_config(), database="master")


def test_get_connection_passes_connection_string_to_pyodbc():
    with patch("utils.pyodbc.connect") as connect:
        conn = utils.get_connection(_config(), autocommit=True)
    args, kwargs = connect.call_args
    assert "SERVER=localhost,1433" in args[0]
    assert kwargs["autocommit"] is True
    assert conn.autocommit is True          # set explicitly on the connection as well


def test_connection_pooling_is_disabled():
    assert utils.pyodbc.pooling is False


def test_get_connection_propagates_pyodbc_error():
    with patch("utils.pyodbc.connect", side_effect=pyodbc.Error("08001", "server not reachable")):
        with pytest.raises(pyodbc.Error):
            utils.get_connection(_config())


# --- read_sql_file --------------------------------------------------------------------
def test_read_sql_file_returns_content():
    with patch("utils.Path.is_file", return_value=True), \
         patch("utils.Path.read_text", return_value="SELECT 1;"):
        assert utils.read_sql_file("queries/x.sql") == "SELECT 1;"


def test_read_sql_file_missing_raises_file_not_found():
    with patch("utils.Path.is_file", return_value=False):
        with pytest.raises(FileNotFoundError):
            utils.read_sql_file("queries/missing.sql")


def test_read_sql_file_empty_raises_value_error():
    with patch("utils.Path.is_file", return_value=True), \
         patch("utils.Path.read_text", return_value="   \n"):
        with pytest.raises(ValueError, match="empty"):
            utils.read_sql_file("queries/empty.sql")


def test_every_query_file_reads_and_renders():
    queries = Path(__file__).resolve().parent.parent / "pipeline_dimensional_data" / "queries"
    files = sorted(queries.glob("*.sql"))
    assert len(files) == 10
    for path in files:
        sql = utils.render_sql(utils.read_sql_file(path), database_name="ORDER_DDS",
                               schema_name="dbo", table_name="SomeTable")
        assert "{" not in sql and "[ORDER_DDS].[dbo]" in sql


# --- render_sql ------------------------------------------------------------------------
def test_render_sql_fills_identifiers():
    sql = utils.render_sql("SELECT * FROM [{database_name}].[{schema_name}].[{table_name}];",
                           database_name="ORDER_DDS", schema_name="dbo", table_name="DimRegion")
    assert sql == "SELECT * FROM [ORDER_DDS].[dbo].[DimRegion];"


@pytest.mark.parametrize("bad_value", ["dbo]; DROP TABLE x;--", "two words", "", None, "1table"])
def test_render_sql_rejects_unsafe_or_null_identifiers(bad_value):
    with pytest.raises(ValueError):
        utils.render_sql("SELECT * FROM {table_name};", table_name=bad_value)


def test_render_sql_missing_placeholder_value_raises_value_error():
    with pytest.raises(ValueError, match="No value given"):
        utils.render_sql("SELECT * FROM {table_name};", schema_name="dbo")


# --- parse_date -------------------------------------------------------------------------
def test_parse_date_accepts_iso_string_date_and_datetime():
    assert utils.parse_date("1997-03-15") == date(1997, 3, 15)
    assert utils.parse_date(date(1997, 3, 15)) == date(1997, 3, 15)
    assert utils.parse_date(datetime(1997, 3, 15, 10, 30)) == date(1997, 3, 15)


@pytest.mark.parametrize("bad_value", ["15/03/1997", "1997-13-01", "abc", "", None])
def test_parse_date_rejects_invalid_or_null(bad_value):
    with pytest.raises(ValueError):
        utils.parse_date(bad_value)


# --- fetch_result_row ------------------------------------------------------------------
def test_fetch_result_row_returns_first_row_as_dict(cursor_factory):
    cursor = cursor_factory(["rows_read", "rows_inserted"], (5, 2))
    assert utils.fetch_result_row(cursor) == {"rows_read": 5, "rows_inserted": 2}


class _FakeCursor:
    """A cursor with several result sets: [(description, row), ...]."""

    def __init__(self, result_sets):
        self._sets = list(result_sets)
        self.description, self._row = self._sets.pop(0)

    def fetchone(self):
        return self._row

    def nextset(self):
        if not self._sets:
            return False
        self.description, self._row = self._sets.pop(0)
        return True


def test_fetch_result_row_skips_empty_result_sets():
    cursor = _FakeCursor([(None, None), ([("rows_read",)], (7,)), (None, None)])
    assert utils.fetch_result_row(cursor) == {"rows_read": 7}
    assert cursor._sets == []   # the remaining result sets were read too


def test_fetch_result_row_without_any_result_returns_empty_dict(cursor_factory):
    assert utils.fetch_result_row(cursor_factory()) == {}
