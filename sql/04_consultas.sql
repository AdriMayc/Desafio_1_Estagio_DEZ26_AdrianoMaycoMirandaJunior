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

-- Q3: quais áreas têm mais seções vigentes para manter?
SELECT d.area_responsavel, COUNT(*) AS secoes_vigentes
FROM ht_datalake.documentos AS d
JOIN ht_datalake.chunks AS c ON d.doc_id = c.doc_id
WHERE c.status = 'vigente' AND d.status = 'vigente'
GROUP BY d.area_responsavel
ORDER BY secoes_vigentes DESC, d.area_responsavel;

-- Medição separada. Desative a reutilização e registre DataScannedInBytes e ID.
SELECT SUM(length(texto)) AS caracteres
FROM ht_datalake.chunks;

SELECT SUM(length(texto)) AS caracteres
FROM ht_datalake.chunks
WHERE status = 'vigente';
