"""Unit tests for the Pydantic staging models and validate_records()."""
from datetime import datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from pipeline_dimensional_data import config, validators


# --- every model accepts a valid record -----------------------------------------------
@pytest.mark.parametrize("table", sorted(validators.MODELS))
def test_valid_record_is_accepted(table, valid_records):
    validators.MODELS[table].model_validate(valid_records[table])


def test_every_staging_table_has_a_model():
    assert {cfg["table"] for cfg in config.STAGING_TABLES.values()} == set(validators.MODELS)


# --- data types (strict mode: no silent conversions) ---------------------------------
@pytest.mark.parametrize("table, column, bad_value", [
    ("staging_raw_OrderDetails", "Quantity", "12"),            # string instead of int
    ("staging_raw_OrderDetails", "UnitPrice", 14.0),           # float instead of Decimal
    ("staging_raw_Orders", "OrderDate", "1996-07-04"),         # string instead of datetime
    ("staging_raw_Products", "Discontinued", 0),               # int instead of bool
    ("staging_raw_Categories", "CategoryID", True),            # bool instead of int
    ("staging_raw_Territories", "TerritoryID", 1581),          # int instead of text
])
def test_wrong_data_type_is_rejected(table, column, bad_value, valid_records):
    record = {**valid_records[table], column: bad_value}
    with pytest.raises(ValidationError) as exc:
        validators.MODELS[table].model_validate(record)
    assert column in str(exc.value)


# --- non-null primary keys ------------------------------------------------------------
@pytest.mark.parametrize("table, key", [
    ("staging_raw_Categories", "CategoryID"), ("staging_raw_Customers", "CustomerID"),
    ("staging_raw_Employees", "EmployeeID"), ("staging_raw_OrderDetails", "OrderID"),
    ("staging_raw_OrderDetails", "ProductID"), ("staging_raw_Orders", "OrderID"),
    ("staging_raw_Products", "ProductID"), ("staging_raw_Region", "RegionID"),
    ("staging_raw_Shippers", "ShipperID"), ("staging_raw_Suppliers", "SupplierID"),
    ("staging_raw_Territories", "TerritoryID"),
])
def test_missing_primary_key_is_rejected(table, key, valid_records):
    record = {**valid_records[table], key: None}
    with pytest.raises(ValidationError):
        validators.MODELS[table].model_validate(record)
    record.pop(key)
    with pytest.raises(ValidationError):
        validators.MODELS[table].model_validate(record)


# --- domain constraints -------------------------------------------------------------------
@pytest.mark.parametrize("column, bad_value", [
    ("UnitPrice", Decimal("0")), ("UnitPrice", Decimal("-1.50")),
    ("Quantity", 0), ("Quantity", -3),
    ("Discount", Decimal("-0.01")), ("Discount", Decimal("1.01")),
])
def test_order_detail_out_of_range_values_are_rejected(column, bad_value, valid_records):
    record = {**valid_records["staging_raw_OrderDetails"], column: bad_value}
    with pytest.raises(ValidationError):
        validators.OrderDetailRecord.model_validate(record)


@pytest.mark.parametrize("discount", [Decimal("0"), Decimal("1"), Decimal("0.25")])
def test_discount_bounds_are_inclusive(discount, valid_records):
    validators.OrderDetailRecord.model_validate({**valid_records["staging_raw_OrderDetails"], "Discount": discount})


def test_negative_freight_and_stock_are_rejected(valid_records):
    with pytest.raises(ValidationError):
        validators.OrderRecord.model_validate({**valid_records["staging_raw_Orders"], "Freight": Decimal("-1")})
    with pytest.raises(ValidationError):
        validators.ProductRecord.model_validate({**valid_records["staging_raw_Products"], "UnitsInStock": -5})


def test_territory_id_keeps_leading_zeros_and_must_be_digits(valid_records):
    record = validators.TerritoryRecord.model_validate(valid_records["staging_raw_Territories"])
    assert record.TerritoryID == "01581"
    with pytest.raises(ValidationError):
        validators.TerritoryRecord.model_validate({**valid_records["staging_raw_Territories"], "TerritoryID": "15A"})


def test_empty_required_text_is_rejected(valid_records):
    with pytest.raises(ValidationError):
        validators.CustomerRecord.model_validate({**valid_records["staging_raw_Customers"], "CompanyName": ""})


