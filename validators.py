"""
Post-staging data quality validation with Pydantic (DS 206 - Group Project 2, Group 6).

Runs right after the Excel data is loaded into the staging raw tables and
before any dimension or fact table is touched.

One strict Pydantic model per staging entity checks:
  - data types (strict mode: no silent conversions, e.g. "5" is not an int),
  - non-null primary keys,
  - valid date ranges (e.g. ShippedDate not before OrderDate),
  - domain rules (positive prices and quantities, Discount between 0 and 1, ...).
On top of that, validate_records() checks every table for duplicate primary
keys and for being empty.

Severity (see config.py):
  CRITICAL -> halt the batch: nothing downstream runs. Used for an empty
              table, duplicate primary keys, and any bad row in MASTER data
              (dropping a customer, say, would look like a deletion to the
              "with delete" dimensions).
  ERROR    -> quarantine the row: only that row is moved out of staging. Used
              for bad rows in TRANSACTIONAL data (Orders, OrderDetails).

Whether a natural key (CustomerID, ProductID, ...) matches a dimension row is
NOT checked here: lines with missing or unknown keys are routed to fact_error by
update_fact_error.sql. That is why the foreign keys of Orders are optional below.
"""
import json
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidationInfo, field_validator

from pipeline_dimensional_data import config


def _check_date_in_range(value: Optional[datetime], field_name: str) -> Optional[datetime]:
    """Dates must lie between config.MIN_VALID_DATE and today."""
    if value is not None and not (config.MIN_VALID_DATE <= value.date() <= date.today()):
        raise ValueError(
            f"{field_name} {value.date()} is outside the valid range "
            f"{config.MIN_VALID_DATE} to {date.today()}"
        )
    return value


class StagingRecord(BaseModel):
    """Base for all staging models: strict types, unknown columns ignored."""
    model_config = ConfigDict(strict=True, extra="ignore")


# --- Master data ----------------------------------------------------------------
class CategoryRecord(StagingRecord):
    CategoryID: int = Field(gt=0)
    CategoryName: str = Field(min_length=1, max_length=50)
    Description: Optional[str] = None


class CustomerRecord(StagingRecord):
    CustomerID: str = Field(min_length=1, max_length=10, pattern=r"^[A-Za-z0-9]+$")
    CompanyName: str = Field(min_length=1, max_length=100)
    ContactName: Optional[str] = Field(default=None, max_length=100)
    ContactTitle: Optional[str] = Field(default=None, max_length=100)
    Address: Optional[str] = Field(default=None, max_length=200)
    City: Optional[str] = Field(default=None, max_length=50)
    Region: Optional[str] = Field(default=None, max_length=50)
    PostalCode: Optional[str] = Field(default=None, max_length=20)
    Country: Optional[str] = Field(default=None, max_length=50)
    Phone: Optional[str] = Field(default=None, max_length=50)
    Fax: Optional[str] = Field(default=None, max_length=50)


class EmployeeRecord(StagingRecord):
    EmployeeID: int = Field(gt=0)
    LastName: str = Field(min_length=1, max_length=50)
    FirstName: str = Field(min_length=1, max_length=50)
    Title: Optional[str] = Field(default=None, max_length=100)
    TitleOfCourtesy: Optional[str] = Field(default=None, max_length=25)
    BirthDate: Optional[datetime] = None
    HireDate: Optional[datetime] = None
    Address: Optional[str] = Field(default=None, max_length=200)
    City: Optional[str] = Field(default=None, max_length=50)
    Region: Optional[str] = Field(default=None, max_length=50)
    PostalCode: Optional[str] = Field(default=None, max_length=20)
    Country: Optional[str] = Field(default=None, max_length=50)
    HomePhone: Optional[str] = Field(default=None, max_length=50)
    Extension: Optional[str] = Field(default=None, max_length=10)
    Notes: Optional[str] = None
    ReportsTo: Optional[int] = Field(default=None, gt=0)
    PhotoPath: Optional[str] = Field(default=None, max_length=255)

    @field_validator("BirthDate")
    @classmethod
    def birth_date_in_range(cls, value):
        if value is not None and not (date(1900, 1, 1) <= value.date() <= date.today()):
            raise ValueError(f"BirthDate {value.date()} is not a plausible birth date")
        return value

    @field_validator("HireDate")
    @classmethod
    def hire_date_after_birth(cls, value, info: ValidationInfo):
        birth = info.data.get("BirthDate")
        if value is not None and birth is not None and value <= birth:
            raise ValueError("HireDate must be after BirthDate")
        if value is not None and value.date() > date.today():
            raise ValueError(f"HireDate {value.date()} is in the future")
        return value

    @field_validator("ReportsTo")
    @classmethod
    def not_own_manager(cls, value, info: ValidationInfo):
        if value is not None and value == info.data.get("EmployeeID"):
            raise ValueError("An employee cannot report to themselves")
        return value


