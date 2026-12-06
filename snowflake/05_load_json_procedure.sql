USE ROLE DATASENTINEL_PIPELINE_ROLE;

CREATE OR REPLACE PROCEDURE DATASENTINEL.OPS.SP_LOAD_INVOICE_JSON()
RETURNS VARCHAR
LANGUAGE SQL
COPY GRANTS
EXECUTE AS CALLER
AS
$$
DECLARE
    run_uuid VARCHAR DEFAULT UUID_STRING();
    start_time TIMESTAMP_LTZ DEFAULT CURRENT_TIMESTAMP();
    end_time TIMESTAMP_LTZ;
    run_status VARCHAR;
    copy_query VARCHAR;
    files_loaded NUMBER DEFAULT 0;
    rows_loaded NUMBER DEFAULT 0;
    log_written BOOLEAN DEFAULT FALSE;
    transaction_open BOOLEAN DEFAULT FALSE;
    err_code NUMBER;
    err_state VARCHAR;
    err_details VARCHAR;
BEGIN
    INSERT INTO DATASENTINEL.OPS.INVOICE_FLATTEN_RUN_LOG
        (RUN_ID, JOB_NAME, STARTED_AT, STATUS)
    VALUES (:run_uuid, 'TASK_LOAD_INVOICE_JSON', :start_time, 'RUNNING');
    log_written := TRUE;

    BEGIN TRANSACTION;
    transaction_open := TRUE;

    COPY INTO DATASENTINEL.OPS.RAW_INVOICE_EXTRACTION (SOURCE_FILE, PAYLOAD)
    FROM (
        SELECT METADATA$FILENAME, $1
        FROM @DATASENTINEL.OPS.INVOICE_PARSED_STAGE
    )
    PATTERN = '.*online-[^/]+/[^/]+[.]json$'
    ON_ERROR = ABORT_STATEMENT;

    copy_query := SQLID;

    -- With no files to process, COPY returns a single status column.
    SELECT COUNT(GET_IGNORE_CASE(result_row, 'file')),
           COALESCE(SUM(TRY_TO_NUMBER(GET_IGNORE_CASE(result_row, 'rows_loaded')::VARCHAR)), 0)
      INTO :files_loaded, :rows_loaded
    FROM (
        SELECT OBJECT_CONSTRUCT(*) AS result_row
        FROM TABLE(RESULT_SCAN(:copy_query))
    );

    run_status := IFF(files_loaded = 0, 'NO_DATA', 'SUCCEEDED');
    end_time := CURRENT_TIMESTAMP();

    UPDATE DATASENTINEL.OPS.INVOICE_FLATTEN_RUN_LOG
    SET ENDED_AT = :end_time,
        DURATION_SECONDS = DATEDIFF('millisecond', :start_time, :end_time) / 1000.0,
        STATUS = :run_status,
        SOURCE_FILES = :files_loaded,
        RAW_ROWS_LOADED = :rows_loaded,
        COPY_QUERY_ID = :copy_query
    WHERE RUN_ID = :run_uuid;

    COMMIT;
    transaction_open := FALSE;
    RETURN run_status || ': ' || run_uuid;

EXCEPTION
    WHEN OTHER THEN
        err_code := SQLCODE;
        err_state := SQLSTATE;
        err_details := SQLERRM;
        IF (transaction_open) THEN
            ROLLBACK;
        END IF;
        IF (log_written) THEN
            end_time := CURRENT_TIMESTAMP();
            UPDATE DATASENTINEL.OPS.INVOICE_FLATTEN_RUN_LOG
            SET ENDED_AT = :end_time,
                DURATION_SECONDS = DATEDIFF('millisecond', :start_time, :end_time) / 1000.0,
                STATUS = 'FAILED',
                RAW_ROWS_LOADED = 0,
                COPY_QUERY_ID = :copy_query,
                ERROR_CODE = :err_code,
                ERROR_STATE = :err_state,
                ERROR_DETAILS = :err_details
            WHERE RUN_ID = :run_uuid;
        END IF;
        RAISE;
END;
$$;
