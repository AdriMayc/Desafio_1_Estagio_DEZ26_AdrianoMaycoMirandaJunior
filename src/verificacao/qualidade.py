"""Verificações de contagem, nulos, duplicidade e schema."""

import json
from collections import Counter
from collections.abc import Mapping
from typing import Any

import pyarrow as pa

from src.processamento.extrair import COLUNAS_DOCUMENTOS, STATUS_VALIDOS
from src.verificacao._parquet import ler_chunks_parquet, ler_parquet

_TIPOS_DOCUMENTOS = {
    "doc_id": pa.string(),
    "titulo": pa.string(),
    "area_responsavel": pa.string(),
    "vigencia_inicio": pa.date32(),
    "versao": pa.string(),
    "status": pa.string(),
    "arquivo": pa.string(),
}
_COLUNAS_CHUNKS = ("doc_id", "secao", "texto")
_TIPOS_CHUNKS = {
    "doc_id": pa.string(),
    "secao": pa.string(),
    "texto": pa.string(),
}


def _resultado(
    verificacao: str,
    aprovada: bool,
    detalhes: Mapping[str, Any],
) -> dict[str, Any]:
    resultado = {
        "evento": "verificacao:qualidade",
        "verificacao": verificacao,
        "resultado": "aprovado" if aprovada else "falha",
        "detalhes": dict(detalhes),
    }
    print(json.dumps(resultado, ensure_ascii=False))
    return resultado


def verificar_qualidade(
    documentos_parquet: bytes,
    chunks_parquet: Mapping[str, bytes],
    documentos_esperados: int,
    secoes_esperadas: int,
) -> list[dict[str, Any]]:
    if documentos_esperados < 0 or secoes_esperadas < 0:
        raise ValueError("As contagens esperadas não podem ser negativas.")

    documentos = ler_parquet(documentos_parquet, "documentos.parquet")
    chunks = ler_chunks_parquet(chunks_parquet)
    total_secoes = sum(tabela.num_rows for _, _, tabela in chunks)

    resultados = [
        _resultado(
            "contagem",
            documentos.num_rows == documentos_esperados
            and total_secoes == secoes_esperadas,
            {
                "documentos_esperados": documentos_esperados,
                "documentos_encontrados": documentos.num_rows,
                "secoes_esperadas": secoes_esperadas,
                "secoes_encontradas": total_secoes,
            },
        )
    ]

    nulos: dict[str, int] = {}
    for nome_coluna in documentos.column_names:
        nulos[f"documentos.{nome_coluna}"] = documentos.column(nome_coluna).null_count
    for chave, _, tabela in chunks:
        for nome_coluna in tabela.column_names:
            nulos[f"{chave}.{nome_coluna}"] = (
                tabela.column(nome_coluna).null_count
            )
    resultados.append(
        _resultado(
            "nulos",
            bool(nulos) and all(quantidade == 0 for quantidade in nulos.values()),
            {"nulos_por_coluna": nulos},
        )
    )

    chaves_documentos_validas = (
        "doc_id" in documentos.column_names
        and documentos.schema.field("doc_id").type == pa.string()
    )
    chaves_documentos = (
        documentos.column("doc_id").to_pylist() if chaves_documentos_validas else []
    )
    duplicados_documentos = sorted(
        (
            doc_id
            for doc_id, quantidade in Counter(chaves_documentos).items()
            if quantidade > 1
        ),
        key=str,
    )
    chaves_chunks: list[tuple[str, str]] = []
    chaves_chunks_validas = bool(chunks)
    for _, _, tabela in chunks:
        tem_chaves = {"doc_id", "secao"}.issubset(tabela.column_names)
        tipos_chave_validos = tem_chaves and all(
            tabela.schema.field(nome).type == pa.string()
            for nome in ("doc_id", "secao")
        )
        chaves_chunks_validas = chaves_chunks_validas and tipos_chave_validos
        if tipos_chave_validos:
            chaves_chunks.extend(
                zip(
                    tabela.column("doc_id").to_pylist(),
                    tabela.column("secao").to_pylist(),
                    strict=True,
                )
            )
    duplicados_chunks = sorted(
        (
            chave
            for chave, quantidade in Counter(chaves_chunks).items()
            if quantidade > 1
        ),
        key=lambda chave: (str(chave[0]), str(chave[1])),
    )
    resultados.append(
        _resultado(
            "duplicidade",
            chaves_documentos_validas
            and chaves_chunks_validas
            and not duplicados_documentos
            and not duplicados_chunks,
            {
                "chaves_documentos_validas": chaves_documentos_validas,
                "chaves_chunks_validas": chaves_chunks_validas,
                "doc_ids_duplicados": duplicados_documentos,
                "chaves_doc_id_secao_duplicadas": duplicados_chunks,
            },
        )
    )

    schema_documentos_correto = (
        documentos.column_names == list(COLUNAS_DOCUMENTOS)
        and all(
            documentos.schema.field(nome).type == tipo
            for nome, tipo in _TIPOS_DOCUMENTOS.items()
            if nome in documentos.column_names
        )
    )
    schema_chunks_correto = bool(chunks) and all(
        tabela.column_names == list(_COLUNAS_CHUNKS)
        and all(
            tabela.schema.field(nome).type == tipo
            for nome, tipo in _TIPOS_CHUNKS.items()
            if nome in tabela.column_names
        )
        for _, _, tabela in chunks
    )
    particoes_validas = bool(chunks) and all(
        status in STATUS_VALIDOS for _, status, _ in chunks
    )
    resultados.append(
        _resultado(
            "schema",
            schema_documentos_correto and schema_chunks_correto and particoes_validas,
            {
                "colunas_documentos": documentos.column_names,
                "tipos_documentos": {
                    campo.name: str(campo.type) for campo in documentos.schema
                },
                "colunas_chunks": {
                    chave: tabela.column_names for chave, _, tabela in chunks
                },
                "tipos_chunks": {
                    chave: {campo.name: str(campo.type) for campo in tabela.schema}
                    for chave, _, tabela in chunks
                },
                "particoes_status": [
                    {"chave": chave, "status": status}
                    for chave, status, _ in chunks
                ],
            },
        )
    )
    return resultados