class ProductRecord(StagingRecord):
    ProductID: int = Field(gt=0)
    ProductName: str = Field(min_length=1, max_length=100)
    SupplierID: Optional[int] = Field(default=None, gt=0)
    CategoryID: Optional[int] = Field(default=None, gt=0)
    QuantityPerUnit: Optional[str] = Field(default=None, max_length=50)
    UnitPrice: Optional[Decimal] = Field(default=None, gt=0)
    UnitsInStock: Optional[int] = Field(default=None, ge=0)
    UnitsOnOrder: Optional[int] = Field(default=None, ge=0)
    ReorderLevel: Optional[int] = Field(default=None, ge=0)
    Discontinued: bool


class RegionRecord(StagingRecord):
    RegionID: int = Field(gt=0)
    RegionDescription: str = Field(min_length=1, max_length=50)
    RegionCategory: Optional[str] = Field(default=None, max_length=50)
    RegionImportance: Optional[str] = Field(default=None, max_length=50)


class ShipperRecord(StagingRecord):
    ShipperID: int = Field(gt=0)
    CompanyName: str = Field(min_length=1, max_length=100)
    Phone: Optional[str] = Field(default=None, max_length=50)


class SupplierRecord(StagingRecord):
    SupplierID: int = Field(gt=0)
    CompanyName: str = Field(min_length=1, max_length=100)
    ContactName: Optional[str] = Field(default=None, max_length=100)
    ContactTitle: Optional[str] = Field(default=None, max_length=100)
    Address: Optional[str] = Field(default=None, max_length=200)
    City: Optional[str] = Field(default=None, max_length=50)
    Region: Optional[str] = Field(default=None, max_length=50)
    PostalCode: Optional[str] = Field(default=None, max_length=20)
    Country: Optional[str] = Field(default=None, max_length=50)
    Phone: Optional[str] = Field(default=None, max_length=50)
    Fax: Optional[str] = Field(default=None, max_length=50)
    HomePage: Optional[str] = None


class TerritoryRecord(StagingRecord):
    # Text, not a number: the source uses leading zeros (e.g. '01581')
    TerritoryID: str = Field(min_length=1, max_length=20, pattern=r"^[0-9]+$")
    TerritoryDescription: str = Field(min_length=1, max_length=50)
    TerritoryCode: Optional[str] = Field(default=None, max_length=10)
    RegionID: int = Field(gt=0)


# --- Transactional data -------------------------------------------------------------
class OrderRecord(StagingRecord):
    OrderID: int = Field(gt=0)
    # Foreign natural keys may be missing: update_fact_error.sql reports those lines
    CustomerID: Optional[str] = Field(default=None, max_length=10)
    EmployeeID: Optional[int] = Field(default=None, gt=0)
    OrderDate: datetime
    RequiredDate: Optional[datetime] = None
    ShippedDate: Optional[datetime] = None
    ShipVia: Optional[int] = Field(default=None, gt=0)
    Freight: Optional[Decimal] = Field(default=None, ge=0)
    ShipName: Optional[str] = Field(default=None, max_length=100)
    ShipAddress: Optional[str] = Field(default=None, max_length=200)
    ShipCity: Optional[str] = Field(default=None, max_length=50)
    ShipRegion: Optional[str] = Field(default=None, max_length=50)
    ShipPostalCode: Optional[str] = Field(default=None, max_length=20)
    ShipCountry: Optional[str] = Field(default=None, max_length=50)
    TerritoryID: Optional[str] = Field(default=None, max_length=20, pattern=r"^[0-9]+$")

    @field_validator("OrderDate")
    @classmethod
    def order_date_in_range(cls, value):
        return _check_date_in_range(value, "OrderDate")

    @field_validator("RequiredDate", "ShippedDate")
    @classmethod
    def not_before_order_date(cls, value, info: ValidationInfo):
        order_date = info.data.get("OrderDate")
        if value is not None and order_date is not None and value < order_date:
            raise ValueError(f"{info.field_name} must not be before OrderDate")
        return value


