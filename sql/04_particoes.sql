-- Substitua {{BUCKET_NAME}} pelo bucket desta conta antes de executar.
-- A tabela é particionada explicitamente; não usar crawler.
ALTER TABLE ht_datalake.chunks
ADD IF NOT EXISTS PARTITION (status = 'vigente')
LOCATION 's3://{{BUCKET_NAME}}/trusted/chunks/status=vigente/';

ALTER TABLE ht_datalake.chunks
ADD IF NOT EXISTS PARTITION (status = 'revogada')
LOCATION 's3://{{BUCKET_NAME}}/trusted/chunks/status=revogada/';

