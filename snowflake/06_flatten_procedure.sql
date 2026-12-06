USE ROLE DATASENTINEL_PIPELINE_ROLE;
USE SCHEMA DATASENTINEL.OPS;

CREATE OR REPLACE PROCEDURE DATASENTINEL.OPS.SP_FLATTEN_INVOICES()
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
    source_count NUMBER DEFAULT 0;
    header_count NUMBER DEFAULT 0;
    line_count NUMBER DEFAULT 0;
    log_written BOOLEAN DEFAULT FALSE;
    transaction_open BOOLEAN DEFAULT FALSE;
    err_code NUMBER;
    err_state VARCHAR;
    err_details VARCHAR;
BEGIN
    INSERT INTO DATASENTINEL.OPS.INVOICE_FLATTEN_RUN_LOG
        (RUN_ID, JOB_NAME, STARTED_AT, STATUS)
    VALUES (:run_uuid, 'TASK_FLATTEN_INVOICES', :start_time, 'RUNNING');
    log_written := TRUE;

    CREATE PROCEDURE SCOPED TEMP TABLE TMP_INVOICE_BATCH (
        SOURCE_FILE VARCHAR, PAYLOAD VARIANT
    );

    CREATE PROCEDURE SCOPED TEMP TABLE TMP_INVOICE_FIELDS (
        SOURCE_FILE VARCHAR, LINE_NUMBER NUMBER, FIELD_NAME VARCHAR,
        TEXT_VALUE VARCHAR, NORMALIZED_TEXT VARCHAR, NUMBER_VALUE NUMBER(28, 9),
        DATE_VALUE DATE
    );

    BEGIN TRANSACTION;
    transaction_open := TRUE;

    INSERT INTO TMP_INVOICE_BATCH
    SELECT r.SOURCE_FILE, r.PAYLOAD
    FROM DATASENTINEL.OPS.RAW_INVOICE_EXTRACTION r
    WHERE r.SOURCE_FILE IS NOT NULL
      AND NOT EXISTS (
          SELECT 1 FROM DATASENTINEL.OPS.INVOICE_HEADER h
          WHERE h.SOURCE_FILE = r.SOURCE_FILE
      )
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY r.SOURCE_FILE ORDER BY r.LOADED_AT DESC NULLS LAST
    ) = 1;

    source_count := SQLROWCOUNT;

    IF (source_count > 0) THEN
        INSERT INTO TMP_INVOICE_FIELDS
        WITH entities AS (
            SELECT r.SOURCE_FILE, e.INDEX AS ENTITY_INDEX,
                   e.VALUE:type::VARCHAR AS ENTITY_TYPE, e.VALUE AS ENTITY
            FROM TMP_INVOICE_BATCH r,
                 LATERAL FLATTEN(INPUT => r.PAYLOAD:entities) e
        ),
        line_entities AS (
            SELECT SOURCE_FILE, ENTITY,
                   ROW_NUMBER() OVER (
                       PARTITION BY SOURCE_FILE ORDER BY ENTITY_INDEX
                   ) AS LINE_NUMBER
            FROM entities
            WHERE ENTITY_TYPE = 'line_item'
        ),
        fields AS (
            SELECT SOURCE_FILE, NULL::NUMBER AS LINE_NUMBER,
                   ENTITY_TYPE AS FIELD_NAME, ENTITY AS FIELD
            FROM entities
            WHERE ENTITY_TYPE <> 'line_item'
            UNION ALL
            SELECT e.SOURCE_FILE, e.LINE_NUMBER,
                   SPLIT_PART(p.VALUE:type::VARCHAR, '/', -1), p.VALUE
            FROM line_entities e,
                 LATERAL FLATTEN(INPUT => e.ENTITY:properties, OUTER => TRUE) p
        )
        SELECT SOURCE_FILE, LINE_NUMBER, FIELD_NAME,
               NULLIF(TRIM(FIELD:mentionText::VARCHAR), '') AS TEXT_VALUE,
               COALESCE(FIELD:normalizedValue:moneyValue:currencyCode::VARCHAR,
                        FIELD:normalizedValue:text::VARCHAR,
                        FIELD:mentionText::VARCHAR) AS NORMALIZED_TEXT,
               COALESCE(
                   CASE WHEN IS_OBJECT(FIELD:normalizedValue:moneyValue) THEN
                       COALESCE(TRY_TO_DECIMAL(FIELD:normalizedValue:moneyValue:units::VARCHAR, 28, 9), 0)
                       + COALESCE(TRY_TO_NUMBER(FIELD:normalizedValue:moneyValue:nanos::VARCHAR), 0)
                         * 0.000000001
                   END,
                   TRY_TO_DECIMAL(REPLACE(FIELD:normalizedValue:text::VARCHAR, ',', ''), 18, 4),
                   TRY_TO_DECIMAL(REGEXP_REPLACE(FIELD:mentionText::VARCHAR, '[^0-9.-]', ''), 18, 4)
               ) AS NUMBER_VALUE,
               COALESCE(
                   TRY_TO_DATE(FIELD:normalizedValue:text::VARCHAR, 'YYYY-MM-DD'),
                   TRY_TO_DATE(
                       CONCAT(FIELD:normalizedValue:dateValue:year::VARCHAR, '-',
                              LPAD(FIELD:normalizedValue:dateValue:month::VARCHAR, 2, '0'), '-',
                              LPAD(FIELD:normalizedValue:dateValue:day::VARCHAR, 2, '0')),
                       'YYYY-MM-DD'
                   ),
                   TRY_TO_DATE(FIELD:mentionText::VARCHAR, 'DD MON YYYY')
               ) AS DATE_VALUE
        FROM fields
        QUALIFY ROW_NUMBER() OVER (
            PARTITION BY SOURCE_FILE, LINE_NUMBER, FIELD_NAME
            ORDER BY TRY_TO_DOUBLE(FIELD:confidence::VARCHAR) DESC NULLS LAST,
                     FIELD:mentionText::VARCHAR
        ) = 1;

        MERGE INTO DATASENTINEL.OPS.INVOICE_HEADER t
        USING (
            SELECT b.SOURCE_FILE,
                   MAX(IFF(f.FIELD_NAME = 'invoice_id', f.TEXT_VALUE, NULL)) AS INVOICE_NUMBER,
                   MAX(IFF(f.FIELD_NAME = 'purchase_order', f.TEXT_VALUE, NULL)) AS ORDER_NUMBER,
                   MAX(IFF(f.FIELD_NAME = 'invoice_date', f.DATE_VALUE, NULL)) AS INVOICE_DATE,
                   MAX(IFF(f.FIELD_NAME = 'supplier_name', f.TEXT_VALUE, NULL)) AS SUPPLIER_NAME,
                   COALESCE(
                       MAX(IFF(f.FIELD_NAME = 'currency'
                               AND REGEXP_LIKE(UPPER(TRIM(f.NORMALIZED_TEXT)), '[A-Z]{3}'),
                               UPPER(TRIM(f.NORMALIZED_TEXT)), NULL)),
                       MAX(IFF(f.FIELD_NAME = 'total_amount'
                               AND REGEXP_LIKE(UPPER(TRIM(f.NORMALIZED_TEXT)), '[A-Z]{3}'),
                               UPPER(TRIM(f.NORMALIZED_TEXT)), NULL))
                   ) AS CURRENCY_CODE,
                   MAX(IFF(f.FIELD_NAME = 'net_amount', f.NUMBER_VALUE, NULL)) AS SUBTOTAL,
                   MAX(IFF(f.FIELD_NAME IN ('discount', 'discount_amount'),
                           f.NUMBER_VALUE, NULL)) AS DISCOUNT_AMOUNT,
                   MAX(IFF(f.FIELD_NAME = 'freight_amount', f.NUMBER_VALUE, NULL)) AS SHIPPING_AMOUNT,
                   MAX(IFF(f.FIELD_NAME = 'total_tax_amount', f.NUMBER_VALUE, NULL)) AS TAX_AMOUNT,
                   MAX(IFF(f.FIELD_NAME = 'total_amount', f.NUMBER_VALUE, NULL)) AS TOTAL_AMOUNT,
                   CURRENT_TIMESTAMP() AS LOADED_AT
            FROM TMP_INVOICE_BATCH b
            LEFT JOIN TMP_INVOICE_FIELDS f
              ON f.SOURCE_FILE = b.SOURCE_FILE AND f.LINE_NUMBER IS NULL
            GROUP BY b.SOURCE_FILE
        ) s
        ON t.SOURCE_FILE = s.SOURCE_FILE
        WHEN MATCHED THEN UPDATE ALL BY NAME
        WHEN NOT MATCHED THEN INSERT ALL BY NAME;

        header_count := SQLROWCOUNT;

        MERGE INTO DATASENTINEL.OPS.INVOICE_LINE_ITEM t
        USING (
            SELECT SOURCE_FILE, LINE_NUMBER,
                   MAX(IFF(FIELD_NAME = 'product_code', TEXT_VALUE, NULL)) AS SKU,
                   MAX(IFF(FIELD_NAME = 'description', TEXT_VALUE, NULL)) AS DESCRIPTION,
                   MAX(IFF(FIELD_NAME = 'quantity', NUMBER_VALUE, NULL)) AS QUANTITY,
                   MAX(IFF(FIELD_NAME = 'unit_price', NUMBER_VALUE, NULL)) AS UNIT_PRICE,
                   MAX(IFF(FIELD_NAME = 'amount', NUMBER_VALUE, NULL)) AS LINE_AMOUNT,
                   CURRENT_TIMESTAMP() AS LOADED_AT
            FROM TMP_INVOICE_FIELDS
            WHERE LINE_NUMBER IS NOT NULL
            GROUP BY SOURCE_FILE, LINE_NUMBER
        ) s
        ON t.SOURCE_FILE = s.SOURCE_FILE AND t.LINE_NUMBER = s.LINE_NUMBER
        WHEN MATCHED THEN UPDATE ALL BY NAME
        WHEN NOT MATCHED THEN INSERT ALL BY NAME;

        line_count := SQLROWCOUNT;
    END IF;

    run_status := IFF(source_count = 0, 'NO_DATA', 'SUCCEEDED');
    end_time := CURRENT_TIMESTAMP();

    UPDATE DATASENTINEL.OPS.INVOICE_FLATTEN_RUN_LOG
    SET ENDED_AT = :end_time,
        DURATION_SECONDS = DATEDIFF('millisecond', :start_time, :end_time) / 1000.0,
        STATUS = :run_status,
        SOURCE_FILES = :source_count,
        HEADER_ROWS_MERGED = :header_count,
        LINE_ROWS_MERGED = :line_count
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
                SOURCE_FILES = :source_count,
                HEADER_ROWS_MERGED = 0,
                LINE_ROWS_MERGED = 0,
                ERROR_CODE = :err_code,
                ERROR_STATE = :err_state,
                ERROR_DETAILS = :err_details
            WHERE RUN_ID = :run_uuid;
        END IF;
        RAISE;
END;
$$;