class OrderDetailRecord(StagingRecord):
    OrderID: int = Field(gt=0)
    ProductID: int = Field(gt=0)
    UnitPrice: Decimal = Field(gt=0)
    Quantity: int = Field(gt=0)
    Discount: Decimal = Field(ge=0, le=1)


# Staging table -> model
MODELS = {
    "staging_raw_Categories": CategoryRecord,
    "staging_raw_Customers": CustomerRecord,
    "staging_raw_Employees": EmployeeRecord,
    "staging_raw_OrderDetails": OrderDetailRecord,
    "staging_raw_Orders": OrderRecord,
    "staging_raw_Products": ProductRecord,
    "staging_raw_Region": RegionRecord,
    "staging_raw_Shippers": ShipperRecord,
    "staging_raw_Suppliers": SupplierRecord,
    "staging_raw_Territories": TerritoryRecord,
}


# --- Validation of a whole staging table ------------------------------------------
@dataclass
class ValidationIssue:
    """One failed check: which row, which field, why, and what was done."""
    source_table: str
    staging_raw_id_sk: Optional[int]
    record_key: Optional[str]
    field_name: Optional[str]
    error_message: str
    severity: str
    action_taken: str
    raw_record: Optional[str] = None


@dataclass
class ValidationResult:
    source_table: str
    rows_read: int
    issues: list = field(default_factory=list)
    quarantine_ids: set = field(default_factory=set)   # staging_raw_id_sk of rows to quarantine

    @property
    def halt(self) -> bool:
        """True if any CRITICAL issue was found: the batch must stop."""
        return any(issue.severity == config.SEVERITY_CRITICAL for issue in self.issues)


def _record_key(row: dict, primary_key: list) -> str:
    return "|".join("NULL" if row.get(column) is None else str(row.get(column)) for column in primary_key)


def _raw_json(row: dict) -> str:
    return json.dumps(row, default=str, ensure_ascii=False)


def validate_records(staging_table: str, rows: list, primary_key: list, kind: str) -> ValidationResult:
    """
    Validate the rows of one staging table.

    rows: list of dicts with staging_raw_id_sk plus the source columns.
    kind: 'master' or 'transactional' (decides CRITICAL vs ERROR for bad rows).
    """
    model = MODELS[staging_table]
    result = ValidationResult(source_table=staging_table, rows_read=len(rows))
    row_severity = config.SEVERITY_CRITICAL if kind == "master" else config.SEVERITY_ERROR
    row_action = "HALTED" if row_severity == config.SEVERITY_CRITICAL else "QUARANTINED"

    if not rows:
        result.issues.append(ValidationIssue(
            staging_table, None, None, None, "Staging table is empty",
            config.SEVERITY_CRITICAL, "HALTED"))
        return result

    # 1. Each row against its Pydantic model (field-level reasons)
    for row in rows:
        try:
            model.model_validate(row)
        except ValidationError as exc:
            for error in exc.errors():
                field_name = ".".join(str(part) for part in error["loc"]) or None
                result.issues.append(ValidationIssue(
                    staging_table, row.get("staging_raw_id_sk"), _record_key(row, primary_key),
                    field_name, error["msg"], row_severity, row_action, _raw_json(row)))
            if row_severity == config.SEVERITY_ERROR:
                result.quarantine_ids.add(row.get("staging_raw_id_sk"))

    # 2. Duplicate primary keys (always CRITICAL: the source itself is inconsistent)
    seen = {}
    for row in rows:
        key = tuple(row.get(column) for column in primary_key)
        if None in key:
            continue  # already reported by the model as a missing key
        seen.setdefault(key, []).append(row)
    for key, duplicates in seen.items():
        if len(duplicates) > 1:
            for row in duplicates:
                result.issues.append(ValidationIssue(
                    staging_table, row.get("staging_raw_id_sk"), _record_key(row, primary_key),
                    ",".join(primary_key), f"Duplicate primary key ({len(duplicates)} rows share it)",
                    config.SEVERITY_CRITICAL, "HALTED", _raw_json(row)))
    return result
