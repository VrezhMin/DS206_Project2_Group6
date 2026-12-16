/*
    update_fact_error.sql
    fact_error - order lines that could not enter FactOrders

    Uses the same rules as update_fact.sql, the other way round: an order line
    goes to fact_error when a natural key is missing or does not match any
    dimension row (order, customer, employee, product, shipper, territory),
    or when a measure is out of range. error_reason lists every problem found.

    Scope of one run:
      - lines whose OrderDate is between @start_date and @end_date (inclusive)
      - plus lines that cannot be dated at all (their order is missing or has
        no OrderDate), because they would never fall into any window
    Re-running is idempotent: the rows already stored for this scope are
    replaced by the current result.

    Parameters (filled in by pipeline_dimensional_data/tasks.py):
      {database_name}, {schema_name}, {table_name}   identifiers (formatted in)
      bound value 1: @execution_id                        stored in DI_Job_ID
      bound value 2: @start_date                          first OrderDate to check
      bound value 3: @end_date                            last OrderDate to check
    Sources: staging_raw_OrderDetails, staging_raw_Orders and the dimensions
    Returns one row: rows_read, rows_inserted, rows_updated, rows_deleted
*/
SET NOCOUNT ON;
SET XACT_ABORT ON;

DECLARE @execution_id UNIQUEIDENTIFIER = ?;
DECLARE @start_date DATE = ?;
DECLARE @end_date DATE = ?;
DECLARE @now DATETIME = GETDATE();
DECLARE @rows_inserted INT = 0, @rows_deleted INT = 0;

IF @start_date IS NULL OR @end_date IS NULL OR @start_date > @end_date
    THROW 50003, N'start_date and end_date are required, and start_date must not be after end_date.', 1;

DECLARE @sor_sk INT = (
    SELECT SOR_SK FROM [{database_name}].[{schema_name}].[Dim_SOR]
    WHERE staging_raw_table_name = N'staging_raw_OrderDetails'
);
IF @sor_sk IS NULL
    THROW 50001, N'Dim_SOR has no row for staging_raw_OrderDetails.', 1;

-- Every order line in scope (including lines with missing keys and duplicates)
DROP TABLE IF EXISTS #lines;
SELECT
    od.staging_raw_id_sk, od.OrderID, od.ProductID, od.UnitPrice, od.Quantity, od.Discount,
    od.rn AS line_rn,
    o.OrderID AS order_found,
    o.CustomerID, o.EmployeeID, o.ShipVia, o.TerritoryID,
    o.OrderDate, o.RequiredDate, o.ShippedDate, o.Freight
INTO #lines
FROM (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY OrderID, ProductID ORDER BY staging_raw_id_sk DESC) AS rn
    FROM [{database_name}].[{schema_name}].[staging_raw_OrderDetails]
) AS od
LEFT JOIN (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY OrderID ORDER BY staging_raw_id_sk DESC) AS rn
    FROM [{database_name}].[{schema_name}].[staging_raw_Orders]
    WHERE OrderID IS NOT NULL
) AS o
    ON o.OrderID = od.OrderID AND o.rn = 1
WHERE o.OrderDate IS NULL                       -- order missing, or order without a date
   OR (o.OrderDate >= @start_date AND o.OrderDate < DATEADD(DAY, 1, @end_date));