# --- date ranges ----------------------------------------------------------------------------
def test_shipped_or_required_date_before_order_date_is_rejected(valid_records):
    base = valid_records["staging_raw_Orders"]
    for column in ("ShippedDate", "RequiredDate"):
        with pytest.raises(ValidationError, match=column):
            validators.OrderRecord.model_validate({**base, column: datetime(1996, 7, 1)})


@pytest.mark.parametrize("order_date", [datetime(1985, 1, 1), datetime(2999, 1, 1)])
def test_order_date_outside_valid_range_is_rejected(order_date, valid_records):
    record = {**valid_records["staging_raw_Orders"], "OrderDate": order_date,
              "RequiredDate": None, "ShippedDate": None}
    with pytest.raises(ValidationError, match="outside the valid range"):
        validators.OrderRecord.model_validate(record)


def test_order_without_shipped_date_is_valid(valid_records):
    validators.OrderRecord.model_validate({**valid_records["staging_raw_Orders"], "ShippedDate": None})


def test_order_with_missing_foreign_keys_is_valid(valid_records):
    """Missing natural keys are not a validation error: fact_error reports them."""
    record = {**valid_records["staging_raw_Orders"], "CustomerID": None, "EmployeeID": None,
              "ShipVia": None, "TerritoryID": None}
    validators.OrderRecord.model_validate(record)


def test_employee_hire_date_before_birth_and_self_manager_are_rejected(valid_records):
    base = valid_records["staging_raw_Employees"]
    with pytest.raises(ValidationError, match="HireDate"):
        validators.EmployeeRecord.model_validate({**base, "HireDate": datetime(1940, 1, 1)})
    with pytest.raises(ValidationError, match="report to themselves"):
        validators.EmployeeRecord.model_validate({**base, "ReportsTo": base["EmployeeID"]})


# --- validate_records: severity, quarantine, halt -------------------------------------------
def _rows(base, count):
    return [{**base, "staging_raw_id_sk": i + 1} for i in range(count)]


def test_clean_table_has_no_issues(valid_records):
    rows = _rows(valid_records["staging_raw_Region"], 1)
    result = validators.validate_records("staging_raw_Region", rows, ["RegionID"], "master")
    assert result.issues == [] and not result.halt and result.rows_read == 1


def test_empty_table_halts_the_batch():
    result = validators.validate_records("staging_raw_Region", [], ["RegionID"], "master")
    assert result.halt
    assert result.issues[0].severity == config.SEVERITY_CRITICAL


def test_bad_master_row_halts_and_is_not_quarantined(valid_records):
    rows = [valid_records["staging_raw_Customers"],
            {**valid_records["staging_raw_Customers"], "staging_raw_id_sk": 2, "CustomerID": "BAD ID!"}]
    result = validators.validate_records("staging_raw_Customers", rows, ["CustomerID"], "master")
    assert result.halt
    assert result.quarantine_ids == set()
    issue = result.issues[0]
    assert (issue.staging_raw_id_sk, issue.field_name, issue.action_taken) == (2, "CustomerID", "HALTED")


def test_bad_transactional_row_is_quarantined_not_halted(valid_records):
    good = valid_records["staging_raw_OrderDetails"]
    bad = {**good, "staging_raw_id_sk": 2, "ProductID": 12, "Quantity": 0, "Discount": Decimal("2")}
    result = validators.validate_records("staging_raw_OrderDetails", [good, bad], ["OrderID", "ProductID"],
                                         "transactional")
    assert not result.halt
    assert result.quarantine_ids == {2}
    assert {i.field_name for i in result.issues} == {"Quantity", "Discount"}   # field-level reasons
    assert all(i.record_key == "10248|12" and i.action_taken == "QUARANTINED" for i in result.issues)
    assert '"Quantity": 0' in result.issues[0].raw_record                     # raw row kept as JSON


def test_duplicate_primary_key_halts_even_for_transactional_data(valid_records):
    rows = _rows(valid_records["staging_raw_OrderDetails"], 2)    # same OrderID + ProductID twice
    result = validators.validate_records("staging_raw_OrderDetails", rows, ["OrderID", "ProductID"],
                                         "transactional")
    assert result.halt
    assert len([i for i in result.issues if "Duplicate primary key" in i.error_message]) == 2
