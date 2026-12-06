-- Invoice-only, least-privilege setup for DataSentinel Voice.
-- Run as a Snowflake grant administrator after creating DATASENTINEL_READER.
--
-- This script does not create, replace, seed, or modify application data. It
-- only grants the app role enough access to read the existing execution log.

GRANT USAGE ON WAREHOUSE DATASENTINEL_WH
  TO ROLE DATASENTINEL_READER;
GRANT USAGE ON DATABASE DATASENTINEL
  TO ROLE DATASENTINEL_READER;
GRANT USAGE ON SCHEMA DATASENTINEL.OPS
  TO ROLE DATASENTINEL_READER;
GRANT SELECT ON TABLE DATASENTINEL.OPS.INVOICE_FLATTEN_RUN_LOG
  TO ROLE DATASENTINEL_READER;

-- Run once for the service user if the role is not already assigned:
-- GRANT ROLE DATASENTINEL_READER TO USER <service_user>;

-- Read-only verification. This returns no log contents.
SELECT COUNT(*) AS visible_log_rows
FROM DATASENTINEL.OPS.INVOICE_FLATTEN_RUN_LOG;
