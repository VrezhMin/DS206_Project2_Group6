"""
Configuration of the dimensional data flow (DS 206 - Group Project 2, Group 6).

Everything the flow needs to know that is not code: file locations, the
database/schema names, which Excel sheet feeds which staging table, and the
ordered list of ETL tasks with their SQL scripts.
"""
from datetime import date
from pathlib import Path

# --- Locations ---------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
QUERIES_DIR = Path(__file__).resolve().parent / "queries"
DB_CONFIG_FILE = PROJECT_ROOT / "sql_server_config.cfg"
DB_CONFIG_SECTION = "SQL_SERVER"
SOURCE_FILE = PROJECT_ROOT / "data" / "raw_data_source.xlsx"

# --- Target database -----------------------------------------------------------
DATABASE_NAME = "ORDER_DDS"
SCHEMA_NAME = "dbo"
AUDIT_SCHEMA = "audit"

# --- Staging: Excel sheet -> staging raw table (columns in sheet order) --------
# Master data feeds the dimensions; transactional data feeds the fact table.
STAGING_TABLES = {
    "Categories": {
        "table": "staging_raw_Categories", "kind": "master",
        "primary_key": ["CategoryID"],
        "columns": ["CategoryID", "CategoryName", "Description"],
    },
    "Customers": {
        "table": "staging_raw_Customers", "kind": "master",
        "primary_key": ["CustomerID"],
        "columns": ["CustomerID", "CompanyName", "ContactName", "ContactTitle", "Address",
                    "City", "Region", "PostalCode", "Country", "Phone", "Fax"],
    },
    "Employees": {
        "table": "staging_raw_Employees", "kind": "master",
        "primary_key": ["EmployeeID"],
        "columns": ["EmployeeID", "LastName", "FirstName", "Title", "TitleOfCourtesy", "BirthDate",
                    "HireDate", "Address", "City", "Region", "PostalCode", "Country", "HomePhone",
                    "Extension", "Notes", "ReportsTo", "PhotoPath"],
    },
    "OrderDetails": {
        "table": "staging_raw_OrderDetails", "kind": "transactional",
        "primary_key": ["OrderID", "ProductID"],
        "columns": ["OrderID", "ProductID", "UnitPrice", "Quantity", "Discount"],
    },
    "Orders": {
        "table": "staging_raw_Orders", "kind": "transactional",
        "primary_key": ["OrderID"],
        "columns": ["OrderID", "CustomerID", "EmployeeID", "OrderDate", "RequiredDate", "ShippedDate",
                    "ShipVia", "Freight", "ShipName", "ShipAddress", "ShipCity", "ShipRegion",
                    "ShipPostalCode", "ShipCountry", "TerritoryID"],
    },
    "Products": {
        "table": "staging_raw_Products", "kind": "master",
        "primary_key": ["ProductID"],
        "columns": ["ProductID", "ProductName", "SupplierID", "CategoryID", "QuantityPerUnit",
                    "UnitPrice", "UnitsInStock", "UnitsOnOrder", "ReorderLevel", "Discontinued"],
    },
    "Region": {
        "table": "staging_raw_Region", "kind": "master",
        "primary_key": ["RegionID"],
        "columns": ["RegionID", "RegionDescription", "RegionCategory", "RegionImportance"],
    },
    "Shippers": {
        "table": "staging_raw_Shippers", "kind": "master",
        "primary_key": ["ShipperID"],
        "columns": ["ShipperID", "CompanyName", "Phone"],
    },
    "Suppliers": {
        "table": "staging_raw_Suppliers", "kind": "master",
        "primary_key": ["SupplierID"],
        "columns": ["SupplierID", "CompanyName", "ContactName", "ContactTitle", "Address", "City",
                    "Region", "PostalCode", "Country", "Phone", "Fax", "HomePage"],
    },
    "Territories": {
        "table": "staging_raw_Territories", "kind": "master",
        "primary_key": ["TerritoryID"],
        "columns": ["TerritoryID", "TerritoryDescription", "TerritoryCode", "RegionID"],
    },
}

# Decimal columns are rounded to the scale of their staging column
DECIMAL_SCALE = {"UnitPrice": 4, "Discount": 4, "Freight": 4}

# --- ETL tasks, in execution order --------------------------------------------
# Dimensions first (lookups for other dimensions come before the dimensions that
# reference them), then the fact table, then fact_error.
DIMENSION_TASKS = [
    {"name": "update_dim_categories",  "query": "update_dim_categories.sql",  "table": "DimCategories",  "source": "staging_raw_Categories",  "scd": "SCD1 with delete"},
    {"name": "update_dim_region",      "query": "update_dim_region.sql",      "table": "DimRegion",      "source": "staging_raw_Region",      "scd": "SCD1"},
    {"name": "update_dim_shippers",    "query": "update_dim_shippers.sql",    "table": "DimShippers",    "source": "staging_raw_Shippers",    "scd": "SCD1"},
    {"name": "update_dim_suppliers",   "query": "update_dim_suppliers.sql",   "table": "DimSuppliers",   "source": "staging_raw_Suppliers",   "scd": "SCD4"},
    {"name": "update_dim_territories", "query": "update_dim_territories.sql", "table": "DimTerritories", "source": "staging_raw_Territories", "scd": "SCD3 with delete"},
    {"name": "update_dim_employees",   "query": "update_dim_employees.sql",   "table": "DimEmployees",   "source": "staging_raw_Employees",   "scd": "SCD1 with delete"},
    {"name": "update_dim_customers",   "query": "update_dim_customers.sql",   "table": "DimCustomers",   "source": "staging_raw_Customers",   "scd": "SCD2"},
    {"name": "update_dim_products",    "query": "update_dim_products.sql",    "table": "DimProducts",    "source": "staging_raw_Products",    "scd": "SCD2"},
]
FACT_TASK = {"name": "update_fact", "query": "update_fact.sql", "table": "FactOrders",
             "source": "staging_raw_OrderDetails"}
FACT_ERROR_TASK = {"name": "update_fact_error", "query": "update_fact_error.sql", "table": "fact_error",
                   "source": "staging_raw_OrderDetails"}

# --- Data quality (Pydantic validation after staging ingestion) ----------------
# CRITICAL -> the whole batch is halted (nothing downstream runs)
# ERROR    -> only the bad row is quarantined (moved out of staging)
SEVERITY_CRITICAL = "CRITICAL"
SEVERITY_ERROR = "ERROR"
# Order dates must fall in this range (the source covers 1996-1998)
MIN_VALID_DATE = date(1990, 1, 1)
