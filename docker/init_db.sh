#!/bin/bash
# DS 206 - Group Project 2 (Group 6)
# Container entrypoint (see docker-compose.yml):
#   1. starts SQL Server in the background,
#   2. waits until it accepts logins,
#   3. runs the DDL scripts in infrastructure_initiation/ in order,
#   4. keeps running for as long as SQL Server runs.
# The DDL scripts only create objects that do not exist yet, so running them
# on every container start is safe and keeps existing data.

DDL_DIR=/infrastructure_initiation
DONE_FLAG=/tmp/ddl_done
SCRIPTS="dimensional_db_creation.sql staging_raw_table_creation.sql dimensional_db_table_creation.sql"

rm -f "$DONE_FLAG"

# sqlcmd lives in mssql-tools18 on current images, mssql-tools on older ones.
# -C trusts the server's self-signed certificate (tools18 only).
if [ -x /opt/mssql-tools18/bin/sqlcmd ]; then
    SQLCMD=(/opt/mssql-tools18/bin/sqlcmd -C)
else
    SQLCMD=(/opt/mssql-tools/bin/sqlcmd)
fi

# 1. Start SQL Server
/opt/mssql/bin/sqlservr &
SQL_PID=$!

# 2. Wait for it (the first start under Rosetta can take a minute or two)
ready=0
for i in $(seq 1 90); do
    if "${SQLCMD[@]}" -S localhost -U sa -P "$MSSQL_SA_PASSWORD" -b -Q "SELECT 1" > /dev/null 2>&1; then
        ready=1
        echo "[init_db] SQL Server is ready."
        break
    fi
    echo "[init_db] Waiting for SQL Server to start ($i/90)..."
    sleep 2
done

# 3. Run the DDL scripts in order. -b stops a script at its first error,
#    -I turns QUOTED_IDENTIFIER on (needed for the filtered unique indexes).
if [ "$ready" = "1" ]; then
    ok=1
    for script in $SCRIPTS; do
        echo "[init_db] Running $script ..."
        if ! "${SQLCMD[@]}" -S localhost -U sa -P "$MSSQL_SA_PASSWORD" -I -b -i "$DDL_DIR/$script"; then
            echo "[init_db] ERROR: $script failed (see the message above)."
            ok=0
            break
        fi
    done
    if [ "$ok" = "1" ]; then
        touch "$DONE_FLAG"
        echo "[init_db] All DDL scripts finished. ORDER_DDS is ready."
    fi
else
    echo "[init_db] ERROR: SQL Server did not start in time; DDL scripts were not run."
fi

# 4. Hand over to SQL Server
wait "$SQL_PID"
