"""Regressões do parecer, com SDK e corpus locais."""
import base64
import csv
import hashlib
import io
import json
from pathlib import Path
from unittest.mock import Mock

import boto3
import pytest
from botocore.stub import ANY, Stubber
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import ClientError

from src.verificacao import avaliar

from infra import implantar_lambdas as deploy
from src.assistente import buscar, indexar, responder
from src.processamento import handler as processamento
from src.verificacao.reconciliar import reconciliar
from test_processamento import FakeS3

ROOT = Path(__file__).resolve().parents[1]
BUCKET = "ht-datalake-123456789012"
ARN = "arn:aws:lambda:us-east-1:123456789012:function:ht-ingestao"
ROLE = "arn:aws:iam::123456789012:role/ht-ingestao-role"
CODE = b"offline"
META = (ROOT / "metadados.csv").read_bytes()
DOCS = {p.name: p.read_bytes() for p in (ROOT / "corpus").glob("*.md")}
with (ROOT / "perguntas_gabarito.csv").open(encoding="utf-8", newline="") as f:
    CASES = list(csv.DictReader(f))


@pytest.fixture
def cliente(monkeypatch):
    monkeypatch.setattr(deploy, "_esperar_lambda", lambda *args, **kwargs: None)
    return sdk_local("lambda")


def implantar(cliente):
    definicao = next(d for d in deploy._configuracoes_funcoes("x86_64", ROOT)
                     if d.nome == "ht-ingestao")
    return deploy._criar_ou_atualizar_funcao(
        cliente, definicao, ROLE, BUCKET, "x86_64", CODE
    )


def test_criacao_retorna_arn_do_sdk(cliente):
    with Stubber(cliente) as sdk:
        sdk.add_client_error("get_function", "ResourceNotFoundException")
        sdk.add_response("create_function", {"FunctionArn": ARN})
        assert implantar(cliente) == ARN
        sdk.assert_no_pending_responses()


def test_alteracao_de_timeout_respeita_sdk(cliente):
    atual = {
        "FunctionArn": ARN, "FunctionName": "ht-ingestao",
        "Runtime": "python3.13", "Handler": "src.ingestao.handler.handler",
        "Architectures": ["x86_64"], "MemorySize": 128, "Timeout": 25,
        "Environment": {"Variables": {"BUCKET": BUCKET}}, "Role": ROLE,
        "CodeSha256": base64.b64encode(hashlib.sha256(CODE).digest()).decode(),
    }
    with Stubber(cliente) as sdk:
        sdk.add_response("get_function", {
            "Configuration": atual,
            "Tags": {"Project": "horizontetech", "Name": "ht-ingestao"},
        })
        sdk.add_response("update_function_configuration", {"FunctionArn": ARN})
        assert implantar(cliente) == ARN
        sdk.assert_no_pending_responses()


def test_reenvio_reconstroi_parquet_ausente():
    s3 = FakeS3({f"raw/corpus/{nome}": valor for nome, valor in DOCS.items()})
    s3.objetos[processamento.METADADOS_KEY] = META

    def enviar(key):
        processamento.processar_evento_s3({"bucket": BUCKET, "key": key}, s3, BUCKET)

    enviar(processamento.METADADOS_KEY)
    key = "trusted/chunks/status=vigente/POL-005.parquet"
    del s3.objetos[key]  # Somente no dicionário do S3 simulado.
    enviar("raw/corpus/POL-005_trabalho_hibrido_v2.md")
    chunks = {k: v for k, v in s3.objetos.items() if k.startswith("trusted/chunks/")}
    resultado = reconciliar(processamento.ler_metadados_csv(META), DOCS,
                            s3.objetos[processamento.DOCUMENTOS_KEY], chunks)
    assert resultado["secoes_trusted"] == 46
    assert resultado["resultado"] == "aprovado"


