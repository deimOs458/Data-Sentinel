import os
import unittest
from unittest.mock import patch

from app.store_snowflake import SnowflakeStore


class RecordingSnowflakeStore(SnowflakeStore):
    def __init__(self, rows):
        self.rows = rows
        self.queries = []

    def _q(self, sql, params=()):
        self.queries.append((sql, params))
        return self.rows


class SnowflakeStoreTests(unittest.TestCase):
    @patch("app.store_snowflake.snowflake.connector.connect")
    def test_connection_disables_implicit_async_session_detection(self, connect):
        settings = {
            "SNOWFLAKE_ACCOUNT": "example-account",
            "SNOWFLAKE_USER": "example-user",
            "SNOWFLAKE_PASSWORD": "example-password",
        }
        with patch.dict(os.environ, settings):
            SnowflakeStore()._conn()

        connection = connect.call_args.kwargs
        self.assertFalse(connection["enable_server_session_keep_alive_auto_detection"])
        self.assertEqual(connection["login_timeout"], 10)
        self.assertEqual(connection["network_timeout"], 30)
        self.assertEqual(
            connection["session_parameters"]["QUERY_TAG"],
            "datasentinel_voice:background",
        )

    def test_latest_invoice_query_reads_only_the_execution_log(self):
        store = RecordingSnowflakeStore([])

        self.assertEqual(store.invoice_runs(), [])

        sql, params = store.queries[0]
        self.assertIn("FROM DATASENTINEL.OPS.INVOICE_FLATTEN_RUN_LOG", sql)
        self.assertIn("UPPER(STATUS) = 'FAILED'", sql)
        self.assertIn("NULLIF(TRIM(ERROR_DETAILS), '') IS NOT NULL", sql)
        self.assertIn("AS RESOLVED_AT", sql)
        self.assertIn("SUCCEEDED.STARTED_AT > ERRORS.STARTED_AT", sql)
        self.assertIn("UPPER(SUCCEEDED.STATUS) IN ('SUCCESS', 'SUCCEEDED')", sql)
        self.assertNotIn("V_DASHBOARDS", sql)
        self.assertNotIn("V_PIPELINE_RUNS", sql)
        self.assertEqual(params, ("TASK_LOAD_INVOICE_JSON", "TASK_FLATTEN_INVOICES"))

    def test_invoice_metrics_accept_both_success_status_names(self):
        store = RecordingSnowflakeStore([])

        store.invoice_daily_metrics("2026-12-01", "2026-12-06")

        sql, params = store.queries[0]
        self.assertIn("status IN ('SUCCESS', 'SUCCEEDED')", sql)
        self.assertIn("'FAILED', 'SUCCESS', 'SUCCEEDED', 'NO_DATA'", sql)
        self.assertEqual(params[-2:], ("2026-12-01", "2026-12-06"))


if __name__ == "__main__":
    unittest.main()
