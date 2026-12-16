/*
    update_dim_customers.sql
    DimCustomers - SCD2 (keep full history with new rows)
      - new customer                  -> new row, new customer_id_sk_durable
      - changed customer              -> current row closed (ValidTo, IsCurrent = 0)
                                         + new current row with the SAME durable key
      - customer missing from staging -> current row closed (history is kept)
      - customer back in staging      -> new current row with its old durable key
      Every row version gets its own customer_id_sk_table (IDENTITY).

    Parameters (filled in by pipeline_dimensional_data/tasks.py):
      {database_name}, {schema_name}, {table_name}   identifiers (formatted in)
      bound value 1: @execution_id                        stored in DI_Job_ID
    Source: staging_raw_Customers
    Returns one row: rows_read, rows_inserted, rows_updated, rows_deleted
      rows_updated = versions closed because the customer changed
      rows_deleted = versions closed because the customer left the source
*/
SET NOCOUNT ON;
SET XACT_ABORT ON;

DECLARE @execution_id UNIQUEIDENTIFIER = ?;
DECLARE @now DATETIME = GETDATE();
DECLARE @msg NVARCHAR(400);
DECLARE @rows_updated INT = 0, @rows_deleted INT = 0, @rows_inserted INT = 0;

DECLARE @sor_sk INT = (
    SELECT SOR_SK FROM [{database_name}].[{schema_name}].[Dim_SOR]
    WHERE staging_raw_table_name = N'staging_raw_Customers'
);
IF @sor_sk IS NULL
    THROW 50001, N'Dim_SOR has no row for staging_raw_Customers.', 1;

-- One row per natural key (the latest staging row wins); rows without a key are skipped
DROP TABLE IF EXISTS #src;
SELECT staging_raw_id_sk, CustomerID, CompanyName, ContactName, ContactTitle, Address,
       City, Region, PostalCode, Country, Phone, Fax
INTO #src
FROM (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY CustomerID ORDER BY staging_raw_id_sk DESC) AS rn
    FROM [{database_name}].[{schema_name}].[staging_raw_Customers]
    WHERE CustomerID IS NOT NULL
) AS s
WHERE rn = 1;

DECLARE @rows_read INT = (SELECT COUNT(*) FROM #src);
IF @rows_read = 0
BEGIN
    -- An empty staging table would close every current row, so stop instead
    SET @msg = N'staging_raw_Customers is empty; DimCustomers was not changed.';
    THROW 50002, @msg, 1;
END;

-- Step 1: close the current version of customers whose attributes changed
UPDATE tgt
SET tgt.ValidTo          = @now,
    tgt.IsCurrent        = 0,
    tgt.DI_Job_ID        = @execution_id,
    tgt.DI_Modified_Date = @now
FROM [{database_name}].[{schema_name}].[{table_name}] AS tgt
JOIN #src AS src
    ON src.CustomerID = tgt.customer_id_nk
WHERE tgt.IsCurrent = 1
  AND EXISTS (
        SELECT src.CompanyName, src.ContactName, src.ContactTitle, src.Address, src.City,
               src.Region, src.PostalCode, src.Country, src.Phone, src.Fax
        EXCEPT
        SELECT tgt.CompanyName, tgt.ContactName, tgt.ContactTitle, tgt.Address, tgt.City,
               tgt.Region, tgt.PostalCode, tgt.Country, tgt.Phone, tgt.Fax
  );
SET @rows_updated = @@ROWCOUNT;

-- Step 2: close the current version of customers that left the source
UPDATE tgt
SET tgt.ValidTo          = @now,
    tgt.IsCurrent        = 0,
    tgt.DI_Job_ID        = @execution_id,
    tgt.DI_Modified_Date = @now
FROM [{database_name}].[{schema_name}].[{table_name}] AS tgt
WHERE tgt.IsCurrent = 1
  AND NOT EXISTS (SELECT 1 FROM #src AS src WHERE src.CustomerID = tgt.customer_id_nk);
SET @rows_deleted = @@ROWCOUNT;

-- Step 3: new version for customers seen before but without a current row
--         (changed in step 1, or back in the source) - keep their durable key
INSERT INTO [{database_name}].[{schema_name}].[{table_name}] (
    customer_id_sk_durable, customer_id_nk, SOR_SK, staging_raw_id_nk,
    CompanyName, ContactName, ContactTitle, Address, City, Region, PostalCode, Country, Phone, Fax,
    ValidFrom, ValidTo, IsCurrent, DI_Job_ID, DI_Create_Date, DI_Modified_Date
)
SELECT
    prev.customer_id_sk_durable, src.CustomerID, @sor_sk, src.staging_raw_id_sk,
    src.CompanyName, src.ContactName, src.ContactTitle, src.Address, src.City, src.Region,
    src.PostalCode, src.Country, src.Phone, src.Fax,
    @now, NULL, 1, @execution_id, @now, @now
FROM #src AS src
JOIN (
    SELECT customer_id_nk, MAX(customer_id_sk_durable) AS customer_id_sk_durable
    FROM [{database_name}].[{schema_name}].[{table_name}]
    GROUP BY customer_id_nk
) AS prev
    ON prev.customer_id_nk = src.CustomerID
WHERE NOT EXISTS (
    SELECT 1 FROM [{database_name}].[{schema_name}].[{table_name}] AS cur
    WHERE cur.customer_id_nk = src.CustomerID AND cur.IsCurrent = 1
);
SET @rows_inserted = @@ROWCOUNT;

-- Step 4: brand-new customers get a new durable key from the sequence
INSERT INTO [{database_name}].[{schema_name}].[{table_name}] (
    customer_id_sk_durable, customer_id_nk, SOR_SK, staging_raw_id_nk,
    CompanyName, ContactName, ContactTitle, Address, City, Region, PostalCode, Country, Phone, Fax,
    ValidFrom, ValidTo, IsCurrent, DI_Job_ID, DI_Create_Date, DI_Modified_Date
)
SELECT
    NEXT VALUE FOR [{database_name}].[{schema_name}].[customer_id_sk_durable_seq],
    src.CustomerID, @sor_sk, src.staging_raw_id_sk,
    src.CompanyName, src.ContactName, src.ContactTitle, src.Address, src.City, src.Region,
    src.PostalCode, src.Country, src.Phone, src.Fax,
    @now, NULL, 1, @execution_id, @now, @now
FROM #src AS src
WHERE NOT EXISTS (
    SELECT 1 FROM [{database_name}].[{schema_name}].[{table_name}] AS d
    WHERE d.customer_id_nk = src.CustomerID
);
SET @rows_inserted = @rows_inserted + @@ROWCOUNT;

SELECT
    @rows_read     AS rows_read,
    @rows_inserted AS rows_inserted,
    @rows_updated  AS rows_updated,
    @rows_deleted  AS rows_deleted;

DROP TABLE IF EXISTS #src;
