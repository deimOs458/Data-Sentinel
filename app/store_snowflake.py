"""Read-only Snowflake backend for the invoice execution log."""
import os
from datetime import datetime

import snowflake.connector
from snowflake.connector import DictCursor

from . import observability


class SnowflakeStore:
    name = "snowflake"

    def _conn(self):
        kw = dict(account=os.environ["SNOWFLAKE_ACCOUNT"], user=os.environ["SNOWFLAKE_USER"],
                  password=os.environ["SNOWFLAKE_PASSWORD"],
                  warehouse=os.environ.get("SNOWFLAKE_WAREHOUSE", "DATASENTINEL_WH"),
                  database=os.environ.get("SNOWFLAKE_DATABASE", "DATASENTINEL"),
                  schema=os.environ.get("SNOWFLAKE_SCHEMA", "OPS"),
                  role=os.environ.get("SNOWFLAKE_ROLE", "DATASENTINEL_READER"),
                  login_timeout=10, network_timeout=30,
                  session_parameters={
                      "QUERY_TAG": "datasentinel_voice:"
                      + (observability.current_request_id() or "background")
                  },
                  enable_server_session_keep_alive_auto_detection=False)
        return snowflake.connector.connect(**kw)

    def _q(self, sql, params=()):
        with self._conn() as c, c.cursor(DictCursor) as cur:
            cur.execute(sql, params)
            return [{k.lower(): v for k, v in row.items()} for row in cur.fetchall()]

    @staticmethod
    def _iso(v):
        return v.isoformat() if isinstance(v, datetime) else v

    def invoice_runs(self):
        rows = self._q(
            """
            SELECT ERRORS.*,
                   (
                       SELECT MAX(COALESCE(SUCCEEDED.ENDED_AT, SUCCEEDED.STARTED_AT))
                       FROM DATASENTINEL.OPS.INVOICE_FLATTEN_RUN_LOG AS SUCCEEDED
                       WHERE SUCCEEDED.JOB_NAME = ERRORS.JOB_NAME
                         AND SUCCEEDED.STARTED_AT > ERRORS.STARTED_AT
                         AND UPPER(SUCCEEDED.STATUS) IN ('SUCCESS', 'SUCCEEDED')
                   ) AS RESOLVED_AT
            FROM (
                SELECT JOB_NAME, RUN_ID, STARTED_AT, ENDED_AT, UPPER(STATUS) AS STATUS,
                       DURATION_SECONDS, SOURCE_FILES, HEADER_ROWS_MERGED, LINE_ROWS_MERGED,
                       ERROR_CODE, ERROR_STATE, ERROR_DETAILS
                FROM DATASENTINEL.OPS.INVOICE_FLATTEN_RUN_LOG
                WHERE JOB_NAME IN (%s, %s)
                  AND UPPER(STATUS) = 'FAILED'
                  AND NULLIF(TRIM(ERROR_DETAILS), '') IS NOT NULL
                QUALIFY ROW_NUMBER() OVER (
                    PARTITION BY JOB_NAME ORDER BY STARTED_AT DESC, RUN_ID DESC
                ) = 1
            ) AS ERRORS
            """,
            ("TASK_LOAD_INVOICE_JSON", "TASK_FLATTEN_INVOICES"),
        )
        return [{k: self._iso(v) for k, v in row.items()} for row in rows]

    def invoice_daily_metrics(self, start, end):
        return self._q(
            """
            WITH runs AS (
                SELECT TO_DATE(CONVERT_TIMEZONE('Asia/Kolkata', STARTED_AT)) AS day,
                       JOB_NAME, UPPER(STATUS) AS status, DURATION_SECONDS
                FROM DATASENTINEL.OPS.INVOICE_FLATTEN_RUN_LOG
                WHERE JOB_NAME IN (%s, %s)
            )
            SELECT day, JOB_NAME, COUNT(*) AS runs,
                   COUNT_IF(status = 'FAILED') AS failed,
                   COUNT_IF(status IN ('SUCCESS', 'SUCCEEDED')) AS succeeded,
                   COUNT_IF(status = 'NO_DATA') AS no_data,
                   COUNT_IF(status IS NULL OR status NOT IN
                            ('FAILED', 'SUCCESS', 'SUCCEEDED', 'NO_DATA')) AS other,
                   COUNT(DURATION_SECONDS) AS timed_runs,
                   SUM(DURATION_SECONDS) AS duration_seconds
            FROM runs
            WHERE day BETWEEN %s AND %s
            GROUP BY day, JOB_NAME
            ORDER BY day, JOB_NAME
            """,
            ("TASK_LOAD_INVOICE_JSON", "TASK_FLATTEN_INVOICES", start, end),
        )
