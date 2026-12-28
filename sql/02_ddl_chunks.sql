-- Substitua {{BUCKET_NAME}} pelo bucket desta conta antes de executar.
CREATE EXTERNAL TABLE IF NOT EXISTS ht_datalake.chunks (
    doc_id string,
    secao string,
    texto string
)
PARTITIONED BY (status string)
STORED AS PARQUET
LOCATION 's3://{{BUCKET_NAME}}/trusted/chunks/';

