"""Handler da Lambda de processamento incremental."""

import json
import os
from collections.abc import Mapping
from typing import Any

import pyarrow as pa
from botocore.client import BaseClient
from botocore.exceptions import BotoCoreError, ClientError

from infra.config import NOME_PROCESSAMENTO, PIPELINE_VERSION
from src.processamento.extrair import (
    MetadadoDocumento,
    SecaoDocumento,
    extrair_secoes,
    gerar_parquet_chunks,
    gerar_parquet_documentos,
    ler_metadados_csv,
)

METADADOS_KEY = "raw/metadados.csv"
CORPUS_PREFIX = "raw/corpus/"
DOCUMENTOS_KEY = "trusted/documentos/documentos.parquet"
CHUNKS_PREFIX = "trusted/chunks/status="
CONTROLE_PREFIX = "trusted/_controle/"
_TIPO_PARQUET = "application/vnd.apache.parquet"
_TIPO_JSON = "application/json"


def _registrar(resultado: str, evento: str, detalhes: dict[str, Any]) -> None:
    print(
        json.dumps(
            {
                "evento": evento,
                "componente": NOME_PROCESSAMENTO,
                "resultado": resultado,
                "detalhes": detalhes,
            },
            ensure_ascii=False,
        )
    )


def _ler_objeto(
    s3: BaseClient,
    bucket: str,
    chave: str,
) -> tuple[bytes, str | None]:
    resposta = s3.get_object(Bucket=bucket, Key=chave)
    corpo = resposta["Body"]
    try:
        conteudo = corpo.read()
    finally:
        corpo.close()
    if not isinstance(conteudo, bytes):
        raise RuntimeError(f"O objeto S3 {chave} não retornou bytes.")
    etag = resposta.get("ETag")
    return conteudo, etag if isinstance(etag, str) else None


def _objeto_ausente(error: ClientError) -> bool:
    return error.response.get("Error", {}).get("Code") in {
        "NoSuchKey",
        "404",
        "NotFound",
    }


def _ler_metadados_s3(
    s3: BaseClient,
    bucket: str,
) -> tuple[list[MetadadoDocumento], str] | None:
    try:
        conteudo, etag = _ler_objeto(s3, bucket, METADADOS_KEY)
    except ClientError as error:
        if _objeto_ausente(error):
            return None
        raise
    if not etag:
        raise RuntimeError("metadados.csv não retornou ETag.")
    return ler_metadados_csv(conteudo), etag


def _listar_chaves(s3: BaseClient, bucket: str, prefixo: str) -> set[str]:
    paginador = s3.get_paginator("list_objects_v2")
    chaves: set[str] = set()
    for pagina in paginador.paginate(Bucket=bucket, Prefix=prefixo):
        for objeto in pagina.get("Contents", []):
            chave = objeto.get("Key")
            if isinstance(chave, str):
                chaves.add(chave)
    return chaves


def _ler_controle(s3: BaseClient, bucket: str, chave: str) -> dict[str, Any] | None:
    try:
        conteudo, _ = _ler_objeto(s3, bucket, chave)
    except ClientError as error:
        if _objeto_ausente(error):
            return None
        raise
    try:
        controle = json.loads(conteudo.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"O controle S3 {chave} contém JSON inválido.") from error
    if not isinstance(controle, Mapping):
        raise ValueError(f"O controle S3 {chave} deve ser um objeto JSON.")
    return dict(controle)


def _gravar_controle(s3: BaseClient, bucket: str, chave: str, controle: dict) -> None:
    s3.put_object(
        Bucket=bucket,
        Key=chave,
        Body=json.dumps(controle, ensure_ascii=False).encode("utf-8"),
        ContentType=_TIPO_JSON,
    )


def _processar_documento(
    s3: BaseClient,
    bucket: str,
    chave: str,
    metadado: MetadadoDocumento,
) -> str:
    resposta_head = s3.head_object(Bucket=bucket, Key=chave)
    etag = resposta_head.get("ETag")
    if not isinstance(etag, str) or not etag:
        raise RuntimeError(f"O objeto S3 {chave} não retornou ETag.")

    assinatura = {
        "etag": etag,
        "status": metadado.status,
        "pipeline_version": PIPELINE_VERSION,
    }
    chave_controle = f"{CONTROLE_PREFIX}{metadado.doc_id}.json"
    if _ler_controle(s3, bucket, chave_controle) == assinatura:
        _registrar(
            "ignorado",
            "pipeline:documento",
            {"doc_id": metadado.doc_id, "motivo": "assinatura_inalterada"},
        )
        return "ignorado"

    conteudo, etag_leitura = _ler_objeto(s3, bucket, chave)
    if etag_leitura != etag:
        raise RuntimeError(f"O objeto S3 {chave} mudou durante o processamento.")
    secoes: list[SecaoDocumento] = extrair_secoes(
        conteudo,
        metadado.doc_id,
        metadado.status,
    )
    chave_parquet = (
        f"{CHUNKS_PREFIX}{metadado.status}/{metadado.doc_id}.parquet"
    )
    s3.put_object(
        Bucket=bucket,
        Key=chave_parquet,
        Body=gerar_parquet_chunks(secoes),
        ContentType=_TIPO_PARQUET,
    )

    chaves_antigas = _listar_chaves(s3, bucket, CHUNKS_PREFIX)
    sufixo = f"/{metadado.doc_id}.parquet"
    for chave_antiga in sorted(chaves_antigas):
        if chave_antiga.endswith(sufixo) and chave_antiga != chave_parquet:
            s3.delete_object(Bucket=bucket, Key=chave_antiga)

    _gravar_controle(s3, bucket, chave_controle, assinatura)
    _registrar(
        "processado",
        "pipeline:documento",
        {
            "doc_id": metadado.doc_id,
            "status": metadado.status,
            "secoes": len(secoes),
            "etag": etag,
            "pipeline_version": PIPELINE_VERSION,
        },
    )
    return "processado"


