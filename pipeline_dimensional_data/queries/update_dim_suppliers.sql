/*
    update_dim_suppliers.sql
    DimSuppliers - SCD4 (current table + history table)
      {table_name}          holds only the current version of each supplier
      {table_name}_History  holds every earlier version, with ValidFrom/ValidTo
      - new supplier                  -> inserted into the current table
      - changed supplier              -> old version copied to the history table,
                                         current row overwritten (same durable key)
      - supplier missing from staging -> removed from the current table and its
                                         last version kept in the history table

    Parameters (filled in by pipeline_dimensional_data/tasks.py):
      {database_name}, {schema_name}, {table_name}   identifiers (formatted in)
      bound value 1: @execution_id                        stored in DI_Job_ID
    Source: staging_raw_Suppliers
    Returns one row: rows_read, rows_inserted, rows_updated, rows_deleted,
                     history_rows_inserted
*/
SET NOCOUNT ON;
SET XACT_ABORT ON;

DECLARE @execution_id UNIQUEIDENTIFIER = ?;
DECLARE @now DATETIME = GETDATE();
DECLARE @msg NVARCHAR(400);
DECLARE @history_rows INT = 0;

-- Old versions captured by the MERGE (DELETED.* = the row before the change)
DECLARE @changes TABLE (
    merge_action           NVARCHAR(10),
    supplier_id_sk_durable INT,
    supplier_id_nk         INT,
    SOR_SK                 INT,
    staging_raw_id_nk      INT,
    CompanyName            NVARCHAR(100),
    ContactName            NVARCHAR(100),
    ContactTitle           NVARCHAR(100),
    Address                NVARCHAR(200),
    City                   NVARCHAR(50),
    Region                 NVARCHAR(50),
    PostalCode             NVARCHAR(20),
    Country                NVARCHAR(50),
    Phone                  NVARCHAR(50),
    Fax                    NVARCHAR(50),
    HomePage               NVARCHAR(MAX),
    ValidFrom              DATETIME
);

DECLARE @sor_sk INT = (
    SELECT SOR_SK FROM [{database_name}].[{schema_name}].[Dim_SOR]
    WHERE staging_raw_table_name = N'staging_raw_Suppliers'
);
IF @sor_sk IS NULL
    THROW 50001, N'Dim_SOR has no row for staging_raw_Suppliers.', 1;

-- One row per natural key (the latest staging row wins); rows without a key are skipped
DROP TABLE IF EXISTS #src;
SELECT staging_raw_id_sk, SupplierID, CompanyName, ContactName, ContactTitle, Address,
       City, Region, PostalCode, Country, Phone, Fax, HomePage
INTO #src
FROM (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY SupplierID ORDER BY staging_raw_id_sk DESC) AS rn
    FROM [{database_name}].[{schema_name}].[staging_raw_Suppliers]
    WHERE SupplierID IS NOT NULL
) AS s
WHERE rn = 1;

DECLARE @rows_read INT = (SELECT COUNT(*) FROM #src);
IF @rows_read = 0
BEGIN
    -- An empty staging table would move every supplier to history, so stop instead
    SET @msg = N'staging_raw_Suppliers is empty; DimSuppliers was not changed.';
    THROW 50002, @msg, 1;
END;

MERGE [{database_name}].[{schema_name}].[{table_name}] AS tgt
USING #src AS src
    ON tgt.supplier_id_nk = src.SupplierID

-- changed supplier: overwrite the current row (the old version goes to history below)
WHEN MATCHED AND EXISTS (
        SELECT src.CompanyName, src.ContactName, src.ContactTitle, src.Address, src.City,
               src.Region, src.PostalCode, src.Country, src.Phone, src.Fax, src.HomePage
        EXCEPT
        SELECT tgt.CompanyName, tgt.ContactName, tgt.ContactTitle, tgt.Address, tgt.City,
               tgt.Region, tgt.PostalCode, tgt.Country, tgt.Phone, tgt.Fax, tgt.HomePage
    )
    THEN UPDATE SET
        tgt.CompanyName       = src.CompanyName,
        tgt.ContactName       = src.ContactName,
        tgt.ContactTitle      = src.ContactTitle,
        tgt.Address           = src.Address,
        tgt.City              = src.City,
        tgt.Region            = src.Region,
        tgt.PostalCode        = src.PostalCode,
        tgt.Country           = src.Country,
        tgt.Phone             = src.Phone,
        tgt.Fax               = src.Fax,
        tgt.HomePage          = src.HomePage,
        tgt.ValidFrom         = @now,
        tgt.SOR_SK            = @sor_sk,
        tgt.staging_raw_id_nk = src.staging_raw_id_sk,
        tgt.DI_Job_ID         = @execution_id,
        tgt.DI_Modified_Date  = @now

-- new supplier
WHEN NOT MATCHED BY TARGET
    THEN INSERT (supplier_id_nk, SOR_SK, staging_raw_id_nk, CompanyName, ContactName, ContactTitle,
                 Address, City, Region, PostalCode, Country, Phone, Fax, HomePage, ValidFrom,
                 DI_Job_ID, DI_Create_Date, DI_Modified_Date)
         VALUES (src.SupplierID, @sor_sk, src.staging_raw_id_sk, src.CompanyName, src.ContactName,
                 src.ContactTitle, src.Address, src.City, src.Region, src.PostalCode, src.Country,
                 src.Phone, src.Fax, src.HomePage, @now,
                 @execution_id, @now, @now)

-- supplier removed from the source: remove from the current table (kept in history below)
WHEN NOT MATCHED BY SOURCE
    THEN DELETE

OUTPUT $action, DELETED.supplier_id_sk_durable, DELETED.supplier_id_nk, DELETED.SOR_SK,
       DELETED.staging_raw_id_nk, DELETED.CompanyName, DELETED.ContactName, DELETED.ContactTitle,
       DELETED.Address, DELETED.City, DELETED.Region, DELETED.PostalCode, DELETED.Country,
       DELETED.Phone, DELETED.Fax, DELETED.HomePage, DELETED.ValidFrom
INTO @changes;

-- Every replaced or removed version goes to the history table, closed at @now
INSERT INTO [{database_name}].[{schema_name}].[{table_name}_History] (
    supplier_id_sk_durable, supplier_id_nk, SOR_SK, staging_raw_id_nk,
    CompanyName, ContactName, ContactTitle, Address, City, Region, PostalCode, Country,
    Phone, Fax, HomePage, ValidFrom, ValidTo, DI_Job_ID, DI_Create_Date, DI_Modified_Date
)
SELECT
    supplier_id_sk_durable, supplier_id_nk, SOR_SK, staging_raw_id_nk,
    CompanyName, ContactName, ContactTitle, Address, City, Region, PostalCode, Country,
    Phone, Fax, HomePage, ValidFrom, @now, @execution_id, @now, @now
FROM @changes
WHERE merge_action IN (N'UPDATE', N'DELETE');
SET @history_rows = @@ROWCOUNT;

SELECT
    @rows_read                                              AS rows_read,
    COUNT(CASE WHEN merge_action = N'INSERT' THEN 1 END)    AS rows_inserted,
    COUNT(CASE WHEN merge_action = N'UPDATE' THEN 1 END)    AS rows_updated,
    COUNT(CASE WHEN merge_action = N'DELETE' THEN 1 END)    AS rows_deleted,
    @history_rows                                           AS history_rows_inserted
FROM @changes;

DROP TABLE IF EXISTS #src;
