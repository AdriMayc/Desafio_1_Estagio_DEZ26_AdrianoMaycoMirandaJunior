-- Q1: quantidade de documentos por status.
SELECT status, COUNT(*) AS quantidade_documentos
FROM ht_datalake.documentos
GROUP BY status
ORDER BY status;

-- Q2: junção entre documentos e seções vigentes.
SELECT d.doc_id, d.titulo, c.secao, c.texto
FROM ht_datalake.documentos AS d
JOIN ht_datalake.chunks AS c
    ON d.doc_id = c.doc_id
WHERE d.status = 'vigente'
  AND c.status = 'vigente'
ORDER BY d.doc_id, c.secao;

-- Q3a/Q3b: comparar bytes varridos com e sem filtro de partição.
-- Execute ambas e registre os bytes varridos no saidas.md.
SELECT COUNT(*) AS quantidade_secoes
FROM ht_datalake.chunks;

SELECT COUNT(*) AS quantidade_secoes_vigentes
FROM ht_datalake.chunks
WHERE status = 'vigente';

