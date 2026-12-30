"""Testes do pipeline; integração AWS deve ser substituída por mocks."""

import json
from unittest.mock import Mock

import boto3
import pytest
from botocore.exceptions import ClientError

from infra.config import NOME_PROCESSAMENTO
from src.ingestao.handler import handler, processar_evento_s3

BUCKET = "ht-datalake-123456789012"


def _registro_s3(
    chave: str = "raw/corpus/politica.md",
    bucket: str = BUCKET,
    event_name: str = "ObjectCreated:Put",
) -> dict:
    return {
        "eventSource": "aws:s3",
        "eventName": event_name,
        "eventTime": "2026-12-28T15:00:00.000Z",
        "s3": {
            "bucket": {"name": bucket},
            "object": {
                "key": chave,
                "size": 128,
                "eTag": "etag-de-teste",
            },
        },
    }


def test_ingestao_registra_metadados_e_invoca_processamento_assincronamente(capsys):
    cliente_lambda = Mock()
    cliente_lambda.invoke.return_value = {"StatusCode": 202}
    evento = {
        "Records": [
            _registro_s3("raw/corpus/Politica+de+F%C3%A9rias.md"),
            _registro_s3("raw/metadados.csv"),
        ]
    }

    resultado = processar_evento_s3(evento, cliente_lambda, BUCKET)

    assert resultado == {"invocacoes_aceitas": 2}
    assert cliente_lambda.invoke.call_count == 2
    primeira_chamada = cliente_lambda.invoke.call_args_list[0].kwargs
    assert primeira_chamada["FunctionName"] == NOME_PROCESSAMENTO
    assert primeira_chamada["InvocationType"] == "Event"
    assert json.loads(primeira_chamada["Payload"]) == {
        "bucket": BUCKET,
        "key": "raw/corpus/Politica de Férias.md",
    }

    logs = [json.loads(linha) for linha in capsys.readouterr().out.splitlines()]
    assert logs[0]["detalhes"] == {
        "bucket": BUCKET,
        "nome": "raw/corpus/Politica de Férias.md",
        "tipo_evento": "ObjectCreated:Put",
        "tamanho": 128,
        "data_hora": "2026-12-28T15:00:00.000Z",
        "etag": "etag-de-teste",
    }
    assert logs[1]["resultado"] == "invocacao_aceita"
    assert logs[-1]["detalhes"]["nome"] == "raw/metadados.csv"


@pytest.mark.parametrize(
    ("registro", "bucket_esperado", "erro"),
    [
        (_registro_s3(bucket="outro-bucket"), BUCKET, "não corresponde"),
        (_registro_s3(chave="trusted/documentos.parquet"), BUCKET, "raw/"),
        (_registro_s3(event_name="ObjectRemoved:Delete"), BUCKET, "ObjectCreated"),
        (_registro_s3(), "ht-datalake-999999999999", "não corresponde"),
    ],
)
def test_ingestao_rejeita_registros_fora_do_escopo(
    registro,
    bucket_esperado,
    erro,
):
    cliente_lambda = Mock()

    with pytest.raises(ValueError, match=erro):
        processar_evento_s3({"Records": [registro]}, cliente_lambda, bucket_esperado)

    cliente_lambda.invoke.assert_not_called()


@pytest.mark.parametrize("evento", [{}, {"Records": []}, {"Records": "inválido"}])
def test_ingestao_rejeita_evento_sem_registros(evento):
    with pytest.raises(ValueError, match="ao menos um registro"):
        processar_evento_s3(evento, Mock(), BUCKET)


def test_ingestao_propaga_falha_ao_invocar_processamento(capsys):
    cliente_lambda = Mock()
    cliente_lambda.invoke.side_effect = ClientError(
        {
            "Error": {"Code": "AccessDenied", "Message": "Denied"},
            "ResponseMetadata": {"HTTPStatusCode": 403},
        },
        "Invoke",
    )

    with pytest.raises(ClientError, match="Denied"):
        processar_evento_s3(
            {"Records": [_registro_s3()]},
            cliente_lambda,
            BUCKET,
        )

    logs = [json.loads(linha) for linha in capsys.readouterr().out.splitlines()]
    assert logs[-1]["resultado"] == "falha"
    assert logs[-1]["detalhes"]["erro"] == "AccessDenied"


def test_ingestao_falha_se_invocacao_assincrona_nao_for_aceita(capsys):
    cliente_lambda = Mock()
    cliente_lambda.invoke.return_value = {"StatusCode": 200}

    with pytest.raises(RuntimeError, match="não foi aceita"):
        processar_evento_s3(
            {"Records": [_registro_s3()]},
            cliente_lambda,
            BUCKET,
        )

    logs = [json.loads(linha) for linha in capsys.readouterr().out.splitlines()]
    assert logs[-1]["resultado"] == "falha"
    assert logs[-1]["detalhes"]["status_code"] == 200


def test_ingestao_valida_todos_os_registros_antes_de_invocar(capsys):
    cliente_lambda = Mock()
    evento = {
        "Records": [
            _registro_s3(),
            _registro_s3(chave="trusted/fora-do-prefixo.parquet"),
        ]
    }

    with pytest.raises(ValueError, match="raw/"):
        processar_evento_s3(evento, cliente_lambda, BUCKET)

    cliente_lambda.invoke.assert_not_called()
    assert capsys.readouterr().out == ""


def test_handler_usa_bucket_configurado_e_cliente_lambda(monkeypatch):
    cliente_lambda = Mock()
    cliente_lambda.invoke.return_value = {"StatusCode": 202}
    monkeypatch.setenv("BUCKET", BUCKET)
    monkeypatch.setattr(
        boto3,
        "client",
        lambda nome_servico: cliente_lambda if nome_servico == "lambda" else None,
    )

    resultado = handler({"Records": [_registro_s3()]}, None)

    assert resultado == {"invocacoes_aceitas": 1}
    cliente_lambda.invoke.assert_called_once()


def test_handler_exige_variavel_bucket(monkeypatch):
    monkeypatch.delenv("BUCKET", raising=False)
    cliente_aws = Mock()
    monkeypatch.setattr(boto3, "client", cliente_aws)

    with pytest.raises(RuntimeError, match="BUCKET"):
        handler({"Records": [_registro_s3()]}, None)

    cliente_aws.assert_not_called()
