/*
    update_dim_employees.sql
    DimEmployees - SCD1 with delete
      - new employee in staging        -> inserted
      - changed employee               -> overwritten (no history kept)
      - employee missing from staging  -> deleted from the dimension
        (FactOrders.employee_id_sk_durable is set to NULL by its
         ON DELETE SET NULL foreign key, so the delete never fails)

    Parameters (filled in by pipeline_dimensional_data/tasks.py):
      {database_name}, {schema_name}, {table_name}   identifiers (formatted in)
      bound value 1: @execution_id                        stored in DI_Job_ID
    Source: staging_raw_Employees
    Returns one row: rows_read, rows_inserted, rows_updated, rows_deleted
*/
SET NOCOUNT ON;
SET XACT_ABORT ON;

DECLARE @execution_id UNIQUEIDENTIFIER = ?;
DECLARE @now DATETIME = GETDATE();
DECLARE @msg NVARCHAR(400);
DECLARE @actions TABLE (merge_action NVARCHAR(10));

DECLARE @sor_sk INT = (
    SELECT SOR_SK FROM [{database_name}].[{schema_name}].[Dim_SOR]
    WHERE staging_raw_table_name = N'staging_raw_Employees'
);
IF @sor_sk IS NULL
    THROW 50001, N'Dim_SOR has no row for staging_raw_Employees.', 1;

-- One row per natural key (the latest staging row wins); rows without a key are skipped
DROP TABLE IF EXISTS #src;
SELECT staging_raw_id_sk, EmployeeID, LastName, FirstName, Title, TitleOfCourtesy,
       BirthDate, HireDate, Address, City, Region, PostalCode, Country,
       HomePhone, Extension, Notes, ReportsTo, PhotoPath
INTO #src
FROM (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY EmployeeID ORDER BY staging_raw_id_sk DESC) AS rn
    FROM [{database_name}].[{schema_name}].[staging_raw_Employees]
    WHERE EmployeeID IS NOT NULL
) AS s
WHERE rn = 1;

DECLARE @rows_read INT = (SELECT COUNT(*) FROM #src);
IF @rows_read = 0
BEGIN
    -- An empty staging table would delete every dimension row, so stop instead
    SET @msg = N'staging_raw_Employees is empty; DimEmployees was not changed.';
    THROW 50002, @msg, 1;
END;

MERGE [{database_name}].[{schema_name}].[{table_name}] AS tgt
USING #src AS src
    ON tgt.employee_id_nk = src.EmployeeID

-- changed employee: overwrite (SCD1)
WHEN MATCHED AND EXISTS (
        SELECT src.LastName, src.FirstName, src.Title, src.TitleOfCourtesy, src.BirthDate, src.HireDate,
               src.Address, src.City, src.Region, src.PostalCode, src.Country, src.HomePhone,
               src.Extension, src.Notes, src.ReportsTo, src.PhotoPath
        EXCEPT
        SELECT tgt.LastName, tgt.FirstName, tgt.Title, tgt.TitleOfCourtesy, tgt.BirthDate, tgt.HireDate,
               tgt.Address, tgt.City, tgt.Region, tgt.PostalCode, tgt.Country, tgt.HomePhone,
               tgt.Extension, tgt.Notes, tgt.reports_to_id_nk, tgt.PhotoPath
    )
    THEN UPDATE SET
        tgt.LastName          = src.LastName,
        tgt.FirstName         = src.FirstName,
        tgt.Title             = src.Title,
        tgt.TitleOfCourtesy   = src.TitleOfCourtesy,
        tgt.BirthDate         = src.BirthDate,
        tgt.HireDate          = src.HireDate,
        tgt.Address           = src.Address,
        tgt.City              = src.City,
        tgt.Region            = src.Region,
        tgt.PostalCode        = src.PostalCode,
        tgt.Country           = src.Country,
        tgt.HomePhone         = src.HomePhone,
        tgt.Extension         = src.Extension,
        tgt.Notes             = src.Notes,
        tgt.reports_to_id_nk  = src.ReportsTo,
        tgt.PhotoPath         = src.PhotoPath,
        tgt.SOR_SK            = @sor_sk,
        tgt.staging_raw_id_nk = src.staging_raw_id_sk,
        tgt.DI_Job_ID         = @execution_id,
        tgt.DI_Modified_Date  = @now

-- new employee
WHEN NOT MATCHED BY TARGET
    THEN INSERT (employee_id_nk, SOR_SK, staging_raw_id_nk, LastName, FirstName, Title, TitleOfCourtesy,
                 BirthDate, HireDate, Address, City, Region, PostalCode, Country, HomePhone, Extension,
                 Notes, reports_to_id_nk, PhotoPath, DI_Job_ID, DI_Create_Date, DI_Modified_Date)
         VALUES (src.EmployeeID, @sor_sk, src.staging_raw_id_sk, src.LastName, src.FirstName, src.Title,
                 src.TitleOfCourtesy, src.BirthDate, src.HireDate, src.Address, src.City, src.Region,
                 src.PostalCode, src.Country, src.HomePhone, src.Extension, src.Notes, src.ReportsTo,
                 src.PhotoPath, @execution_id, @now, @now)

-- employee removed from the source: delete (the "with delete" part)
WHEN NOT MATCHED BY SOURCE
    THEN DELETE

OUTPUT $action INTO @actions (merge_action);

SELECT
    @rows_read                                              AS rows_read,
    COUNT(CASE WHEN merge_action = N'INSERT' THEN 1 END)    AS rows_inserted,
    COUNT(CASE WHEN merge_action = N'UPDATE' THEN 1 END)    AS rows_updated,
    COUNT(CASE WHEN merge_action = N'DELETE' THEN 1 END)    AS rows_deleted
FROM @actions;

DROP TABLE IF EXISTS #src;