DECLARE @rows_read INT = (SELECT COUNT(*) FROM #lines);

-- Check every key and measure; CONCAT_WS skips the checks that passed (NULL)
DROP TABLE IF EXISTS #errors;
SELECT
    l.*,
    NULLIF(CONCAT_WS(N'; ',
        CASE WHEN l.OrderID IS NULL     THEN N'Missing order_id_nk'
             WHEN l.order_found IS NULL THEN N'Unknown order_id_nk (no matching order)' END,
        CASE WHEN l.ProductID IS NULL              THEN N'Missing product_id_nk'
             WHEN p.product_id_sk_table IS NULL    THEN N'Unknown product_id_nk' END,
        CASE WHEN l.order_found IS NOT NULL AND l.CustomerID IS NULL           THEN N'Missing customer_id_nk'
             WHEN l.order_found IS NOT NULL AND c.customer_id_sk_table IS NULL THEN N'Unknown customer_id_nk' END,
        CASE WHEN l.order_found IS NOT NULL AND l.EmployeeID IS NULL             THEN N'Missing employee_id_nk'
             WHEN l.order_found IS NOT NULL AND e.employee_id_sk_durable IS NULL THEN N'Unknown employee_id_nk' END,
        CASE WHEN l.order_found IS NOT NULL AND l.ShipVia IS NULL               THEN N'Missing shipper_id_nk'
             WHEN l.order_found IS NOT NULL AND s.shipper_id_sk_durable IS NULL THEN N'Unknown shipper_id_nk' END,
        CASE WHEN l.order_found IS NOT NULL AND l.TerritoryID IS NULL             THEN N'Missing territory_id_nk'
             WHEN l.order_found IS NOT NULL AND t.territory_id_sk_durable IS NULL THEN N'Unknown territory_id_nk' END,
        CASE WHEN l.order_found IS NOT NULL AND l.OrderDate IS NULL THEN N'Missing OrderDate' END,
        CASE WHEN l.Quantity IS NULL OR l.Quantity <= 0 THEN N'Invalid Quantity (must be > 0)' END,
        CASE WHEN l.UnitPrice IS NULL OR l.UnitPrice < 0 THEN N'Invalid UnitPrice (must be >= 0)' END,
        CASE WHEN l.Discount IS NULL OR l.Discount < 0 OR l.Discount > 1 THEN N'Invalid Discount (must be between 0 and 1)' END,
        CASE WHEN l.line_rn > 1 THEN N'Duplicate order line in staging (a later row was used)' END
    ), N'') AS error_reason
INTO #errors
FROM #lines AS l
LEFT JOIN [{database_name}].[{schema_name}].[DimCustomers] AS c
    ON c.customer_id_nk = l.CustomerID AND c.IsCurrent = 1
LEFT JOIN [{database_name}].[{schema_name}].[DimEmployees] AS e
    ON e.employee_id_nk = l.EmployeeID
LEFT JOIN [{database_name}].[{schema_name}].[DimProducts] AS p
    ON p.product_id_nk = l.ProductID AND p.IsCurrent = 1
LEFT JOIN [{database_name}].[{schema_name}].[DimShippers] AS s
    ON s.shipper_id_nk = l.ShipVia
LEFT JOIN [{database_name}].[{schema_name}].[DimTerritories] AS t
    ON t.territory_id_nk = l.TerritoryID;

-- Replace the errors stored for this scope with the current ones
DELETE FROM [{database_name}].[{schema_name}].[{table_name}]
WHERE (OrderDate >= @start_date AND OrderDate <= @end_date)
   OR OrderDate IS NULL;
SET @rows_deleted = @@ROWCOUNT;

INSERT INTO [{database_name}].[{schema_name}].[{table_name}] (
    order_id_nk, product_id_nk, customer_id_nk, employee_id_nk, shipper_id_nk, territory_id_nk,
    OrderDate, RequiredDate, ShippedDate, UnitPrice, Quantity, Discount, Freight,
    error_reason, SOR_SK, staging_raw_id_sk, DI_Job_ID, DI_Create_Date, DI_Modified_Date
)
SELECT
    OrderID, ProductID, CustomerID, EmployeeID, ShipVia, TerritoryID,
    CAST(OrderDate AS DATE), CAST(RequiredDate AS DATE), CAST(ShippedDate AS DATE),
    UnitPrice, Quantity, Discount, Freight,
    error_reason, @sor_sk, staging_raw_id_sk, @execution_id, @now, @now
FROM #errors
WHERE error_reason IS NOT NULL;
SET @rows_inserted = @@ROWCOUNT;

SELECT
    @rows_read     AS rows_read,
    @rows_inserted AS rows_inserted,
    0              AS rows_updated,
    @rows_deleted  AS rows_deleted;

DROP TABLE IF EXISTS #errors;
DROP TABLE IF EXISTS #lines;
