-- Run as ACCOUNTADMIN (or an equivalent provisioning role).
USE ROLE ACCOUNTADMIN;
-- This script is idempotent: it preserves the tables and upserts only the
-- keyed demo records used by the local proof of concept.
CREATE WAREHOUSE IF NOT EXISTS DATASENTINEL_WH
  WAREHOUSE_SIZE = 'XSMALL'
  AUTO_SUSPEND = 60
  AUTO_RESUME = TRUE;

CREATE DATABASE IF NOT EXISTS DATASENTINEL;
CREATE SCHEMA IF NOT EXISTS DATASENTINEL.OPS;
USE SCHEMA DATASENTINEL.OPS;

CREATE TABLE IF NOT EXISTS DASHBOARDS (
  dashboard_id STRING,
  name STRING,
  aliases STRING,
  owner_team STRING,
  contact STRING,
  oncall STRING
);

CREATE TABLE IF NOT EXISTS PIPELINE_RUNS (
  run_id STRING,
  dashboard_id STRING,
  status STRING,
  started_at TIMESTAMP_NTZ,
  finished_at TIMESTAMP_NTZ,
  failure_code STRING,
  failure_reason STRING
);

CREATE TABLE IF NOT EXISTS RUNBOOK_SECTIONS (
  section_id STRING,
  dashboard_id STRING,
  failure_code STRING,
  title STRING,
  version STRING,
  text STRING
);

MERGE INTO DASHBOARDS AS target
USING (
  SELECT * FROM VALUES
    ('sales', 'Sales Performance', '["sales","revenue"]', 'Sales Data Engineering', 'sales-data@example.com', '#sales-data-oncall'),
    ('finance', 'Finance Reconciliation', '["finance","reconciliation"]', 'Finance Systems', 'fin-systems@example.com', '#fin-systems'),
    ('inventory', 'Retail Inventory', '["inventory","stock"]', 'Supply Chain Analytics', 'supply-bi@example.com', '#supply-bi'),
    ('marketing', 'Marketing Attribution', '["marketing","attribution"]', 'Growth Analytics', 'growth-bi@example.com', '#growth-bi')
) AS source (dashboard_id, name, aliases, owner_team, contact, oncall)
ON target.dashboard_id = source.dashboard_id
WHEN MATCHED THEN UPDATE SET
  name = source.name,
  aliases = source.aliases,
  owner_team = source.owner_team,
  contact = source.contact,
  oncall = source.oncall
WHEN NOT MATCHED THEN INSERT
  (dashboard_id, name, aliases, owner_team, contact, oncall)
VALUES
  (source.dashboard_id, source.name, source.aliases, source.owner_team, source.contact, source.oncall);

-- Dates stay relative to execution time so the demo always has a fresh failure.
MERGE INTO PIPELINE_RUNS AS target
USING (
  SELECT run_id, dashboard_id, status,
         DATEADD(hour, hour_offset, CURRENT_TIMESTAMP())::TIMESTAMP_NTZ AS started_at,
         DATEADD(hour, hour_offset, CURRENT_TIMESTAMP())::TIMESTAMP_NTZ AS finished_at,
         failure_code, failure_reason
  FROM VALUES
    ('SALES-0000', 'sales', 'SUCCESS', -25, NULL, NULL),
    ('SALES-0800', 'sales', 'FAILED', -1, 'MISSING_FILE', 'the sales file sales_daily.csv had not arrived in the landing bucket'),
    ('FIN-0600', 'finance', 'FAILED', -3, 'SCHEMA_DRIFT', 'the ledger extract contained a new column that the load step does not expect'),
    ('INV-0500', 'inventory', 'SUCCESS', -52, NULL, NULL),
    ('MKT-0700', 'marketing', 'FAILED', -2, 'CREDENTIAL_EXPIRED', 'the ad platform API credential has expired')
  AS seed (run_id, dashboard_id, status, hour_offset, failure_code, failure_reason)
) AS source
ON target.run_id = source.run_id
WHEN MATCHED THEN UPDATE SET
  dashboard_id = source.dashboard_id,
  status = source.status,
  started_at = source.started_at,
  finished_at = source.finished_at,
  failure_code = source.failure_code,
  failure_reason = source.failure_reason
