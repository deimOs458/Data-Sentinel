USE ROLE ACCOUNTADMIN;

CREATE STAGE IF NOT EXISTS DATASENTINEL.OPS.INVOICE_PARSED_STAGE
    URL = 'gcs://sandbox-datasentinel-raw/invoices/parsed/'
    STORAGE_INTEGRATION = DATASENTINEL_GCS_INT
    FILE_FORMAT = (TYPE = JSON);

-- After granting bucket access to STORAGE_GCP_SERVICE_ACCOUNT, verify the stage.
LIST @DATASENTINEL.OPS.INVOICE_PARSED_STAGE
    PATTERN = '.*online-[^/]+/[^/]+[.]json$';
