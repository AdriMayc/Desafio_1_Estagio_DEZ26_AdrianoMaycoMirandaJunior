"""Handler da Lambda de ingestão dos eventos S3."""

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote_plus

from botocore.client import BaseClient
from botocore.exceptions import BotoCoreError, ClientError

from infra.config import NOME_INGESTAO, NOME_PROCESSAMENTO


@dataclass(frozen=True)
class RegistroS3:
    bucket: str
    chave: str
    tamanho: int
    data_hora: str
    etag: str
    nome_evento: str


def _texto_obrigatorio(valor: Any, campo: str) -> str:
    if not isinstance(valor, str) or not valor:
        raise ValueError(f"O campo {campo} deve ser um texto não vazio.")
    return valor


def _ler_registro_s3(
    registro: Any,
    bucket_esperado: str,
) -> RegistroS3:
    if not isinstance(registro, Mapping):
        raise ValueError("Cada registro do evento deve ser um objeto.")
    if registro.get("eventSource") != "aws:s3":
        raise ValueError("O registro não foi gerado pelo Amazon S3.")

    nome_evento = _texto_obrigatorio(registro.get("eventName"), "eventName")
    if not nome_evento.startswith("ObjectCreated:"):
        raise ValueError("A Lambda aceita somente eventos S3 ObjectCreated.")

    data_hora = _texto_obrigatorio(registro.get("eventTime"), "eventTime")
    dados_s3 = registro.get("s3")
    if not isinstance(dados_s3, Mapping):
        raise ValueError("O evento não contém os dados S3.")

    dados_bucket = dados_s3.get("bucket")
    dados_objeto = dados_s3.get("object")
    if not isinstance(dados_bucket, Mapping) or not isinstance(dados_objeto, Mapping):
        raise ValueError("O evento não contém bucket e objeto S3 válidos.")

    bucket = _texto_obrigatorio(dados_bucket.get("name"), "s3.bucket.name")
    if bucket != bucket_esperado:
        raise ValueError("O bucket do evento não corresponde ao bucket configurado.")

    chave_codificada = _texto_obrigatorio(dados_objeto.get("key"), "s3.object.key")
    try:
        chave = unquote_plus(chave_codificada, encoding="utf-8", errors="strict")
    except UnicodeDecodeError as error:
        raise ValueError("A chave S3 não contém uma codificação UTF-8 válida.") from error
    if not chave.startswith("raw/"):
        raise ValueError("A Lambda aceita objetos somente sob o prefixo raw/.")

    tamanho = dados_objeto.get("size")
    if isinstance(tamanho, bool) or not isinstance(tamanho, int) or tamanho < 0:
        raise ValueError("O tamanho do objeto S3 deve ser um inteiro não negativo.")

    etag = _texto_obrigatorio(dados_objeto.get("eTag"), "s3.object.eTag")
    return RegistroS3(
        bucket=bucket,
        chave=chave,
        tamanho=tamanho,
        data_hora=data_hora,
        etag=etag,
        nome_evento=nome_evento,
    )


def _registrar(resultado: str, evento: str, detalhes: dict[str, Any]) -> None:
    print(
        json.dumps(
            {
                "evento": evento,
                "componente": NOME_INGESTAO,
                "resultado": resultado,
                "detalhes": detalhes,
            },
            ensure_ascii=False,
        )
    )


def processar_evento_s3(
    evento: Any,
    cliente_lambda: BaseClient,
    bucket_esperado: str,
) -> dict[str, int]:
    if not isinstance(evento, Mapping):
        raise ValueError("O evento Lambda deve ser um objeto.")

    registros = evento.get("Records")
    if not isinstance(registros, list) or not registros:
        raise ValueError("O evento S3 deve conter ao menos um registro.")

    registros_s3 = [
        _ler_registro_s3(registro, bucket_esperado) for registro in registros
    ]

    for registro in registros_s3:
        detalhes = {
            "bucket": registro.bucket,
            "nome": registro.chave,
            "tipo_evento": registro.nome_evento,
            "tamanho": registro.tamanho,
            "data_hora": registro.data_hora,
            "etag": registro.etag,
        }
        _registrar("recebido", "s3:ObjectCreated", detalhes)

        payload = {"bucket": registro.bucket, "key": registro.chave}
        try:
            resposta = cliente_lambda.invoke(
                FunctionName=NOME_PROCESSAMENTO,
                InvocationType="Event",
                Payload=json.dumps(payload).encode("utf-8"),
            )
        except (ClientError, BotoCoreError) as error:
            codigo_erro = (
                error.response.get("Error", {}).get("Code", "ClientError")
                if isinstance(error, ClientError)
                else type(error).__name__
            )
            _registrar(
                "falha",
                "lambda:InvokeFunction",
                {**detalhes, "erro": codigo_erro},
            )
            raise

        status_code = (
            resposta.get("StatusCode") if isinstance(resposta, Mapping) else None
        )
        if status_code != 202:
            _registrar(
                "falha",
                "lambda:InvokeFunction",
                {**detalhes, "status_code": status_code},
            )
            raise RuntimeError(
                "A invocação assíncrona de ht-processamento não foi aceita."
            )

        _registrar(
            "invocacao_aceita",
            "lambda:InvokeFunction",
            {**detalhes, "status_code": status_code},
        )

    return {"invocacoes_aceitas": len(registros_s3)}


def handler(event: Any, context: Any) -> dict[str, int]:
    bucket_esperado = os.environ.get("BUCKET")
    if not bucket_esperado:
        raise RuntimeError("A variável de ambiente BUCKET não está configurada.")

    import boto3

    cliente_lambda = boto3.client("lambda")
    return processar_evento_s3(event, cliente_lambda, bucket_esperado)