WHEN NOT MATCHED THEN INSERT
  (run_id, dashboard_id, status, started_at, finished_at, failure_code, failure_reason)
VALUES
  (source.run_id, source.dashboard_id, source.status, source.started_at, source.finished_at, source.failure_code, source.failure_reason);

MERGE INTO RUNBOOK_SECTIONS AS target
USING (
  SELECT * FROM VALUES
    ('RB-SALES-1', 'sales', 'MISSING_FILE', 'Sales runbook: Missing file', 'v1', 'Check whether the file arrived in the landing bucket before retrying. If it is still missing, ask the file provider to resend, then rerun the refresh.'),
    ('RB-FIN-2', 'finance', 'SCHEMA_DRIFT', 'Finance runbook: Schema drift', 'v2', 'Compare the extract header with the expected schema. Do not retry until the owning team has approved the schema change.'),
    ('RB-INV-1', 'inventory', 'STALE_RUN', 'Inventory runbook: Stale run', 'v1', 'Confirm the scheduler is enabled for the inventory feed, then trigger a manual run.')
) AS source (section_id, dashboard_id, failure_code, title, version, text)
ON target.section_id = source.section_id
WHEN MATCHED THEN UPDATE SET
  dashboard_id = source.dashboard_id,
  failure_code = source.failure_code,
  title = source.title,
  version = source.version,
  text = source.text
WHEN NOT MATCHED THEN INSERT
  (section_id, dashboard_id, failure_code, title, version, text)
VALUES
  (source.section_id, source.dashboard_id, source.failure_code, source.title, source.version, source.text);

-- Views are the only relational objects the application role can read.
CREATE VIEW IF NOT EXISTS V_DASHBOARDS AS SELECT * FROM DASHBOARDS;
CREATE VIEW IF NOT EXISTS V_PIPELINE_RUNS AS SELECT * FROM PIPELINE_RUNS;

CREATE CORTEX SEARCH SERVICE IF NOT EXISTS RUNBOOK_SEARCH
  ON text
  ATTRIBUTES dashboard_id, failure_code, title, version, section_id
  WAREHOUSE = DATASENTINEL_WH
  TARGET_LAG = '1 hour'
  AS SELECT section_id, dashboard_id, failure_code, title, version, text
     FROM RUNBOOK_SECTIONS;

-- Least-privilege application role.
CREATE ROLE IF NOT EXISTS DATASENTINEL_READER;
GRANT USAGE ON WAREHOUSE DATASENTINEL_WH TO ROLE DATASENTINEL_READER;
GRANT USAGE ON DATABASE DATASENTINEL TO ROLE DATASENTINEL_READER;
GRANT USAGE ON SCHEMA DATASENTINEL.OPS TO ROLE DATASENTINEL_READER;
GRANT SELECT ON VIEW V_DASHBOARDS TO ROLE DATASENTINEL_READER;
GRANT SELECT ON VIEW V_PIPELINE_RUNS TO ROLE DATASENTINEL_READER;
GRANT USAGE ON CORTEX SEARCH SERVICE RUNBOOK_SEARCH TO ROLE DATASENTINEL_READER;

-- Run once for the service user that will connect from FastAPI:
-- GRANT ROLE DATASENTINEL_READER TO USER <your_service_user>;

-- Verification result: 4 dashboards, 5 runs, and 3 runbook sections.
SELECT
  (SELECT COUNT(*) FROM DASHBOARDS) AS dashboard_rows,
  (SELECT COUNT(*) FROM PIPELINE_RUNS) AS pipeline_run_rows,
  (SELECT COUNT(*) FROM RUNBOOK_SECTIONS) AS runbook_rows;
