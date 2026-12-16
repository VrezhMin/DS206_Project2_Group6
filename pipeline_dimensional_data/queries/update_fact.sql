/*
    update_fact.sql
    FactOrders - snapshot fact, grain = one order line (OrderID + ProductID)

    Loads the order lines whose OrderDate is between @start_date and @end_date
    (both inclusive) with a MERGE, so re-running the same window never creates
    duplicates:
      - new valid line            -> inserted
      - valid line that changed   -> updated
      - fact line in the window that is no longer a valid line in staging
                                  -> deleted (the fact mirrors the source window)
    A line is valid only if every natural key finds its dimension row and the
    measures are in range; all other lines go to fact_error
    (update_fact_error.sql uses exactly the same rules, the other way round).

    Dimension keys:
      SCD2 (customers, products): the row version that was current when the line
        was first loaded is kept ("as was"); a new version is only used when the
        line now points to a different customer/product.
      SCD1/SCD3 (employees, shippers, territories): durable key.

    Parameters (filled in by pipeline_dimensional_data/tasks.py):
      {database_name}, {schema_name}, {table_name}   identifiers (formatted in)
      bound value 1: @execution_id                        stored in DI_Job_ID
      bound value 2: @start_date                          first OrderDate to load
      bound value 3: @end_date                            last OrderDate to load
    Sources: staging_raw_OrderDetails, staging_raw_Orders and the dimensions
    Returns one row: rows_read, rows_inserted, rows_updated, rows_deleted
*/
SET NOCOUNT ON;
SET XACT_ABORT ON;

DECLARE @execution_id UNIQUEIDENTIFIER = ?;
DECLARE @start_date DATE = ?;
DECLARE @end_date DATE = ?;
DECLARE @now DATETIME = GETDATE();
DECLARE @actions TABLE (merge_action NVARCHAR(10));

IF @start_date IS NULL OR @end_date IS NULL OR @start_date > @end_date
    THROW 50003, N'start_date and end_date are required, and start_date must not be after end_date.', 1;

DECLARE @sor_sk INT = (
    SELECT SOR_SK FROM [{database_name}].[{schema_name}].[Dim_SOR]
    WHERE staging_raw_table_name = N'staging_raw_OrderDetails'
);
IF @sor_sk IS NULL
    THROW 50001, N'Dim_SOR has no row for staging_raw_OrderDetails.', 1;

-- Order lines in the window (one row per OrderID + ProductID, the latest staging row wins)
DROP TABLE IF EXISTS #lines;
SELECT
    od.staging_raw_id_sk, od.OrderID, od.ProductID, od.UnitPrice, od.Quantity, od.Discount,
    o.CustomerID, o.EmployeeID, o.ShipVia, o.TerritoryID,
    o.OrderDate, o.RequiredDate, o.ShippedDate, o.Freight,
    o.ShipName, o.ShipAddress, o.ShipCity, o.ShipRegion, o.ShipPostalCode, o.ShipCountry
INTO #lines
FROM (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY OrderID, ProductID ORDER BY staging_raw_id_sk DESC) AS rn
    FROM [{database_name}].[{schema_name}].[staging_raw_OrderDetails]
    WHERE OrderID IS NOT NULL AND ProductID IS NOT NULL
) AS od
JOIN (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY OrderID ORDER BY staging_raw_id_sk DESC) AS rn
    FROM [{database_name}].[{schema_name}].[staging_raw_Orders]
    WHERE OrderID IS NOT NULL
) AS o
    ON o.OrderID = od.OrderID AND o.rn = 1
WHERE od.rn = 1
  AND o.OrderDate >= @start_date
  AND o.OrderDate < DATEADD(DAY, 1, @end_date);