@pytest.mark.parametrize("caso", CASES, ids=[p["pergunta_id"] for p in CASES])
def test_gabarito_e_contrato_dos_dois_modos(caso):
    documentos, titulos = indexar.criar_documentos(processamento.ler_metadados_csv(META), DOCS)
    buscar.configurar_indice(indexar.criar_chunks(documentos))
    modelo = Mock()
    modelo.converse.return_value = {
        "output": {"message": {"content": [{"text": "Texto simulado."}]}},
        "usage": {"inputTokens": 30, "outputTokens": 4}, "stopReason": "end_turn",
    }
    pergunta = caso["pergunta"]
    campos = []
    for modo in ("extrativo", "gerado"):
        linhas = responder.responder(pergunta, modo, titulos, modelo).splitlines()
        assert [x.split(": ", 1)[0] for x in linhas] == [
            "PERGUNTA", "RESPOSTA", "FONTE", "SCORE", "STATUS"
        ]
        campos.append(dict(x.split(": ", 1) for x in linhas))
    a, b = campos
    for nome in ("PERGUNTA", "FONTE", "SCORE", "STATUS"):
        assert a[nome] == b[nome]
    assert a["PERGUNTA"] == pergunta
    if caso["doc_esperado"] == "nao_encontrado":
        assert a == b
        assert a["STATUS"] == "nao_encontrado" and a["FONTE"] == "nenhuma"
        modelo.converse.assert_not_called()
    else:
        assert a["STATUS"] == "encontrado"
        assert a["FONTE"].startswith(caso["doc_esperado"] + " | ")
        assert a["FONTE"].endswith("Seção: " + caso["secao_esperada"])
        assert b["RESPOSTA"] == "Texto simulado."
        modelo.converse.assert_called_once()

def sdk_local(servico):
    return boto3.client(servico, region_name="us-east-1", config=Config(signature_version=UNSIGNED))


def test_mudanca_arquitetura_mesmo_hash_atualiza_apenas_codigo(cliente):
    atual = {
        "FunctionArn": ARN, "Runtime": "python3.13", "Handler": "src.ingestao.handler.handler",
        "Role": ROLE, "Architectures": ["arm64"], "Timeout": 30, "MemorySize": 128,
        "Environment": {"Variables": {"BUCKET": BUCKET}},
        "CodeSha256": base64.b64encode(hashlib.sha256(CODE).digest()).decode(),
    }
    with Stubber(cliente) as sdk:
        sdk.add_response("get_function", {
            "Configuration": atual,
            "Tags": {"Project": "horizontetech", "Name": "ht-ingestao"},
        })
        sdk.add_response("update_function_code", {"FunctionArn": ARN}, {
            "FunctionName": "ht-ingestao", "ZipFile": CODE,
            "Publish": False, "Architectures": ["x86_64"],
        })
        assert implantar(cliente) == ARN
        sdk.assert_no_pending_responses()


def test_assistente_criado_e_atualizado_via_s3_sem_reenviar_artefato(cliente, monkeypatch):
    monkeypatch.setattr(deploy, "LIMITE_ZIP_BYTES", len(CODE) - 1)
    funcao = deploy._configuracoes_funcoes("x86_64", ROOT)[2]
    arn = ARN.replace("ingestao", "assistente")
    papel = ROLE.replace("ingestao", "assistente")
    hash_zip = hashlib.sha256(CODE)
    checksum = base64.b64encode(hash_zip.digest()).decode()
    chave = f"artefatos/ht-assistente/{hash_zip.hexdigest()}.zip"
    alvo = {"Bucket": BUCKET, "Key": chave, "ExpectedBucketOwner": "123456789012"}
    origem = {"S3Bucket": BUCKET, "S3Key": chave, "S3ObjectVersion": "v1"}
    resposta = {"ChecksumSHA256": checksum, "VersionId": "v1"}
    tags = {"Project": "horizontetech", "Name": funcao.nome}
    config = {
        "FunctionName": funcao.nome, "Role": papel, "Architectures": ["x86_64"],
        "Runtime": "python3.13", "Handler": funcao.handler, "Timeout": 60, "MemorySize": 512,
        "Environment": {"Variables": {"BUCKET": BUCKET, "MODEL_ID": "amazon.nova-lite-v1:0"}},
    }
    s3 = sdk_local("s3")
    with Stubber(s3) as objetos, Stubber(cliente) as sdk:
        sdk.add_client_error("get_function", "ResourceNotFoundException")
        objetos.add_client_error("head_object", "404", http_status_code=404,
                                 expected_params={**alvo, "ChecksumMode": "ENABLED"})
        objetos.add_response("put_object", resposta, {
            **alvo, "Body": CODE, "ChecksumSHA256": checksum, "IfNoneMatch": "*",
        })
        sdk.add_response("create_function", {"FunctionArn": arn}, {
            **config, "Code": origem, "Tags": tags, "Publish": False, "Description": ANY,
        })
        sdk.add_response("get_function", {
            "Configuration": {**config, "FunctionArn": arn, "CodeSha256": "antigo"}, "Tags": tags,
        })
        objetos.add_response("head_object", resposta, {**alvo, "ChecksumMode": "ENABLED"})
        sdk.add_response("update_function_code", {"FunctionArn": arn}, {
            "FunctionName": funcao.nome, **origem, "Architectures": ["x86_64"], "Publish": False,
        })
        for _ in range(2):
            assert deploy._criar_ou_atualizar_funcao(
                cliente, funcao, papel, BUCKET, "x86_64", CODE, s3
            ) == arn
        objetos.assert_no_pending_responses()
        sdk.assert_no_pending_responses()


