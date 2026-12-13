/*
    update_dim_categories.sql
    DimCategories - SCD1 with delete
      - new category in staging        -> inserted
      - changed category               -> overwritten (no history kept)
      - category missing from staging  -> deleted from the dimension

    Parameters (filled in by pipeline_dimensional_data/tasks.py):
      {database_name}, {schema_name}, {table_name}   identifiers (formatted in)
      bound value 1: @execution_id                        stored in DI_Job_ID
    Source: staging_raw_Categories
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
    WHERE staging_raw_table_name = N'staging_raw_Categories'
);
IF @sor_sk IS NULL
    THROW 50001, N'Dim_SOR has no row for staging_raw_Categories.', 1;

-- One row per natural key (the latest staging row wins); rows without a key are skipped
DROP TABLE IF EXISTS #src;
SELECT staging_raw_id_sk, CategoryID, CategoryName, Description
INTO #src
FROM (
    SELECT staging_raw_id_sk, CategoryID, CategoryName, Description,
           ROW_NUMBER() OVER (PARTITION BY CategoryID ORDER BY staging_raw_id_sk DESC) AS rn
    FROM [{database_name}].[{schema_name}].[staging_raw_Categories]
    WHERE CategoryID IS NOT NULL
) AS s
WHERE rn = 1;

DECLARE @rows_read INT = (SELECT COUNT(*) FROM #src);
IF @rows_read = 0
BEGIN
    -- An empty staging table would delete every dimension row, so stop instead
    SET @msg = N'staging_raw_Categories is empty; DimCategories was not changed.';
    THROW 50002, @msg, 1;
END;

MERGE [{database_name}].[{schema_name}].[{table_name}] AS tgt
USING #src AS src
    ON tgt.category_id_nk = src.CategoryID

-- changed category: overwrite (SCD1)
WHEN MATCHED AND EXISTS (
        SELECT src.CategoryName, src.Description
        EXCEPT
        SELECT tgt.CategoryName, tgt.Description
    )
    THEN UPDATE SET
        tgt.CategoryName      = src.CategoryName,
        tgt.Description       = src.Description,
        tgt.SOR_SK            = @sor_sk,
        tgt.staging_raw_id_nk = src.staging_raw_id_sk,
        tgt.DI_Job_ID         = @execution_id,
        tgt.DI_Modified_Date  = @now

-- new category
WHEN NOT MATCHED BY TARGET
    THEN INSERT (category_id_nk, SOR_SK, staging_raw_id_nk, CategoryName, Description,
                 DI_Job_ID, DI_Create_Date, DI_Modified_Date)
         VALUES (src.CategoryID, @sor_sk, src.staging_raw_id_sk, src.CategoryName, src.Description,
                 @execution_id, @now, @now)

-- category removed from the source: delete (the "with delete" part)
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
