/*
    DS 206 - Group Project 2 (Group 6)
    dimensional_db_creation.sql

    Creates the empty ORDER_DDS database.
    The IF check makes the script safe to run more than once
    (docker/init_db.sh runs it every time the container starts).
*/
IF DB_ID('ORDER_DDS') IS NULL
    CREATE DATABASE ORDER_DDS;
GO