def test_artefato_acima_do_limite_nao_sobrescreve_chave_desconhecida():
    s3 = Mock()
    s3.head_object.return_value = {"ChecksumSHA256": "inesperado"}
    codigo = bytes(deploy.LIMITE_ZIP_BYTES + 1)
    checksum = base64.b64encode(hashlib.sha256(codigo).digest()).decode()
    with pytest.raises(RuntimeError, match="Checksum"):
        deploy._origem_codigo(s3, BUCKET, "ht-assistente", codigo, checksum)
    s3.head_object.side_effect = ClientError({"Error": {"Code": "403"}}, "HeadObject")
    with pytest.raises(ClientError):
        deploy._origem_codigo(s3, BUCKET, "ht-assistente", codigo, checksum)
    s3.put_object.assert_not_called()


def test_converse_sdk_truncamento_e_negativa(capsys):
    modelo = sdk_local("bedrock-runtime")
    resposta = {
        "output": {"message": {"role": "assistant", "content": [{"text": "Texto."}]}},
        "usage": {"inputTokens": 30, "outputTokens": 4, "totalTokens": 34},
        "metrics": {"latencyMs": 100}, "stopReason": "end_turn",
    }
    with Stubber(modelo) as sdk:
        sdk.add_response("converse", resposta)
        assert responder.gerar_resposta_bedrock("Pergunta", "Trecho", modelo) == "Texto."
        sdk.add_response("converse", {**resposta, "stopReason": "max_tokens"})
        with pytest.raises(RuntimeError, match="incompleta"):
            responder.gerar_resposta_bedrock("Pergunta", "Trecho", modelo)
        sdk.add_client_error("converse", "AccessDeniedException", "mensagem confidencial")
        with pytest.raises(ClientError):
            responder.gerar_resposta_bedrock("Pergunta", "Trecho", modelo)
        sdk.assert_no_pending_responses()
    logs = capsys.readouterr().out
    assert "mensagem confidencial" not in logs and "Trecho" not in logs
    assert "max_tokens" in logs and "AccessDeniedException" in logs


@pytest.mark.parametrize("resposta", [
    None, {}, {"usage": {"inputTokens": True, "outputTokens": 1}},
    {"usage": {"inputTokens": 1, "outputTokens": 1}, "stopReason": "end_turn",
     "output": {"message": {"content": [{"text": " "}]}}},
    {"usage": {"inputTokens": 1, "outputTokens": 1}, "stopReason": "end_turn",
     "output": {"message": {"content": [{"text": "ok"}, {"toolUse": {}}]}}},
])
def test_converse_invalido_nao_fabrica_resposta(resposta):
    modelo = Mock()
    modelo.converse.return_value = resposta
    with pytest.raises(RuntimeError):
        responder.gerar_resposta_bedrock("Pergunta", "Trecho", modelo)


@pytest.mark.parametrize("indice, status, fonte", [
    (0, "encontrado", "POL-002 | Férias | Seção: Venda de dias"),
    (0, "encontrado", "POL-005 | Outra | Seção: Como solicitar"),
    (0, "nao_encontrado", "nenhuma"),
    (9, "encontrado", "POL-003 | Benefícios | Seção: Vale-refeição"),
    (9, "nao_encontrado", "nenhuma"),
])
def test_avaliacao_rejeita_erro_comum_aos_dois_modos(indice, status, fonte):
    with pytest.raises(RuntimeError, match=CASES[indice]["pergunta_id"]):
        avaliar._validar_gabarito(
            CASES[indice], {"STATUS": status, "FONTE": fonte, "RESPOSTA": "Resposta incorreta"}
        )


