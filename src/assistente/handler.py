"""Handler da Lambda assistente."""

import os
from collections.abc import Mapping
from functools import partial
from typing import Any

import boto3
from botocore.client import BaseClient
from botocore.exceptions import BotoCoreError, ClientError

from infra.config import (
    CORPUS_PREFIX,
    METADADOS_KEY,
    NOME_ASSISTENTE,
    REGIAO,
)
from src.assistente.buscar import configurar_indice
from src.assistente.indexar import criar_chunks, criar_documentos
from src.assistente.responder import responder, validar_pergunta
from src.observabilidade import registrar_evento
from src.processamento.metadados import ler_metadados_csv

_registrar = partial(registrar_evento, NOME_ASSISTENTE)
_CACHE_ASSINATURA: tuple[str, str, tuple[tuple[str, str], ...]] | None = None
_CACHE_TITULOS: dict[str, str] = {}


def _ler_body(resposta: Mapping[str, Any]) -> bytes:
    body = resposta.get("Body")
    if body is None or not hasattr(body, "read"):
        raise RuntimeError("O S3 retornou um objeto sem conteúdo legível.")
    try:
        conteudo = body.read()
    finally:
        fechar = getattr(body, "close", None)
        if callable(fechar):
            fechar()
    if not isinstance(conteudo, bytes):
        raise RuntimeError("O S3 retornou conteúdo em formato inválido.")
    return conteudo


def _listar_etags(s3: BaseClient, bucket: str) -> dict[str, str]:
    etags: dict[str, str] = {}
    paginador = s3.get_paginator("list_objects_v2")
    for pagina in paginador.paginate(Bucket=bucket, Prefix=CORPUS_PREFIX):
        for item in pagina.get("Contents", []):
            chave = item.get("Key")
            etag = item.get("ETag")
            if isinstance(chave, str) and isinstance(etag, str):
                etags[chave] = etag
    return etags


def _carregar_indice(s3: BaseClient, bucket: str) -> dict[str, str]:
    global _CACHE_ASSINATURA, _CACHE_TITULOS

    resposta_metadados = s3.get_object(Bucket=bucket, Key=METADADOS_KEY)
    conteudo_metadados = _ler_body(resposta_metadados)
    etag_metadados = resposta_metadados.get("ETag")
    if not isinstance(etag_metadados, str) or not etag_metadados:
        raise RuntimeError("metadados.csv não retornou ETag.")
    etags_corpus = _listar_etags(s3, bucket)
    assinatura = (bucket, etag_metadados, tuple(sorted(etags_corpus.items())))
    if _CACHE_ASSINATURA == assinatura:
        return _CACHE_TITULOS

    metadados = ler_metadados_csv(conteudo_metadados)
    chaves_esperadas = tuple(
        sorted(f"{CORPUS_PREFIX}{item.arquivo}" for item in metadados)
    )
    ausentes = [chave for chave in chaves_esperadas if chave not in etags_corpus]
    if ausentes:
        raise FileNotFoundError(
            f"Faltam {len(ausentes)} documentos do corpus no S3."
        )

    conteudos: dict[str, bytes] = {}
    for metadado in metadados:
        chave = f"{CORPUS_PREFIX}{metadado.arquivo}"
        resposta = s3.get_object(Bucket=bucket, Key=chave)
        conteudo = _ler_body(resposta)
        if resposta.get("ETag") != etags_corpus[chave]:
            raise RuntimeError(f"O documento {metadado.arquivo} mudou durante a leitura.")
        conteudos[metadado.arquivo] = conteudo

    if s3.head_object(Bucket=bucket, Key=METADADOS_KEY).get("ETag") != etag_metadados:
        raise RuntimeError("Os metadados mudaram durante a leitura do corpus.")
    documentos, titulos = criar_documentos(metadados, conteudos)
    chunks = criar_chunks(documentos)
    quantidade_chunks, tamanho_vocabulario = configurar_indice(chunks)

    _CACHE_ASSINATURA = assinatura
    _CACHE_TITULOS = titulos
    _registrar(
        "concluido",
        "assistente:indice",
        {
            "documentos": len(metadados),
            "chunks": quantidade_chunks,
            "vocabulario": tamanho_vocabulario,
        },
    )
    return _CACHE_TITULOS


def _validar_evento(event: object) -> tuple[str, str]:
    if not isinstance(event, Mapping):
        raise ValueError("O evento deve ser um objeto JSON.")
    pergunta = validar_pergunta(event.get("pergunta"))
    modo = event.get("modo")
    if not isinstance(modo, str) or modo not in {"extrativo", "gerado"}:
        raise ValueError("modo deve ser 'extrativo' ou 'gerado'.")
    return pergunta, modo


def _processar_validado(
    pergunta: str,
    modo: str,
    s3: BaseClient,
    bucket: str,
    cliente_bedrock: BaseClient | None,
) -> str:
    try:
        titulos = _carregar_indice(s3, bucket)
    except (BotoCoreError, ClientError, FileNotFoundError, RuntimeError, ValueError) as error:
        _registrar(
            "falha",
            "assistente:indice",
            {"erro": type(error).__name__},
        )
        raise

    return responder(pergunta, modo, titulos, cliente_bedrock)


def processar_pergunta(
    event: object,
    s3: BaseClient,
    bucket: str,
    cliente_bedrock: BaseClient | None = None,
) -> str:
    pergunta, modo = _validar_evento(event)
    if not isinstance(bucket, str) or not bucket.strip():
        raise ValueError("BUCKET deve ser configurado.")
    return _processar_validado(pergunta, modo, s3, bucket, cliente_bedrock)


def handler(event: object, _context: object) -> str:
    try:
        pergunta, modo = _validar_evento(event)
    except ValueError as error:
        _registrar(
            "falha",
            "assistente:entrada",
            {"erro": str(error)},
        )
        raise
    bucket = os.environ.get("BUCKET")
    if not bucket:
        _registrar("falha", "assistente:entrada", {"erro": "BUCKET ausente"})
        raise RuntimeError("A variável de ambiente BUCKET não está configurada.")

    cliente_s3 = boto3.client("s3")
    cliente_bedrock = (
        boto3.client("bedrock-runtime", region_name=REGIAO)
        if modo == "gerado" or "GUARDRAIL" in os.environ
        else None
    )
    return _processar_validado(pergunta, modo, cliente_s3, bucket, cliente_bedrock)
