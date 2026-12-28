"""Reconciliação entre os arquivos de origem e as tabelas Parquet."""

import json
from collections import Counter
from collections.abc import Mapping
from typing import Any

import pyarrow as pa

from src.processamento.extrair import (
    COLUNAS_DOCUMENTOS,
    MetadadoDocumento,
    STATUS_VALIDOS,
)
from src.verificacao._parquet import ler_chunks_parquet, ler_parquet

DOCUMENTOS_ESPERADOS = 12
SECOES_ESPERADAS = 46


def _contar_secoes_origem(conteudo: bytes, arquivo: str) -> int:
    try:
        texto = conteudo.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError(f"O arquivo de origem {arquivo} não é UTF-8.") from error

    em_bloco_codigo = False
    quantidade = 0
    for linha in texto.splitlines():
        if linha.lstrip().startswith("```"):
            em_bloco_codigo = not em_bloco_codigo
        elif not em_bloco_codigo and linha.startswith("## "):
            quantidade += 1
    return quantidade


def reconciliar(
    metadados: list[MetadadoDocumento],
    arquivos_raw: Mapping[str, bytes],
    documentos_parquet: bytes,
    chunks_parquet: Mapping[str, bytes],
) -> dict[str, Any]:
    arquivos_esperados = {item.arquivo for item in metadados}
    arquivos_encontrados = set(arquivos_raw)
    ausentes_raw = sorted(arquivos_esperados - arquivos_encontrados)
    extras_raw = sorted(arquivos_encontrados - arquivos_esperados)
    secoes_por_doc = {
        item.doc_id: _contar_secoes_origem(arquivos_raw[item.arquivo], item.arquivo)
        for item in metadados
        if item.arquivo in arquivos_raw
    }
    documentos_origem = {item.doc_id: item for item in metadados}

    documentos = ler_parquet(documentos_parquet, "documentos.parquet")
    tabelas_chunks = ler_chunks_parquet(chunks_parquet)

    divergencias: list[str] = []
    if len(metadados) != DOCUMENTOS_ESPERADOS:
        divergencias.append(
            f"raw contém {len(metadados)} metadados; esperado {DOCUMENTOS_ESPERADOS}"
        )
    if ausentes_raw:
        divergencias.append(f"documentos ausentes em raw: {ausentes_raw}")
    if extras_raw:
        divergencias.append(f"arquivos sem metadados em raw: {extras_raw}")
    if len(secoes_por_doc) != len(metadados):
        divergencias.append("não foi possível contar seções de todos os documentos")

    ids_documentos_trusted = (
        documentos.column("doc_id").to_pylist()
        if "doc_id" in documentos.column_names
        else []
    )
    if (
        "doc_id" in documentos.column_names
        and documentos.schema.field("doc_id").type != pa.string()
    ):
        divergencias.append("trusted/documentos.doc_id não é string")
    ids_documentos_validos = [
        doc_id for doc_id in ids_documentos_trusted if isinstance(doc_id, str)
    ]
    if len(ids_documentos_validos) != len(ids_documentos_trusted):
        divergencias.append("trusted/documentos contém doc_id nulo ou inválido")
    contagem_ids_trusted = Counter(ids_documentos_validos)
    ids_origem = set(documentos_origem)
    ids_trusted = set(ids_documentos_validos)
    if ids_origem != ids_trusted:
        divergencias.append(
            "doc_id divergentes entre origem e trusted: "
            f"faltando={sorted(ids_origem - ids_trusted)}, "
            f"extras={sorted(ids_trusted - ids_origem)}"
        )
    if any(quantidade > 1 for quantidade in contagem_ids_trusted.values()):
        divergencias.append("trusted/documentos contém doc_id duplicado")

    if not set(COLUNAS_DOCUMENTOS).issubset(documentos.column_names):
        divergencias.append("schema incompleto em trusted/documentos")
    elif "doc_id" in documentos.column_names:
        linhas_trusted = {
            row["doc_id"]: row
            for row in documentos.select(list(COLUNAS_DOCUMENTOS)).to_pylist()
            if isinstance(row["doc_id"], str)
        }
        valores_origem = {
            item.doc_id: {
                "doc_id": item.doc_id,
                "titulo": item.titulo,
                "area_responsavel": item.area_responsavel,
                "vigencia_inicio": item.vigencia_inicio,
                "versao": item.versao,
                "status": item.status,
                "arquivo": item.arquivo,
            }
            for item in metadados
        }
        for doc_id in valores_origem.keys() & linhas_trusted.keys():
            for coluna in COLUNAS_DOCUMENTOS:
                if linhas_trusted[doc_id][coluna] != valores_origem[doc_id][coluna]:
                    divergencias.append(
                        f"{coluna} divergente para {doc_id}"
                    )

    secoes_trusted: Counter[str] = Counter()
    particoes_por_doc: dict[str, set[str]] = {}
    for chave, status, tabela in tabelas_chunks:
        if status not in STATUS_VALIDOS:
            divergencias.append(
                f"partição status inválida em {chave}: {status}"
            )
        if not {"doc_id", "secao"}.issubset(tabela.column_names):
            divergencias.append(f"schema incompleto em chunks/status={status}")
            continue
        if any(
            tabela.schema.field(nome).type != pa.string()
            for nome in ("doc_id", "secao")
        ):
            divergencias.append(f"tipo inválido em chunks/status={status}")
            continue
        for doc_id in tabela.column("doc_id").to_pylist():
            if not isinstance(doc_id, str):
                divergencias.append(
                    f"doc_id nulo ou inválido em chunks/status={status}"
                )
                continue
            secoes_trusted[doc_id] += 1
            particoes_por_doc.setdefault(doc_id, set()).add(status)

    total_secoes_origem = sum(secoes_por_doc.values())
    total_secoes_trusted = sum(secoes_trusted.values())
    if total_secoes_origem != SECOES_ESPERADAS:
        divergencias.append(
            f"raw contém {total_secoes_origem} seções; esperado {SECOES_ESPERADAS}"
        )
    if total_secoes_trusted != total_secoes_origem:
        divergencias.append(
            f"trusted contém {total_secoes_trusted} seções; "
            f"raw contém {total_secoes_origem}"
        )
    for doc_id, quantidade_origem in secoes_por_doc.items():
        if secoes_trusted[doc_id] != quantidade_origem:
            divergencias.append(
                f"{doc_id}: raw contém {quantidade_origem} seções; "
                f"trusted contém {secoes_trusted[doc_id]}"
            )
        status_esperado = documentos_origem[doc_id].status
        if particoes_por_doc.get(doc_id, set()) != {status_esperado}:
            divergencias.append(
                f"partição de status divergente para {doc_id}"
            )

    resultado = {
        "evento": "verificacao:reconciliacao",
        "resultado": "aprovado" if not divergencias else "falha",
        "documentos_raw": len(metadados),
        "documentos_trusted": documentos.num_rows,
        "secoes_raw": total_secoes_origem,
        "secoes_trusted": total_secoes_trusted,
        "divergencias": divergencias,
    }
    print(json.dumps(resultado, ensure_ascii=False))
    return resultado

