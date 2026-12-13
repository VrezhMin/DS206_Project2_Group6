/*
    DS 206 - Group Project 2 (Group 6)
    dimensional_db_table_creation.sql

    Creates every dimensional object in ORDER_DDS:
      - Dim_SOR (one row per staging raw table)
      - one SEQUENCE per dimension (durable surrogate keys)
      - the 8 dimensions of Table 3 for Group 6
      - FactOrders (snapshot fact) and fact_error
      - the audit schema: audit.pipeline_runs, audit.task_logs,
        audit.data_quality_errors

    Group 6 design (Table 3):
      DimCategories   SCD1 with delete
      DimCustomers    SCD2
      DimEmployees    SCD1 with delete
      DimProducts     SCD2
      DimRegion       SCD1
      DimShippers     SCD1
      DimSuppliers    SCD4  (current table DimSuppliers + DimSuppliers_History)
      DimTerritories  SCD3 with delete (one attribute: TerritoryDescription,
                      current and prior value, plus the prior value's ValidTo)
      FactOrders      SNAPSHOT (one row per order line: OrderID + ProductID)

    Key naming follows the lectures (Lecture 9 SCD templates) and the
    Midterm 2 answer key:
      <entity>_id_sk_table    surrogate key of one row version (SCD2, SCD4 history)
      <entity>_id_sk_durable  durable key: the same for every version of an entity
      <entity>_id_nk          natural key from the source system
      SOR_SK                  foreign key to Dim_SOR
      staging_raw_id_nk       the staging_raw_id_sk of the row the data came from
    Table keys use IDENTITY; durable keys come from a SEQUENCE.

    Audit columns (Lecture 11, Audit Column Standard):
      DI_Job_ID (= pipeline execution_id), DI_Create_Date, DI_Modified_Date

    Every CREATE is wrapped in an existence check, so the script can run
    again on container restart without losing data.
*/
USE ORDER_DDS;
GO
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

/* =========================================================================
   1. Dim_SOR: the systems of record (one row per staging raw table)
   ========================================================================= */
