"""
Shared pytest fixtures (DS 206 - Group Project 2, Group 6).

Unit tests use mocks only (no database, no real files outside tmp_path).
Integration tests (tests/test_integration.py) need the Docker SQL Server.
"""
import logging
from datetime import datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest


@pytest.fixture
def test_logger():
    """A logger that writes nowhere, so tests never touch logs/."""
    logger = logging.getLogger("tests.pipeline")
    logger.handlers = [logging.NullHandler()]
    logger.propagate = False
    return logger


@pytest.fixture
def execution_id():
    return "11111111-2222-3333-4444-555555555555"


def make_cursor(result_columns=None, result_row=None):
    """A mock pyodbc cursor whose first result set is one row (or nothing)."""
    cursor = MagicMock(name="cursor")
    if result_columns is None:
        cursor.description = None
        cursor.nextset.return_value = False
    else:
        cursor.description = [(column,) for column in result_columns]
        cursor.fetchone.return_value = result_row
        cursor.nextset.return_value = False
    cursor.rowcount = 0
    return cursor


@pytest.fixture
def cursor_factory():
    """make_cursor as a fixture: cursor_factory(columns, row)."""
    return make_cursor


@pytest.fixture
def mock_conn():
    """A mock pyodbc connection that hands out one shared mock cursor."""
    conn = MagicMock(name="conn")
    conn.cursor.return_value = make_cursor(
        ["rows_read", "rows_inserted", "rows_updated", "rows_deleted"], (10, 4, 3, 2))
    return conn


@pytest.fixture
def valid_records():
    """One valid record per staging entity, with the Python types pyodbc returns."""
    return {
        "staging_raw_Categories": {"staging_raw_id_sk": 1, "CategoryID": 1, "CategoryName": "Beverages",
                                   "Description": "Soft drinks"},
        "staging_raw_Customers": {"staging_raw_id_sk": 1, "CustomerID": "ALFKI", "CompanyName": "Alfreds Futterkiste",
                                  "City": "Berlin", "Country": "Germany"},
        "staging_raw_Employees": {"staging_raw_id_sk": 1, "EmployeeID": 1, "LastName": "Davolio", "FirstName": "Nancy",
                                  "BirthDate": datetime(1948, 12, 8), "HireDate": datetime(1992, 5, 1),
                                  "ReportsTo": 2},
        "staging_raw_OrderDetails": {"staging_raw_id_sk": 1, "OrderID": 10248, "ProductID": 11,
                                     "UnitPrice": Decimal("14.0000"), "Quantity": 12, "Discount": Decimal("0.0500")},
        "staging_raw_Orders": {"staging_raw_id_sk": 1, "OrderID": 10248, "CustomerID": "VINET", "EmployeeID": 5,
                               "OrderDate": datetime(1996, 7, 4), "RequiredDate": datetime(1996, 8, 1),
                               "ShippedDate": datetime(1996, 7, 16), "ShipVia": 3, "Freight": Decimal("32.3800"),
                               "TerritoryID": "01581"},
        "staging_raw_Products": {"staging_raw_id_sk": 1, "ProductID": 1, "ProductName": "Chai", "SupplierID": 1,
                                 "CategoryID": 1, "UnitPrice": Decimal("18.0000"), "UnitsInStock": 39,
                                 "UnitsOnOrder": 0, "ReorderLevel": 10, "Discontinued": False},
        "staging_raw_Region": {"staging_raw_id_sk": 1, "RegionID": 1, "RegionDescription": "Eastern",
                               "RegionCategory": "Gold", "RegionImportance": "High"},
        "staging_raw_Shippers": {"staging_raw_id_sk": 1, "ShipperID": 1, "CompanyName": "Speedy Express",
                                 "Phone": "(503) 555-9831"},
        "staging_raw_Suppliers": {"staging_raw_id_sk": 1, "SupplierID": 1, "CompanyName": "Exotic Liquids",
                                  "Country": "UK"},
        "staging_raw_Territories": {"staging_raw_id_sk": 1, "TerritoryID": "01581", "TerritoryDescription": "Westboro",
                                    "TerritoryCode": "WE", "RegionID": 1},
    }