def test_relatorio_simulado_e_contrato_invoke(cliente, tmp_path):
    caminho = tmp_path / "comparacao.csv"
    avaliar.avaliar(caminho, 0.06, 0.24)
    with caminho.open(encoding="utf8", newline="") as f:
        linhas = list(csv.DictReader(f))
    assert len(linhas) == 10
    assert all(l["execucao"] == "SIMULAÇÃO" and not l["fidelidade_humana"] for l in linhas)
    assert all(float(l["custo_inferencia_usd"]) > 0 for l in linhas[:-1])
    assert float(linhas[-1]["custo_inferencia_usd"]) == 0
    assert linhas[-1]["saida_extrativo"] == linhas[-1]["saida_gerado"]
    with Stubber(cliente) as sdk:
        for i, linha in enumerate(linhas):
            for modo in (avaliar.MODOS if i % 2 == 0 else reversed(avaliar.MODOS)):
                pergunta = linha["pergunta"]
                logs = [{"evento": "assistente:responder", "resultado": "concluido", "detalhes": {}}]
                if modo == "gerado" and i != 9:
                    logs.append({"evento": "bedrock:converse", "resultado": "concluido",
                                 "detalhes": {"tokens_entrada": 10, "tokens_saida": 1}})
                buffer = "\n".join(map(json.dumps, logs)).encode()
                sdk.add_response("invoke", {
                    "StatusCode": 200,
                    "Payload": io.BytesIO(json.dumps(linha["saida_" + modo]).encode()),
                    "LogResult": base64.b64encode(buffer).decode(),
                }, {
                    "FunctionName": "ht-assistente", "InvocationType": "RequestResponse",
                    "LogType": "Tail",
                    "Payload": json.dumps({"pergunta": pergunta, "modo": modo}).encode(),
                })
        avaliar.avaliar(tmp_path / "stub.csv", 0.06, 0.24, cliente)
        sdk.assert_no_pending_responses()


def test_sdk_logs_e_notificacao_s3():
    logs = sdk_local("logs")
    s3 = sdk_local("s3")
    grupo = "/aws/lambda/ht-ingestao"
    alvo = {"Bucket": BUCKET, "ExpectedBucketOwner": "123456789012"}
    with Stubber(logs) as sdk, Stubber(s3) as objetos:
        sdk.add_response("create_log_group", {}, {
            "logGroupName": grupo, "tags": {"Name": grupo, "Project": "horizontetech"},
        })
        sdk.add_response("put_retention_policy", {}, {"logGroupName": grupo, "retentionInDays": 7})
        deploy._garantir_grupo_logs(logs, "ht-ingestao", 7)
        objetos.add_response("get_bucket_notification_configuration", {}, alvo)
        objetos.add_response("put_bucket_notification_configuration", {}, {
            **alvo, "NotificationConfiguration": ANY,
        })
        deploy._garantir_notificacao_s3(s3, BUCKET, ARN, "123456789012")
        sdk.assert_no_pending_responses()
        objetos.assert_no_pending_responses()


def test_sdk_cria_tres_papeis_e_confere_politicas():
    from datetime import datetime, timezone
    from infra.implantar_iam import criar_papeis_lambda
    from infra.iam import carregar_documentos_iam

    iam = sdk_local("iam")
    conta = "123456789012"
    modelo = "amazon.nova-lite-v1:0"
    docs = carregar_documentos_iam(conta, modelo)
    nomes = [n for n in docs if n.endswith("-role")]
    with Stubber(iam) as sdk:
        for nome in nomes:
            sdk.add_client_error("get_role", "NoSuchEntity", expected_params={"RoleName": nome})
        for nome in nomes:
            sdk.add_response("create_role", {"Role": {
                "RoleName": nome, "Path": "/", "RoleId": "A" * 21,
                "Arn": f"arn:aws:iam::{conta}:role/{nome}", "CreateDate": datetime.now(timezone.utc),
            }})
            alvo = {"RoleName": nome, "PolicyName": nome[:-5] + "-permissions"}
            politica = {**alvo, "PolicyDocument": json.dumps(docs[nome])}
            sdk.add_response("put_role_policy", {}, politica)
            sdk.add_response("get_role_policy", politica, alvo)
        assert criar_papeis_lambda(iam, conta, modelo) == nomes
        sdk.assert_no_pending_responses()


@pytest.mark.parametrize("score, chamadas", [(0.29999, 0), (0.30, 1)])
def test_limiar_antes_do_arredondamento(monkeypatch, score, chamadas):
    import pandas as pd

    linha = {"doc_id": "POL-001", "titulo do documento": "Título", "seção": "Teste",
             "texto da seção": "Trecho", "score": score}
    monkeypatch.setattr(responder, "buscar", Mock(return_value=pd.DataFrame([linha])))
    modelo = Mock()
    modelo.converse.return_value = {
        "output": {"message": {"content": [{"text": "Exemplo."}]}},
        "usage": {"inputTokens": 10, "outputTokens": 2}, "stopReason": "end_turn",
    }
    texto = responder.responder("Trecho", "gerado", {}, modelo)
    assert "SCORE: 0.30" in texto
    assert modelo.converse.call_count == chamadas
