/*
    update_dim_territories.sql
    DimTerritories - SCD3 with delete
    Tracked attribute (one attribute, current and prior): TerritoryDescription
      - new territory                         -> inserted (no prior value yet)
      - TerritoryDescription changed          -> current value moves to
                                                 TerritoryDescription_Prev1 and
                                                 TerritoryDescription_Prev1_ValidTo = now;
                                                 the new value becomes current
      - other columns changed                 -> overwritten (SCD1)
      - territory missing from staging        -> deleted from the dimension
        (FactOrders.territory_id_sk_durable is set to NULL by its
         ON DELETE SET NULL foreign key, so the delete never fails)

    Parameters (filled in by pipeline_dimensional_data/tasks.py):
      {database_name}, {schema_name}, {table_name}   identifiers (formatted in)
      bound value 1: @execution_id                        stored in DI_Job_ID
    Source: staging_raw_Territories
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
    WHERE staging_raw_table_name = N'staging_raw_Territories'
);
IF @sor_sk IS NULL
    THROW 50001, N'Dim_SOR has no row for staging_raw_Territories.', 1;

-- One row per natural key (the latest staging row wins); rows without a key are skipped
DROP TABLE IF EXISTS #src;
SELECT staging_raw_id_sk, TerritoryID, TerritoryDescription, TerritoryCode, RegionID
INTO #src
FROM (
    SELECT staging_raw_id_sk, TerritoryID, TerritoryDescription, TerritoryCode, RegionID,
           ROW_NUMBER() OVER (PARTITION BY TerritoryID ORDER BY staging_raw_id_sk DESC) AS rn
    FROM [{database_name}].[{schema_name}].[staging_raw_Territories]
    WHERE TerritoryID IS NOT NULL
) AS s
WHERE rn = 1;

DECLARE @rows_read INT = (SELECT COUNT(*) FROM #src);
IF @rows_read = 0
BEGIN
    -- An empty staging table would delete every dimension row, so stop instead
    SET @msg = N'staging_raw_Territories is empty; DimTerritories was not changed.';
    THROW 50002, @msg, 1;
END;

MERGE [{database_name}].[{schema_name}].[{table_name}] AS tgt
USING #src AS src
    ON tgt.territory_id_nk = src.TerritoryID

-- something changed
WHEN MATCHED AND EXISTS (
        SELECT src.TerritoryDescription, src.TerritoryCode, src.RegionID
        EXCEPT
        SELECT tgt.TerritoryDescription, tgt.TerritoryCode, tgt.region_id_nk
    )
    THEN UPDATE SET
        -- SCD3 part: only when the description itself changed, keep the old value as prior
        tgt.TerritoryDescription_Prev1 =
            CASE WHEN tgt.TerritoryDescription = src.TerritoryDescription
                   OR (tgt.TerritoryDescription IS NULL AND src.TerritoryDescription IS NULL)
                 THEN tgt.TerritoryDescription_Prev1
                 ELSE tgt.TerritoryDescription END,
        tgt.TerritoryDescription_Prev1_ValidTo =
            CASE WHEN tgt.TerritoryDescription = src.TerritoryDescription
                   OR (tgt.TerritoryDescription IS NULL AND src.TerritoryDescription IS NULL)
                 THEN tgt.TerritoryDescription_Prev1_ValidTo
                 ELSE @now END,
        tgt.TerritoryDescription = src.TerritoryDescription,
        -- SCD1 part: overwrite
        tgt.TerritoryCode        = src.TerritoryCode,
        tgt.region_id_nk         = src.RegionID,
        tgt.SOR_SK               = @sor_sk,
        tgt.staging_raw_id_nk    = src.staging_raw_id_sk,
        tgt.DI_Job_ID            = @execution_id,
        tgt.DI_Modified_Date     = @now

-- new territory
WHEN NOT MATCHED BY TARGET
    THEN INSERT (territory_id_nk, SOR_SK, staging_raw_id_nk, TerritoryDescription,
                 TerritoryDescription_Prev1, TerritoryDescription_Prev1_ValidTo,
                 TerritoryCode, region_id_nk, DI_Job_ID, DI_Create_Date, DI_Modified_Date)
         VALUES (src.TerritoryID, @sor_sk, src.staging_raw_id_sk, src.TerritoryDescription,
                 NULL, NULL,
                 src.TerritoryCode, src.RegionID, @execution_id, @now, @now)

-- territory removed from the source: delete (the "with delete" part)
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