DECLARE @rows_read INT = (SELECT COUNT(*) FROM #lines);

-- Valid lines with their dimension keys
DROP TABLE IF EXISTS #fact_src;
SELECT
    l.OrderID,
    l.ProductID,
    CASE WHEN old_c.customer_id_sk_durable = c.customer_id_sk_durable
         THEN f.customer_id_sk_table ELSE c.customer_id_sk_table END AS customer_id_sk_table,
    e.employee_id_sk_durable,
    CASE WHEN old_p.product_id_sk_durable = p.product_id_sk_durable
         THEN f.product_id_sk_table ELSE p.product_id_sk_table END   AS product_id_sk_table,
    s.shipper_id_sk_durable,
    t.territory_id_sk_durable,
    CAST(l.OrderDate AS DATE)    AS OrderDate,
    CAST(l.RequiredDate AS DATE) AS RequiredDate,
    CAST(l.ShippedDate AS DATE)  AS ShippedDate,
    l.UnitPrice, l.Quantity, l.Discount, l.Freight,
    l.ShipName, l.ShipAddress, l.ShipCity, l.ShipRegion, l.ShipPostalCode, l.ShipCountry,
    l.staging_raw_id_sk
INTO #fact_src
FROM #lines AS l
JOIN [{database_name}].[{schema_name}].[DimCustomers] AS c
    ON c.customer_id_nk = l.CustomerID AND c.IsCurrent = 1
JOIN [{database_name}].[{schema_name}].[DimEmployees] AS e
    ON e.employee_id_nk = l.EmployeeID
JOIN [{database_name}].[{schema_name}].[DimProducts] AS p
    ON p.product_id_nk = l.ProductID AND p.IsCurrent = 1
JOIN [{database_name}].[{schema_name}].[DimShippers] AS s
    ON s.shipper_id_nk = l.ShipVia
JOIN [{database_name}].[{schema_name}].[DimTerritories] AS t
    ON t.territory_id_nk = l.TerritoryID
-- the line as it is already stored in the fact (if it is), to keep "as was" SCD2 keys
LEFT JOIN [{database_name}].[{schema_name}].[{table_name}] AS f
    ON f.order_id_nk = l.OrderID AND f.product_id_nk = l.ProductID
LEFT JOIN [{database_name}].[{schema_name}].[DimCustomers] AS old_c
    ON old_c.customer_id_sk_table = f.customer_id_sk_table
LEFT JOIN [{database_name}].[{schema_name}].[DimProducts] AS old_p
    ON old_p.product_id_sk_table = f.product_id_sk_table
WHERE l.Quantity > 0
  AND l.UnitPrice >= 0
  AND l.Discount BETWEEN 0 AND 1;

MERGE [{database_name}].[{schema_name}].[{table_name}] AS tgt
USING #fact_src AS src
    ON tgt.order_id_nk = src.OrderID AND tgt.product_id_nk = src.ProductID

-- line changed (a measure, a date, a ship detail or a dimension link)
WHEN MATCHED AND EXISTS (
        SELECT src.customer_id_sk_table, src.employee_id_sk_durable, src.product_id_sk_table,
               src.shipper_id_sk_durable, src.territory_id_sk_durable,
               src.OrderDate, src.RequiredDate, src.ShippedDate,
               src.UnitPrice, src.Quantity, src.Discount, src.Freight,
               src.ShipName, src.ShipAddress, src.ShipCity, src.ShipRegion, src.ShipPostalCode, src.ShipCountry
        EXCEPT
        SELECT tgt.customer_id_sk_table, tgt.employee_id_sk_durable, tgt.product_id_sk_table,
               tgt.shipper_id_sk_durable, tgt.territory_id_sk_durable,
               tgt.OrderDate, tgt.RequiredDate, tgt.ShippedDate,
               tgt.UnitPrice, tgt.Quantity, tgt.Discount, tgt.Freight,
               tgt.ShipName, tgt.ShipAddress, tgt.ShipCity, tgt.ShipRegion, tgt.ShipPostalCode, tgt.ShipCountry
    )
    THEN UPDATE SET
        tgt.customer_id_sk_table    = src.customer_id_sk_table,
        tgt.employee_id_sk_durable  = src.employee_id_sk_durable,
        tgt.product_id_sk_table     = src.product_id_sk_table,
        tgt.shipper_id_sk_durable   = src.shipper_id_sk_durable,
        tgt.territory_id_sk_durable = src.territory_id_sk_durable,
        tgt.OrderDate               = src.OrderDate,
        tgt.RequiredDate            = src.RequiredDate,
        tgt.ShippedDate             = src.ShippedDate,
        tgt.UnitPrice               = src.UnitPrice,
        tgt.Quantity                = src.Quantity,
        tgt.Discount                = src.Discount,
        tgt.Freight                 = src.Freight,
        tgt.ShipName                = src.ShipName,
        tgt.ShipAddress             = src.ShipAddress,
        tgt.ShipCity                = src.ShipCity,
        tgt.ShipRegion              = src.ShipRegion,
        tgt.ShipPostalCode          = src.ShipPostalCode,
        tgt.ShipCountry             = src.ShipCountry,
        tgt.SOR_SK                  = @sor_sk,
        tgt.staging_raw_id_sk       = src.staging_raw_id_sk,
        tgt.DI_Job_ID               = @execution_id,
        tgt.DI_Modified_Date        = @now

-- new line
WHEN NOT MATCHED BY TARGET
    THEN INSERT (order_id_nk, product_id_nk, customer_id_sk_table, employee_id_sk_durable,
                 product_id_sk_table, shipper_id_sk_durable, territory_id_sk_durable,
                 OrderDate, RequiredDate, ShippedDate, UnitPrice, Quantity, Discount, Freight,
                 ShipName, ShipAddress, ShipCity, ShipRegion, ShipPostalCode, ShipCountry,
                 SOR_SK, staging_raw_id_sk, DI_Job_ID, DI_Create_Date, DI_Modified_Date)
         VALUES (src.OrderID, src.ProductID, src.customer_id_sk_table, src.employee_id_sk_durable,
                 src.product_id_sk_table, src.shipper_id_sk_durable, src.territory_id_sk_durable,
                 src.OrderDate, src.RequiredDate, src.ShippedDate, src.UnitPrice, src.Quantity,
                 src.Discount, src.Freight, src.ShipName, src.ShipAddress, src.ShipCity,
                 src.ShipRegion, src.ShipPostalCode, src.ShipCountry,
                 @sor_sk, src.staging_raw_id_sk, @execution_id, @now, @now)

-- line in this window that is gone from staging or no longer valid: snapshot removes it
WHEN NOT MATCHED BY SOURCE
     AND tgt.OrderDate >= @start_date
     AND tgt.OrderDate <= @end_date
    THEN DELETE

OUTPUT $action INTO @actions (merge_action);

SELECT
    @rows_read                                              AS rows_read,
    COUNT(CASE WHEN merge_action = N'INSERT' THEN 1 END)    AS rows_inserted,
    COUNT(CASE WHEN merge_action = N'UPDATE' THEN 1 END)    AS rows_updated,
    COUNT(CASE WHEN merge_action = N'DELETE' THEN 1 END)    AS rows_deleted
FROM @actions;

DROP TABLE IF EXISTS #fact_src;
DROP TABLE IF EXISTS #lines;
