-- Substitua {{BUCKET_NAME}} pelo bucket desta conta antes de executar.
CREATE DATABASE IF NOT EXISTS ht_datalake;

CREATE EXTERNAL TABLE IF NOT EXISTS ht_datalake.documentos (
    doc_id string,
    titulo string,
    area_responsavel string,
    vigencia_inicio date,
    versao string,
    status string,
    arquivo string
)
STORED AS PARQUET
LOCATION 's3://{{BUCKET_NAME}}/trusted/documentos/';