IF OBJECT_ID('dbo.Dim_SOR', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.Dim_SOR (
        SOR_SK                 INT IDENTITY(1, 1) NOT NULL,
        SOR_Name               NVARCHAR(100) NOT NULL,   -- source system
        source_table_name      NVARCHAR(128) NOT NULL,   -- table name in the source (Table 1)
        staging_raw_table_name NVARCHAR(128) NOT NULL,   -- staging raw table it is loaded into
        DI_Create_Date         DATETIME      NOT NULL CONSTRAINT DF_Dim_SOR_DI_Create_Date DEFAULT GETDATE(),
        CONSTRAINT PK_Dim_SOR PRIMARY KEY (SOR_SK),
        CONSTRAINT UQ_Dim_SOR_staging_raw_table_name UNIQUE (staging_raw_table_name)
    );
END;
GO

-- Static seed: one SOR row per staging raw table (only inserts missing rows)
INSERT INTO dbo.Dim_SOR (SOR_Name, source_table_name, staging_raw_table_name)
SELECT v.SOR_Name, v.source_table_name, v.staging_raw_table_name
FROM (VALUES
        (N'raw_data_source.xlsx', N'Categories',    N'staging_raw_Categories'),
        (N'raw_data_source.xlsx', N'Customers',     N'staging_raw_Customers'),
        (N'raw_data_source.xlsx', N'Employees',     N'staging_raw_Employees'),
        (N'raw_data_source.xlsx', N'Order Details', N'staging_raw_OrderDetails'),
        (N'raw_data_source.xlsx', N'Orders',        N'staging_raw_Orders'),
        (N'raw_data_source.xlsx', N'Products',      N'staging_raw_Products'),
        (N'raw_data_source.xlsx', N'Region',        N'staging_raw_Region'),
        (N'raw_data_source.xlsx', N'Shippers',      N'staging_raw_Shippers'),
        (N'raw_data_source.xlsx', N'Suppliers',     N'staging_raw_Suppliers'),
        (N'raw_data_source.xlsx', N'Territories',   N'staging_raw_Territories')
     ) AS v (SOR_Name, source_table_name, staging_raw_table_name)
WHERE NOT EXISTS (
    SELECT 1 FROM dbo.Dim_SOR AS d
    WHERE d.staging_raw_table_name = v.staging_raw_table_name
);
GO

/* =========================================================================
   2. Sequences for the durable surrogate keys (one per dimension)
   ========================================================================= */
IF OBJECT_ID('dbo.category_id_sk_durable_seq', 'SO') IS NULL
    CREATE SEQUENCE dbo.category_id_sk_durable_seq AS INT START WITH 1 INCREMENT BY 1;
GO
IF OBJECT_ID('dbo.customer_id_sk_durable_seq', 'SO') IS NULL
    CREATE SEQUENCE dbo.customer_id_sk_durable_seq AS INT START WITH 1 INCREMENT BY 1;
GO
IF OBJECT_ID('dbo.employee_id_sk_durable_seq', 'SO') IS NULL
    CREATE SEQUENCE dbo.employee_id_sk_durable_seq AS INT START WITH 1 INCREMENT BY 1;
GO
IF OBJECT_ID('dbo.product_id_sk_durable_seq', 'SO') IS NULL
    CREATE SEQUENCE dbo.product_id_sk_durable_seq AS INT START WITH 1 INCREMENT BY 1;
GO
IF OBJECT_ID('dbo.region_id_sk_durable_seq', 'SO') IS NULL
    CREATE SEQUENCE dbo.region_id_sk_durable_seq AS INT START WITH 1 INCREMENT BY 1;
GO
IF OBJECT_ID('dbo.shipper_id_sk_durable_seq', 'SO') IS NULL
    CREATE SEQUENCE dbo.shipper_id_sk_durable_seq AS INT START WITH 1 INCREMENT BY 1;
GO
IF OBJECT_ID('dbo.supplier_id_sk_durable_seq', 'SO') IS NULL
    CREATE SEQUENCE dbo.supplier_id_sk_durable_seq AS INT START WITH 1 INCREMENT BY 1;
GO
IF OBJECT_ID('dbo.territory_id_sk_durable_seq', 'SO') IS NULL
    CREATE SEQUENCE dbo.territory_id_sk_durable_seq AS INT START WITH 1 INCREMENT BY 1;
GO

/* =========================================================================
   3. Dimensions
   ========================================================================= */

-- DimCategories: SCD1 with delete ------------------------------------------
-- Changes overwrite the row; categories removed from the source are deleted.
IF OBJECT_ID('dbo.DimCategories', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.DimCategories (
        category_id_sk_durable INT NOT NULL
            CONSTRAINT DF_DimCategories_category_id_sk_durable DEFAULT (NEXT VALUE FOR dbo.category_id_sk_durable_seq),
        category_id_nk         INT              NOT NULL,
        SOR_SK                 INT              NOT NULL,
        staging_raw_id_nk      INT              NOT NULL,
        CategoryName           NVARCHAR(50)     NULL,
        Description            NVARCHAR(MAX)    NULL,
        DI_Job_ID              UNIQUEIDENTIFIER NULL,
        DI_Create_Date         DATETIME         NOT NULL CONSTRAINT DF_DimCategories_DI_Create_Date DEFAULT GETDATE(),
        DI_Modified_Date       DATETIME         NOT NULL CONSTRAINT DF_DimCategories_DI_Modified_Date DEFAULT GETDATE(),
        CONSTRAINT PK_DimCategories PRIMARY KEY (category_id_sk_durable),
        CONSTRAINT UQ_DimCategories_category_id_nk UNIQUE (category_id_nk),
        CONSTRAINT FK_DimCategories_Dim_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
    );
END;
GO

-- DimCustomers: SCD2 --------------------------------------------------------
-- A change closes the current row (ValidTo, IsCurrent = 0) and adds a new row
-- with a new customer_id_sk_table but the same customer_id_sk_durable.
IF OBJECT_ID('dbo.DimCustomers', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.DimCustomers (
        customer_id_sk_table   INT IDENTITY(1, 1) NOT NULL,
        customer_id_sk_durable INT              NOT NULL,   -- NEXT VALUE FOR dbo.customer_id_sk_durable_seq on a new customer
        customer_id_nk         NVARCHAR(10)     NOT NULL,
        SOR_SK                 INT              NOT NULL,
        staging_raw_id_nk      INT              NOT NULL,
        CompanyName            NVARCHAR(100)    NULL,
        ContactName            NVARCHAR(100)    NULL,
        ContactTitle           NVARCHAR(100)    NULL,
        Address                NVARCHAR(200)    NULL,
        City                   NVARCHAR(50)     NULL,
        Region                 NVARCHAR(50)     NULL,
        PostalCode             NVARCHAR(20)     NULL,
        Country                NVARCHAR(50)     NULL,
        Phone                  NVARCHAR(50)     NULL,
        Fax                    NVARCHAR(50)     NULL,
        ValidFrom              DATETIME         NOT NULL,
        ValidTo                DATETIME         NULL,       -- NULL = still valid
        IsCurrent              BIT              NOT NULL CONSTRAINT DF_DimCustomers_IsCurrent DEFAULT 1,
        DI_Job_ID              UNIQUEIDENTIFIER NULL,
        DI_Create_Date         DATETIME         NOT NULL CONSTRAINT DF_DimCustomers_DI_Create_Date DEFAULT GETDATE(),
        DI_Modified_Date       DATETIME         NOT NULL CONSTRAINT DF_DimCustomers_DI_Modified_Date DEFAULT GETDATE(),
        CONSTRAINT PK_DimCustomers PRIMARY KEY (customer_id_sk_table),
        CONSTRAINT FK_DimCustomers_Dim_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
    );
END;
GO
-- At most one current row per customer
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_DimCustomers_current_nk' AND object_id = OBJECT_ID('dbo.DimCustomers'))
    CREATE UNIQUE INDEX UX_DimCustomers_current_nk ON dbo.DimCustomers (customer_id_nk) WHERE IsCurrent = 1;
GO

-- DimEmployees: SCD1 with delete -------------------------------------------
IF OBJECT_ID('dbo.DimEmployees', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.DimEmployees (
        employee_id_sk_durable INT NOT NULL
            CONSTRAINT DF_DimEmployees_employee_id_sk_durable DEFAULT (NEXT VALUE FOR dbo.employee_id_sk_durable_seq),
        employee_id_nk         INT              NOT NULL,
        SOR_SK                 INT              NOT NULL,
        staging_raw_id_nk      INT              NOT NULL,
        LastName               NVARCHAR(50)     NULL,
        FirstName              NVARCHAR(50)     NULL,
        Title                  NVARCHAR(100)    NULL,
        TitleOfCourtesy        NVARCHAR(25)     NULL,
        BirthDate              DATETIME         NULL,
        HireDate               DATETIME         NULL,
        Address                NVARCHAR(200)    NULL,
        City                   NVARCHAR(50)     NULL,
        Region                 NVARCHAR(50)     NULL,
        PostalCode             NVARCHAR(20)     NULL,
        Country                NVARCHAR(50)     NULL,
        HomePhone              NVARCHAR(50)     NULL,
        Extension              NVARCHAR(10)     NULL,
        Notes                  NVARCHAR(MAX)    NULL,
        reports_to_id_nk       INT              NULL,       -- natural key of the manager (Employees.ReportsTo)
        PhotoPath              NVARCHAR(255)    NULL,
        DI_Job_ID              UNIQUEIDENTIFIER NULL,
        DI_Create_Date         DATETIME         NOT NULL CONSTRAINT DF_DimEmployees_DI_Create_Date DEFAULT GETDATE(),
        DI_Modified_Date       DATETIME         NOT NULL CONSTRAINT DF_DimEmployees_DI_Modified_Date DEFAULT GETDATE(),
        CONSTRAINT PK_DimEmployees PRIMARY KEY (employee_id_sk_durable),
        CONSTRAINT UQ_DimEmployees_employee_id_nk UNIQUE (employee_id_nk),
        CONSTRAINT FK_DimEmployees_Dim_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
    );
END;
GO

-- DimProducts: SCD2 ---------------------------------------------------------
IF OBJECT_ID('dbo.DimProducts', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.DimProducts (
        product_id_sk_table    INT IDENTITY(1, 1) NOT NULL,
        product_id_sk_durable  INT              NOT NULL,   -- NEXT VALUE FOR dbo.product_id_sk_durable_seq on a new product
        product_id_nk          INT              NOT NULL,
        SOR_SK                 INT              NOT NULL,
        staging_raw_id_nk      INT              NOT NULL,
        ProductName            NVARCHAR(100)    NULL,
        supplier_id_nk         INT              NULL,       -- natural key of DimSuppliers
        category_id_nk         INT              NULL,       -- natural key of DimCategories
        QuantityPerUnit        NVARCHAR(50)     NULL,
        UnitPrice              DECIMAL(19, 4)   NULL,
        UnitsInStock           INT              NULL,
        UnitsOnOrder           INT              NULL,
        ReorderLevel           INT              NULL,
        Discontinued           BIT              NULL,
        ValidFrom              DATETIME         NOT NULL,
        ValidTo                DATETIME         NULL,       -- NULL = still valid
        IsCurrent              BIT              NOT NULL CONSTRAINT DF_DimProducts_IsCurrent DEFAULT 1,
        DI_Job_ID              UNIQUEIDENTIFIER NULL,
        DI_Create_Date         DATETIME         NOT NULL CONSTRAINT DF_DimProducts_DI_Create_Date DEFAULT GETDATE(),
        DI_Modified_Date       DATETIME         NOT NULL CONSTRAINT DF_DimProducts_DI_Modified_Date DEFAULT GETDATE(),
        CONSTRAINT PK_DimProducts PRIMARY KEY (product_id_sk_table),
        CONSTRAINT FK_DimProducts_Dim_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
    );
END;
GO
-- At most one current row per product
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_DimProducts_current_nk' AND object_id = OBJECT_ID('dbo.DimProducts'))
    CREATE UNIQUE INDEX UX_DimProducts_current_nk ON dbo.DimProducts (product_id_nk) WHERE IsCurrent = 1;
GO

-- DimRegion: SCD1 -----------------------------------------------------------
IF OBJECT_ID('dbo.DimRegion', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.DimRegion (
        region_id_sk_durable   INT NOT NULL
            CONSTRAINT DF_DimRegion_region_id_sk_durable DEFAULT (NEXT VALUE FOR dbo.region_id_sk_durable_seq),
        region_id_nk           INT              NOT NULL,
        SOR_SK                 INT              NOT NULL,
        staging_raw_id_nk      INT              NOT NULL,
        RegionDescription      NVARCHAR(50)     NULL,
        RegionCategory         NVARCHAR(50)     NULL,
        RegionImportance       NVARCHAR(50)     NULL,
        DI_Job_ID              UNIQUEIDENTIFIER NULL,
        DI_Create_Date         DATETIME         NOT NULL CONSTRAINT DF_DimRegion_DI_Create_Date DEFAULT GETDATE(),
        DI_Modified_Date       DATETIME         NOT NULL CONSTRAINT DF_DimRegion_DI_Modified_Date DEFAULT GETDATE(),
        CONSTRAINT PK_DimRegion PRIMARY KEY (region_id_sk_durable),
        CONSTRAINT UQ_DimRegion_region_id_nk UNIQUE (region_id_nk),
        CONSTRAINT FK_DimRegion_Dim_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
    );
END;
GO

-- DimShippers: SCD1 ---------------------------------------------------------
IF OBJECT_ID('dbo.DimShippers', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.DimShippers (
        shipper_id_sk_durable  INT NOT NULL
            CONSTRAINT DF_DimShippers_shipper_id_sk_durable DEFAULT (NEXT VALUE FOR dbo.shipper_id_sk_durable_seq),
        shipper_id_nk          INT              NOT NULL,
        SOR_SK                 INT              NOT NULL,
        staging_raw_id_nk      INT              NOT NULL,
        CompanyName            NVARCHAR(100)    NULL,
        Phone                  NVARCHAR(50)     NULL,
        DI_Job_ID              UNIQUEIDENTIFIER NULL,
        DI_Create_Date         DATETIME         NOT NULL CONSTRAINT DF_DimShippers_DI_Create_Date DEFAULT GETDATE(),
        DI_Modified_Date       DATETIME         NOT NULL CONSTRAINT DF_DimShippers_DI_Modified_Date DEFAULT GETDATE(),
        CONSTRAINT PK_DimShippers PRIMARY KEY (shipper_id_sk_durable),
        CONSTRAINT UQ_DimShippers_shipper_id_nk UNIQUE (shipper_id_nk),
        CONSTRAINT FK_DimShippers_Dim_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
    );
END;
GO

-- DimSuppliers: SCD4 (current table) ----------------------------------------
-- Holds only the current version of each supplier. When a supplier changes,
-- the old version is copied to DimSuppliers_History. When a supplier is
-- removed from the source, it is deleted here and kept in the history table.
IF OBJECT_ID('dbo.DimSuppliers', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.DimSuppliers (
        supplier_id_sk_durable INT NOT NULL
            CONSTRAINT DF_DimSuppliers_supplier_id_sk_durable DEFAULT (NEXT VALUE FOR dbo.supplier_id_sk_durable_seq),
        supplier_id_nk         INT              NOT NULL,
        SOR_SK                 INT              NOT NULL,
        staging_raw_id_nk      INT              NOT NULL,
        CompanyName            NVARCHAR(100)    NULL,
        ContactName            NVARCHAR(100)    NULL,
        ContactTitle           NVARCHAR(100)    NULL,
        Address                NVARCHAR(200)    NULL,
        City                   NVARCHAR(50)     NULL,
        Region                 NVARCHAR(50)     NULL,
        PostalCode             NVARCHAR(20)     NULL,
        Country                NVARCHAR(50)     NULL,
        Phone                  NVARCHAR(50)     NULL,
        Fax                    NVARCHAR(50)     NULL,
        HomePage               NVARCHAR(MAX)    NULL,
        ValidFrom              DATETIME         NOT NULL,
        DI_Job_ID              UNIQUEIDENTIFIER NULL,
        DI_Create_Date         DATETIME         NOT NULL CONSTRAINT DF_DimSuppliers_DI_Create_Date DEFAULT GETDATE(),
        DI_Modified_Date       DATETIME         NOT NULL CONSTRAINT DF_DimSuppliers_DI_Modified_Date DEFAULT GETDATE(),
        CONSTRAINT PK_DimSuppliers PRIMARY KEY (supplier_id_sk_durable),
        CONSTRAINT UQ_DimSuppliers_supplier_id_nk UNIQUE (supplier_id_nk),
        CONSTRAINT FK_DimSuppliers_Dim_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
    );
END;
GO

-- DimSuppliers_History: SCD4 (history table) --------------------------------
-- One row per past version. supplier_id_sk_durable links each version to the
-- supplier. It has no FOREIGN KEY to DimSuppliers on purpose: the history of a
-- deleted supplier must stay after the supplier leaves the current table.
IF OBJECT_ID('dbo.DimSuppliers_History', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.DimSuppliers_History (
        supplier_id_sk_table   INT IDENTITY(1, 1) NOT NULL,
        supplier_id_sk_durable INT              NOT NULL,
        supplier_id_nk         INT              NOT NULL,
        SOR_SK                 INT              NOT NULL,
        staging_raw_id_nk      INT              NOT NULL,
        CompanyName            NVARCHAR(100)    NULL,
        ContactName            NVARCHAR(100)    NULL,
        ContactTitle           NVARCHAR(100)    NULL,
        Address                NVARCHAR(200)    NULL,
        City                   NVARCHAR(50)     NULL,
        Region                 NVARCHAR(50)     NULL,
        PostalCode             NVARCHAR(20)     NULL,
        Country                NVARCHAR(50)     NULL,
        Phone                  NVARCHAR(50)     NULL,
        Fax                    NVARCHAR(50)     NULL,
        HomePage               NVARCHAR(MAX)    NULL,
        ValidFrom              DATETIME         NOT NULL,
        ValidTo                DATETIME         NOT NULL,
        DI_Job_ID              UNIQUEIDENTIFIER NULL,
        DI_Create_Date         DATETIME         NOT NULL CONSTRAINT DF_DimSuppliers_History_DI_Create_Date DEFAULT GETDATE(),
        DI_Modified_Date       DATETIME         NOT NULL CONSTRAINT DF_DimSuppliers_History_DI_Modified_Date DEFAULT GETDATE(),
        CONSTRAINT PK_DimSuppliers_History PRIMARY KEY (supplier_id_sk_table),
        CONSTRAINT FK_DimSuppliers_History_Dim_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
    );
END;
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_DimSuppliers_History_sk_durable' AND object_id = OBJECT_ID('dbo.DimSuppliers_History'))
    CREATE INDEX IX_DimSuppliers_History_sk_durable ON dbo.DimSuppliers_History (supplier_id_sk_durable);
GO

-- DimTerritories: SCD3 with delete -------------------------------------------
-- Tracked attribute: TerritoryDescription (current + prior value, and the date
-- the prior value stopped being valid). Other columns are overwritten (SCD1).
-- Territories removed from the source are deleted.
IF OBJECT_ID('dbo.DimTerritories', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.DimTerritories (
        territory_id_sk_durable            INT NOT NULL
            CONSTRAINT DF_DimTerritories_territory_id_sk_durable DEFAULT (NEXT VALUE FOR dbo.territory_id_sk_durable_seq),
        territory_id_nk                    NVARCHAR(20)     NOT NULL,
        SOR_SK                             INT              NOT NULL,
        staging_raw_id_nk                  INT              NOT NULL,
        TerritoryDescription               NVARCHAR(50)     NULL,   -- current value
        TerritoryDescription_Prev1         NVARCHAR(50)     NULL,   -- prior value
        TerritoryDescription_Prev1_ValidTo DATETIME         NULL,   -- when the prior value stopped being valid
        TerritoryCode                      NVARCHAR(10)     NULL,
        region_id_nk                       INT              NULL,   -- natural key of DimRegion
        DI_Job_ID                          UNIQUEIDENTIFIER NULL,
        DI_Create_Date                     DATETIME         NOT NULL CONSTRAINT DF_DimTerritories_DI_Create_Date DEFAULT GETDATE(),
        DI_Modified_Date                   DATETIME         NOT NULL CONSTRAINT DF_DimTerritories_DI_Modified_Date DEFAULT GETDATE(),
        CONSTRAINT PK_DimTerritories PRIMARY KEY (territory_id_sk_durable),
        CONSTRAINT UQ_DimTerritories_territory_id_nk UNIQUE (territory_id_nk),
        CONSTRAINT FK_DimTerritories_Dim_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
    );
END;
GO

/* =========================================================================
   4. FactOrders: snapshot fact, grain = one order line (OrderID + ProductID)
   ========================================================================= */
-- Links to SCD2 dimensions use the table key (the row version current when
-- the line was loaded, "as was"); links to SCD1/SCD3 dimensions use the
-- durable key. Employees and territories are "with delete" dimensions, so
-- their foreign keys are NULL-able with ON DELETE SET NULL: deleting a member
-- never fails, and the next fact load re-links the line.
IF OBJECT_ID('dbo.FactOrders', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.FactOrders (
        fact_order_sk           INT IDENTITY(1, 1) NOT NULL,
        order_id_nk             INT              NOT NULL,   -- degenerate dimension
        product_id_nk           INT              NOT NULL,
        customer_id_sk_table    INT              NOT NULL,
        employee_id_sk_durable  INT              NULL,
        product_id_sk_table     INT              NOT NULL,
        shipper_id_sk_durable   INT              NOT NULL,
        territory_id_sk_durable INT              NULL,
        OrderDate               DATE             NOT NULL,
        RequiredDate            DATE             NULL,
        ShippedDate             DATE             NULL,       -- NULL = not shipped yet
        UnitPrice               DECIMAL(19, 4)   NOT NULL,
        Quantity                INT              NOT NULL,
        Discount                DECIMAL(5, 4)    NOT NULL,
        SalesAmount             AS (CAST(UnitPrice * Quantity * (1 - Discount) AS DECIMAL(19, 4))),
        Freight                 DECIMAL(19, 4)   NULL,       -- order-level value, repeated on every line of the order
        ShipName                NVARCHAR(100)    NULL,
        ShipAddress             NVARCHAR(200)    NULL,
        ShipCity                NVARCHAR(50)     NULL,
        ShipRegion              NVARCHAR(50)     NULL,
        ShipPostalCode          NVARCHAR(20)     NULL,
        ShipCountry             NVARCHAR(50)     NULL,
        SOR_SK                  INT              NOT NULL,   -- SOR of the order line (staging_raw_OrderDetails)
        staging_raw_id_sk       INT              NOT NULL,   -- staging_raw_OrderDetails row
        DI_Job_ID               UNIQUEIDENTIFIER NULL,
        DI_Create_Date          DATETIME         NOT NULL CONSTRAINT DF_FactOrders_DI_Create_Date DEFAULT GETDATE(),
        DI_Modified_Date        DATETIME         NOT NULL CONSTRAINT DF_FactOrders_DI_Modified_Date DEFAULT GETDATE(),
        CONSTRAINT PK_FactOrders PRIMARY KEY (fact_order_sk),
        CONSTRAINT UQ_FactOrders_order_line UNIQUE (order_id_nk, product_id_nk),
        CONSTRAINT FK_FactOrders_DimCustomers FOREIGN KEY (customer_id_sk_table)
            REFERENCES dbo.DimCustomers (customer_id_sk_table),
        CONSTRAINT FK_FactOrders_DimEmployees FOREIGN KEY (employee_id_sk_durable)
            REFERENCES dbo.DimEmployees (employee_id_sk_durable) ON DELETE SET NULL,
        CONSTRAINT FK_FactOrders_DimProducts FOREIGN KEY (product_id_sk_table)
            REFERENCES dbo.DimProducts (product_id_sk_table),
        CONSTRAINT FK_FactOrders_DimShippers FOREIGN KEY (shipper_id_sk_durable)
            REFERENCES dbo.DimShippers (shipper_id_sk_durable),
        CONSTRAINT FK_FactOrders_DimTerritories FOREIGN KEY (territory_id_sk_durable)
            REFERENCES dbo.DimTerritories (territory_id_sk_durable) ON DELETE SET NULL,
        CONSTRAINT FK_FactOrders_Dim_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK),
        CONSTRAINT CK_FactOrders_Quantity CHECK (Quantity > 0),
        CONSTRAINT CK_FactOrders_UnitPrice CHECK (UnitPrice >= 0),
        CONSTRAINT CK_FactOrders_Discount CHECK (Discount BETWEEN 0 AND 1)
    );
END;
GO

/* =========================================================================
   5. fact_error: order lines that could not enter FactOrders because a
      natural key is missing or does not match any dimension row
   ========================================================================= */
IF OBJECT_ID('dbo.fact_error', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.fact_error (
        fact_error_sk          INT IDENTITY(1, 1) NOT NULL,
        order_id_nk            INT              NULL,
        product_id_nk          INT              NULL,
        customer_id_nk         NVARCHAR(10)     NULL,
        employee_id_nk         INT              NULL,
        shipper_id_nk          INT              NULL,
        territory_id_nk        NVARCHAR(20)     NULL,
        OrderDate              DATE             NULL,
        RequiredDate           DATE             NULL,
        ShippedDate            DATE             NULL,
        UnitPrice              DECIMAL(19, 4)   NULL,
        Quantity               INT              NULL,
        Discount               DECIMAL(5, 4)    NULL,
        Freight                DECIMAL(19, 4)   NULL,
        error_reason           NVARCHAR(500)    NOT NULL,   -- which key(s) failed, e.g. 'Missing or unknown customer_id_nk'
        SOR_SK                 INT              NOT NULL,
        staging_raw_id_sk      INT              NOT NULL,   -- staging_raw_OrderDetails row
        DI_Job_ID              UNIQUEIDENTIFIER NULL,
        DI_Create_Date         DATETIME         NOT NULL CONSTRAINT DF_fact_error_DI_Create_Date DEFAULT GETDATE(),
        DI_Modified_Date       DATETIME         NOT NULL CONSTRAINT DF_fact_error_DI_Modified_Date DEFAULT GETDATE(),
        CONSTRAINT PK_fact_error PRIMARY KEY (fact_error_sk),
        CONSTRAINT FK_fact_error_Dim_SOR FOREIGN KEY (SOR_SK) REFERENCES dbo.Dim_SOR (SOR_SK)
    );
END;
GO

/* =========================================================================
   6. Audit schema and logging tables
   ========================================================================= */
-- CREATE SCHEMA must be the only statement in its batch, hence EXEC.
IF SCHEMA_ID('audit') IS NULL
    EXEC ('CREATE SCHEMA audit;');
GO

-- One row per pipeline run (python main.py ...)
IF OBJECT_ID('audit.pipeline_runs', 'U') IS NULL
BEGIN
    CREATE TABLE audit.pipeline_runs (
        execution_id     UNIQUEIDENTIFIER NOT NULL,
        start_date_param DATE             NULL,
        end_date_param   DATE             NULL,
        started_at       DATETIME2(3)     NOT NULL CONSTRAINT DF_pipeline_runs_started_at DEFAULT SYSDATETIME(),
        ended_at         DATETIME2(3)     NULL,
        status           NVARCHAR(10)     NOT NULL CONSTRAINT DF_pipeline_runs_status DEFAULT N'RUNNING',
        error_message    NVARCHAR(MAX)    NULL,
        CONSTRAINT PK_pipeline_runs PRIMARY KEY (execution_id),
        CONSTRAINT CK_pipeline_runs_status CHECK (status IN (N'RUNNING', N'SUCCESS', N'FAILED'))
    );
END;
GO

-- One row per task in a run. SKIPPED = not run because a prerequisite failed.
IF OBJECT_ID('audit.task_logs', 'U') IS NULL
BEGIN
    CREATE TABLE audit.task_logs (
        task_log_id      INT IDENTITY(1, 1) NOT NULL,
        execution_id     UNIQUEIDENTIFIER NOT NULL,
        task_name        NVARCHAR(100)    NOT NULL,
        source_table     NVARCHAR(128)    NULL,
        target_table     NVARCHAR(128)    NULL,
        started_at       DATETIME2(3)     NOT NULL CONSTRAINT DF_task_logs_started_at DEFAULT SYSDATETIME(),
        ended_at         DATETIME2(3)     NULL,
        rows_read        INT              NOT NULL CONSTRAINT DF_task_logs_rows_read DEFAULT 0,
        rows_inserted    INT              NOT NULL CONSTRAINT DF_task_logs_rows_inserted DEFAULT 0,
        rows_updated     INT              NOT NULL CONSTRAINT DF_task_logs_rows_updated DEFAULT 0,
        rows_deleted     INT              NOT NULL CONSTRAINT DF_task_logs_rows_deleted DEFAULT 0,
        rows_quarantined INT              NOT NULL CONSTRAINT DF_task_logs_rows_quarantined DEFAULT 0,
        status           NVARCHAR(10)     NOT NULL CONSTRAINT DF_task_logs_status DEFAULT N'RUNNING',
        error_message    NVARCHAR(MAX)    NULL,
        CONSTRAINT PK_task_logs PRIMARY KEY (task_log_id),
        CONSTRAINT FK_task_logs_pipeline_runs FOREIGN KEY (execution_id)
            REFERENCES audit.pipeline_runs (execution_id),
        CONSTRAINT CK_task_logs_status CHECK (status IN (N'RUNNING', N'SUCCESS', N'FAILED', N'SKIPPED'))
    );
END;
GO

-- One row per failed Pydantic check (row identifier + field-level reason).
-- severity CRITICAL -> the batch is halted; ERROR -> only that row is quarantined.
IF OBJECT_ID('audit.data_quality_errors', 'U') IS NULL
BEGIN
    CREATE TABLE audit.data_quality_errors (
        dq_error_id       INT IDENTITY(1, 1) NOT NULL,
        execution_id      UNIQUEIDENTIFIER NOT NULL,
        source_table      NVARCHAR(128)    NOT NULL,   -- staging raw table
        staging_raw_id_sk INT              NULL,       -- row identifier in that table
        record_key        NVARCHAR(200)    NULL,       -- natural key of the row, if readable
        field_name        NVARCHAR(128)    NULL,
        error_message     NVARCHAR(1000)   NOT NULL,
        severity          NVARCHAR(10)     NOT NULL,
        action_taken      NVARCHAR(12)     NOT NULL,
        raw_record        NVARCHAR(MAX)    NULL,       -- the row as JSON, so nothing is lost
        logged_at         DATETIME2(3)     NOT NULL CONSTRAINT DF_data_quality_errors_logged_at DEFAULT SYSDATETIME(),
        CONSTRAINT PK_data_quality_errors PRIMARY KEY (dq_error_id),
        CONSTRAINT FK_data_quality_errors_pipeline_runs FOREIGN KEY (execution_id)
            REFERENCES audit.pipeline_runs (execution_id),
        CONSTRAINT CK_data_quality_errors_severity CHECK (severity IN (N'CRITICAL', N'ERROR')),
        CONSTRAINT CK_data_quality_errors_action CHECK (action_taken IN (N'HALTED', N'QUARANTINED'))
    );
END;
GO
