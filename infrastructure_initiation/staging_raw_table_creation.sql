/*
    DS 206 - Group Project 2 (Group 6)
    staging_raw_table_creation.sql

    One staging raw table for each source table in Table 1 of the brief.
    Data is loaded here from raw_data_source.xlsx before any transformation.

    Design notes:
    - Every table has staging_raw_id_sk (IDENTITY) as its primary key.
    - The source natural keys are deliberately NOT constrained here (no PK/FK,
      NULLs allowed). Staging must accept faulty rows so that the Pydantic
      validators can report them and update_fact_error.sql can route them to
      fact_error. The PK/FK rules of Tables 1 and 2 are enforced in the
      dimensional tables (dimensional_db_table_creation.sql).
    - TerritoryID is text: the source uses leading zeros (e.g. '01581').
    - DI_Job_ID (= the pipeline execution_id) and DI_Create_Date are the
      audit columns from Lecture 11 (Audit Column Standard).
    - Every CREATE is wrapped in IF OBJECT_ID(...) IS NULL, so the script can
      run again on container restart without losing data.
*/
USE ORDER_DDS;
GO

-- Categories (PK: CategoryID)
IF OBJECT_ID('dbo.staging_raw_Categories', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.staging_raw_Categories (
        staging_raw_id_sk INT IDENTITY(1, 1) NOT NULL,
        CategoryID        INT              NULL,
        CategoryName      NVARCHAR(50)     NULL,
        Description       NVARCHAR(MAX)    NULL,
        DI_Job_ID         UNIQUEIDENTIFIER NULL,
        DI_Create_Date    DATETIME         NOT NULL CONSTRAINT DF_staging_raw_Categories_DI_Create_Date DEFAULT GETDATE(),
        CONSTRAINT PK_staging_raw_Categories PRIMARY KEY (staging_raw_id_sk)
    );
END;
GO

-- Customers (PK: CustomerID)
IF OBJECT_ID('dbo.staging_raw_Customers', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.staging_raw_Customers (
        staging_raw_id_sk INT IDENTITY(1, 1) NOT NULL,
        CustomerID        NVARCHAR(10)     NULL,
        CompanyName       NVARCHAR(100)    NULL,
        ContactName       NVARCHAR(100)    NULL,
        ContactTitle      NVARCHAR(100)    NULL,
        Address           NVARCHAR(200)    NULL,
        City              NVARCHAR(50)     NULL,
        Region            NVARCHAR(50)     NULL,
        PostalCode        NVARCHAR(20)     NULL,
        Country           NVARCHAR(50)     NULL,
        Phone             NVARCHAR(50)     NULL,
        Fax               NVARCHAR(50)     NULL,
        DI_Job_ID         UNIQUEIDENTIFIER NULL,
        DI_Create_Date    DATETIME         NOT NULL CONSTRAINT DF_staging_raw_Customers_DI_Create_Date DEFAULT GETDATE(),
        CONSTRAINT PK_staging_raw_Customers PRIMARY KEY (staging_raw_id_sk)
    );
END;
GO

-- Employees (PK: EmployeeID; ReportsTo refers to EmployeeID)
IF OBJECT_ID('dbo.staging_raw_Employees', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.staging_raw_Employees (
        staging_raw_id_sk INT IDENTITY(1, 1) NOT NULL,
        EmployeeID        INT              NULL,
        LastName          NVARCHAR(50)     NULL,
        FirstName         NVARCHAR(50)     NULL,
        Title             NVARCHAR(100)    NULL,
        TitleOfCourtesy   NVARCHAR(25)     NULL,
        BirthDate         DATETIME         NULL,
        HireDate          DATETIME         NULL,
        Address           NVARCHAR(200)    NULL,
        City              NVARCHAR(50)     NULL,
        Region            NVARCHAR(50)     NULL,
        PostalCode        NVARCHAR(20)     NULL,
        Country           NVARCHAR(50)     NULL,
        HomePhone         NVARCHAR(50)     NULL,
        Extension         NVARCHAR(10)     NULL,
        Notes             NVARCHAR(MAX)    NULL,
        ReportsTo         INT              NULL,
        PhotoPath         NVARCHAR(255)    NULL,
        DI_Job_ID         UNIQUEIDENTIFIER NULL,
        DI_Create_Date    DATETIME         NOT NULL CONSTRAINT DF_staging_raw_Employees_DI_Create_Date DEFAULT GETDATE(),
        CONSTRAINT PK_staging_raw_Employees PRIMARY KEY (staging_raw_id_sk)
    );
END;
GO

-- Order Details (PK: OrderID + ProductID)
IF OBJECT_ID('dbo.staging_raw_OrderDetails', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.staging_raw_OrderDetails (
        staging_raw_id_sk INT IDENTITY(1, 1) NOT NULL,
        OrderID           INT              NULL,
        ProductID         INT              NULL,
        UnitPrice         DECIMAL(19, 4)   NULL,
        Quantity          INT              NULL,
        Discount          DECIMAL(5, 4)    NULL,
        DI_Job_ID         UNIQUEIDENTIFIER NULL,
        DI_Create_Date    DATETIME         NOT NULL CONSTRAINT DF_staging_raw_OrderDetails_DI_Create_Date DEFAULT GETDATE(),
        CONSTRAINT PK_staging_raw_OrderDetails PRIMARY KEY (staging_raw_id_sk)
    );
END;
GO

-- Orders (PK: OrderID)
IF OBJECT_ID('dbo.staging_raw_Orders', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.staging_raw_Orders (
        staging_raw_id_sk INT IDENTITY(1, 1) NOT NULL,
        OrderID           INT              NULL,
        CustomerID        NVARCHAR(10)     NULL,
        EmployeeID        INT              NULL,
        OrderDate         DATETIME         NULL,
        RequiredDate      DATETIME         NULL,
        ShippedDate       DATETIME         NULL,
        ShipVia           INT              NULL,
        Freight           DECIMAL(19, 4)   NULL,
        ShipName          NVARCHAR(100)    NULL,
        ShipAddress       NVARCHAR(200)    NULL,
        ShipCity          NVARCHAR(50)     NULL,
        ShipRegion        NVARCHAR(50)     NULL,
        ShipPostalCode    NVARCHAR(20)     NULL,
        ShipCountry       NVARCHAR(50)     NULL,
        TerritoryID       NVARCHAR(20)     NULL,
        DI_Job_ID         UNIQUEIDENTIFIER NULL,
        DI_Create_Date    DATETIME         NOT NULL CONSTRAINT DF_staging_raw_Orders_DI_Create_Date DEFAULT GETDATE(),
        CONSTRAINT PK_staging_raw_Orders PRIMARY KEY (staging_raw_id_sk)
    );
END;
GO

-- Products (PK: ProductID)
IF OBJECT_ID('dbo.staging_raw_Products', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.staging_raw_Products (
        staging_raw_id_sk INT IDENTITY(1, 1) NOT NULL,
        ProductID         INT              NULL,
        ProductName       NVARCHAR(100)    NULL,
        SupplierID        INT              NULL,
        CategoryID        INT              NULL,
        QuantityPerUnit   NVARCHAR(50)     NULL,
        UnitPrice         DECIMAL(19, 4)   NULL,
        UnitsInStock      INT              NULL,
        UnitsOnOrder      INT              NULL,
        ReorderLevel      INT              NULL,
        Discontinued      BIT              NULL,
        DI_Job_ID         UNIQUEIDENTIFIER NULL,
        DI_Create_Date    DATETIME         NOT NULL CONSTRAINT DF_staging_raw_Products_DI_Create_Date DEFAULT GETDATE(),
        CONSTRAINT PK_staging_raw_Products PRIMARY KEY (staging_raw_id_sk)
    );
END;
GO

-- Region (PK: RegionID)
IF OBJECT_ID('dbo.staging_raw_Region', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.staging_raw_Region (
        staging_raw_id_sk INT IDENTITY(1, 1) NOT NULL,
        RegionID          INT              NULL,
        RegionDescription NVARCHAR(50)     NULL,
        RegionCategory    NVARCHAR(50)     NULL,
        RegionImportance  NVARCHAR(50)     NULL,
        DI_Job_ID         UNIQUEIDENTIFIER NULL,
        DI_Create_Date    DATETIME         NOT NULL CONSTRAINT DF_staging_raw_Region_DI_Create_Date DEFAULT GETDATE(),
        CONSTRAINT PK_staging_raw_Region PRIMARY KEY (staging_raw_id_sk)
    );
END;
GO

-- Shippers (PK: ShipperID)
IF OBJECT_ID('dbo.staging_raw_Shippers', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.staging_raw_Shippers (
        staging_raw_id_sk INT IDENTITY(1, 1) NOT NULL,
        ShipperID         INT              NULL,
        CompanyName       NVARCHAR(100)    NULL,
        Phone             NVARCHAR(50)     NULL,
        DI_Job_ID         UNIQUEIDENTIFIER NULL,
        DI_Create_Date    DATETIME         NOT NULL CONSTRAINT DF_staging_raw_Shippers_DI_Create_Date DEFAULT GETDATE(),
        CONSTRAINT PK_staging_raw_Shippers PRIMARY KEY (staging_raw_id_sk)
    );
END;
GO

-- Suppliers (PK: SupplierID)
IF OBJECT_ID('dbo.staging_raw_Suppliers', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.staging_raw_Suppliers (
        staging_raw_id_sk INT IDENTITY(1, 1) NOT NULL,
        SupplierID        INT              NULL,
        CompanyName       NVARCHAR(100)    NULL,
        ContactName       NVARCHAR(100)    NULL,
        ContactTitle      NVARCHAR(100)    NULL,
        Address           NVARCHAR(200)    NULL,
        City              NVARCHAR(50)     NULL,
        Region            NVARCHAR(50)     NULL,
        PostalCode        NVARCHAR(20)     NULL,
        Country           NVARCHAR(50)     NULL,
        Phone             NVARCHAR(50)     NULL,
        Fax               NVARCHAR(50)     NULL,
        HomePage          NVARCHAR(MAX)    NULL,
        DI_Job_ID         UNIQUEIDENTIFIER NULL,
        DI_Create_Date    DATETIME         NOT NULL CONSTRAINT DF_staging_raw_Suppliers_DI_Create_Date DEFAULT GETDATE(),
        CONSTRAINT PK_staging_raw_Suppliers PRIMARY KEY (staging_raw_id_sk)
    );
END;
GO

-- Territories (PK: TerritoryID; RegionID refers to Region)
IF OBJECT_ID('dbo.staging_raw_Territories', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.staging_raw_Territories (
        staging_raw_id_sk    INT IDENTITY(1, 1) NOT NULL,
        TerritoryID          NVARCHAR(20)     NULL,
        TerritoryDescription NVARCHAR(50)     NULL,
        TerritoryCode        NVARCHAR(10)     NULL,
        RegionID             INT              NULL,
        DI_Job_ID            UNIQUEIDENTIFIER NULL,
        DI_Create_Date       DATETIME         NOT NULL CONSTRAINT DF_staging_raw_Territories_DI_Create_Date DEFAULT GETDATE(),
        CONSTRAINT PK_staging_raw_Territories PRIMARY KEY (staging_raw_id_sk)
    );
END;
GO
