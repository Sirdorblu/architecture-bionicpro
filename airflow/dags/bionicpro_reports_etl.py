from __future__ import annotations

import os
from datetime import datetime, timedelta

import clickhouse_connect
from airflow import DAG
from airflow.operators.python import PythonOperator
from airflow.providers.postgres.hooks.postgres import PostgresHook

CLICKHOUSE_HOST = os.getenv("CLICKHOUSE_HOST", "clickhouse")
CLICKHOUSE_PORT = int(os.getenv("CLICKHOUSE_PORT", "8123"))
CLICKHOUSE_DB = os.getenv("CLICKHOUSE_DB", "reports")

def ensure_schema(ch):
    ch.command("CREATE DATABASE IF NOT EXISTS reports")
    ch.command(
        """
        CREATE TABLE IF NOT EXISTS reports.mart_user_daily (
          username String,
          day Date,
          events UInt32,
          avg_signal_quality Float32
        )
        ENGINE = MergeTree
        PARTITION BY toYYYYMM(day)
        ORDER BY (username, day)
        """
    )

def etl_to_clickhouse():
    telemetry = PostgresHook(postgres_conn_id="telemetry_postgres")

    rows = telemetry.get_records(
        """
        SELECT
          username,
          (event_time AT TIME ZONE 'UTC')::date AS day,
          COUNT(*)::int AS events,
          AVG(signal_quality)::float AS avg_signal_quality
        FROM telemetry_events
        GROUP BY username, (event_time AT TIME ZONE 'UTC')::date
        ORDER BY username, day
        """
    )

    ch = clickhouse_connect.get_client(
        host=CLICKHOUSE_HOST,
        port=CLICKHOUSE_PORT,
        database=CLICKHOUSE_DB,
        connect_timeout=5,
        send_receive_timeout=30,
    )

    ensure_schema(ch)

    ch.command("TRUNCATE TABLE reports.mart_user_daily")

    if rows:
        ch.insert(
            "reports.mart_user_daily",
            rows,
            column_names=["username", "day", "events", "avg_signal_quality"],
        )

default_args = {
    "owner": "airflow",
    "retries": 2,
    "retry_delay": timedelta(minutes=1),
}

with DAG(
    dag_id="bionicpro_reports_etl",
    start_date=datetime(2026, 1, 1),
    schedule="0 3 * * *",
    catchup=False,
    default_args=default_args,
    tags=["bionicpro"],
) as dag:
    PythonOperator(
        task_id="etl_to_clickhouse",
        python_callable=etl_to_clickhouse,
    )