def _processar_arquivo_metadados(
    s3: BaseClient,
    bucket: str,
    metadados: list[MetadadoDocumento],
    etag: str,
) -> dict[str, Any]:
    s3.put_object(
        Bucket=bucket,
        Key=DOCUMENTOS_KEY,
        Body=gerar_parquet_documentos(metadados),
        ContentType=_TIPO_PARQUET,
    )

    chaves_corpus = _listar_chaves(s3, bucket, CORPUS_PREFIX)
    chaves_esperadas = {f"{CORPUS_PREFIX}{item.arquivo}" for item in metadados}
    contagem = {"processado": 0, "ignorado": 0, "aguardando": 0}
    por_chave = {f"{CORPUS_PREFIX}{item.arquivo}": item for item in metadados}

    for chave in sorted(chaves_esperadas & chaves_corpus):
        resultado = _processar_documento(s3, bucket, chave, por_chave[chave])
        contagem[resultado] += 1

    ausentes = chaves_esperadas - chaves_corpus
    for chave in sorted(ausentes):
        _registrar(
            "aguardando_documento",
            "pipeline:documento",
            {"nome": chave, "motivo": "arquivo_ainda_nao_enviado"},
        )
        contagem["aguardando"] += 1

    for chave in sorted(chaves_corpus - chaves_esperadas):
        _registrar(
            "aguardando_metadados",
            "pipeline:documento",
            {"nome": chave, "motivo": "arquivo_nao_listado_no_csv"},
        )
        contagem["aguardando"] += 1

    _gravar_controle(
        s3,
        bucket,
        f"{CONTROLE_PREFIX}metadados.json",
        {"etag": etag, "pipeline_version": PIPELINE_VERSION},
    )
    _registrar(
        "concluido",
        "pipeline:metadados",
        {"documentos": len(metadados), **contagem},
    )
    return {"status": "concluido", "documentos": len(metadados), **contagem}


def _processar_evento_validado(
    s3: BaseClient,
    bucket: str,
    chave: str,
) -> dict[str, Any]:
    if chave == METADADOS_KEY:
        dados_metadados = _ler_metadados_s3(s3, bucket)
        if dados_metadados is None:
            raise RuntimeError("O evento informa metadados.csv, mas o objeto não existe.")
        metadados, etag = dados_metadados
        return _processar_arquivo_metadados(s3, bucket, metadados, etag)

    dados_metadados = _ler_metadados_s3(s3, bucket)
    if dados_metadados is None:
        _registrar(
            "aguardando_metadados",
            "pipeline:documento",
            {"nome": chave, "motivo": "metadados_csv_ausente"},
        )
        return {"status": "aguardando_metadados"}

    metadados, _ = dados_metadados
    metadado = next(
        (
            item
            for item in metadados
            if f"{CORPUS_PREFIX}{item.arquivo}" == chave
        ),
        None,
    )
    if metadado is None:
        _registrar(
            "aguardando_metadados",
            "pipeline:documento",
            {"nome": chave, "motivo": "arquivo_nao_listado_no_csv"},
        )
        return {"status": "aguardando_metadados"}

    resultado = _processar_documento(s3, bucket, chave, metadado)
    return {"status": resultado, "doc_id": metadado.doc_id}


def processar_evento_s3(
    evento: Any,
    s3: BaseClient,
    bucket_esperado: str,
) -> dict[str, Any]:
    try:
        if not isinstance(evento, Mapping):
            raise ValueError("O evento de processamento deve ser um objeto.")
        bucket = evento.get("bucket")
        chave = evento.get("key")
        if not isinstance(bucket, str) or not bucket:
            raise ValueError("O evento deve informar o bucket.")
        if bucket != bucket_esperado:
            raise ValueError("O bucket do evento não corresponde ao bucket configurado.")
        if not isinstance(chave, str) or not chave:
            raise ValueError("O evento deve informar a chave S3.")
        if chave != METADADOS_KEY and not (
            chave.startswith(CORPUS_PREFIX) and chave != CORPUS_PREFIX
        ):
            raise ValueError("A chave deve ser metadados.csv ou um objeto em raw/corpus/.")
    except ValueError as error:
        _registrar(
            "falha",
            "evento:validacao",
            {"erro": type(error).__name__},
        )
        raise

    detalhes = {"bucket": bucket, "chave": chave}
    _registrar("recebido", "lambda:ht-processamento", detalhes)
    try:
        return _processar_evento_validado(s3, bucket, chave)
    except (
        ClientError,
        BotoCoreError,
        ValueError,
        RuntimeError,
        pa.ArrowException,
    ) as error:
        codigo = (
            error.response.get("Error", {}).get("Code", "ClientError")
            if isinstance(error, ClientError)
            else type(error).__name__
        )
        _registrar(
            "falha",
            "pipeline:processamento",
            {**detalhes, "erro": codigo},
        )
        raise


def handler(event: Any, context: Any) -> dict[str, Any]:
    bucket = os.environ.get("BUCKET")
    if not bucket:
        raise RuntimeError("A variável de ambiente BUCKET não está configurada.")

    import boto3

    return processar_evento_s3(event, boto3.client("s3"), bucket)
