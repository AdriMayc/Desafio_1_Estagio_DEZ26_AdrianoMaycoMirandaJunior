import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from infra.config import PERFIL_AWS, REGIAO
from infra.iam import carregar_documentos_iam
from infra.implantar_iam import criar_papeis_lambda, main

CONTA_ID = "123456789012"
NOME_INGESTAO = "ht-ingestao-role"
NOME_PROCESSAMENTO = "ht-processamento-role"


def _papel_inexistente(**kwargs):
    raise ClientError(
        {
            "Error": {"Code": "NoSuchEntity", "Message": "Role not found"},
            "ResponseMetadata": {"HTTPStatusCode": 404},
        },
        "GetRole",
    )


def test_criar_papeis_lambda_cria_tres_papeis():
    iam = Mock()
    iam.meta.region_name = REGIAO
    iam.get_role.side_effect = _papel_inexistente
    documentos = carregar_documentos_iam(CONTA_ID)
    iam.get_role_policy.side_effect = lambda RoleName, PolicyName: {
        "PolicyDocument": json.dumps(documentos[RoleName])
    }

    papeis = criar_papeis_lambda(iam, CONTA_ID)

    assert papeis == [NOME_INGESTAO, NOME_PROCESSAMENTO, "ht-assistente-role"]
    assert [call.kwargs["RoleName"] for call in iam.create_role.call_args_list] == papeis
    assert [call.kwargs["RoleName"] for call in iam.put_role_policy.call_args_list] == papeis
    assert all(
        "bedrock:InvokeModel" not in str(call.kwargs["PolicyDocument"])
        for call in iam.put_role_policy.call_args_list
    )


def test_criar_papeis_lambda_reutiliza_papeis_proprios_sem_duplicar():
    iam = Mock()
    iam.meta.region_name = REGIAO
    documentos = carregar_documentos_iam(CONTA_ID)

    def papel_existente(RoleName):
        return {
            "Role": {
                "AssumeRolePolicyDocument": documentos["trust_lambda"],
                "Tags": [
                    {"Key": "Name", "Value": RoleName},
                    {"Key": "Project", "Value": "horizontetech"},
                ],
            }
        }

    iam.get_role.side_effect = papel_existente
    iam.list_attached_role_policies.return_value = {"AttachedPolicies": []}
    iam.list_role_policies.side_effect = lambda RoleName: {
        "PolicyNames": [f"{RoleName[:-5]}-permissions"]
    }
    iam.get_role_policy.side_effect = lambda RoleName, PolicyName: {
        "PolicyDocument": json.dumps(documentos[RoleName])
    }

    papeis = criar_papeis_lambda(iam, CONTA_ID)

    assert papeis == [NOME_INGESTAO, NOME_PROCESSAMENTO, "ht-assistente-role"]
    iam.create_role.assert_not_called()
    assert iam.put_role_policy.call_count == 3


def test_criar_papeis_lambda_recusa_papel_sem_tags_do_projeto():
    iam = Mock()
    iam.meta.region_name = REGIAO
    iam.get_role.return_value = {
        "Role": {
            "AssumeRolePolicyDocument": carregar_documentos_iam(CONTA_ID)[
                "trust_lambda"
            ],
            "Tags": [],
        }
    }

    with pytest.raises(RuntimeError, match="não está identificado"):
        criar_papeis_lambda(iam, CONTA_ID)

    iam.create_role.assert_not_called()
    iam.put_role_policy.assert_not_called()


def test_criar_papeis_lambda_recusa_papel_com_politicas_gerenciadas():
    iam = Mock()
    iam.meta.region_name = REGIAO
    iam.get_role.return_value = {
        "Role": {
            "AssumeRolePolicyDocument": carregar_documentos_iam(CONTA_ID)[
                "trust_lambda"
            ],
            "Tags": [
                {"Key": "Name", "Value": NOME_INGESTAO},
                {"Key": "Project", "Value": "horizontetech"},
            ],
        }
    }
    iam.list_attached_role_policies.return_value = {
        "AttachedPolicies": [{"PolicyName": "UnexpectedPolicy"}]
    }

    with pytest.raises(RuntimeError, match="políticas gerenciadas anexadas"):
        criar_papeis_lambda(iam, CONTA_ID)

    iam.create_role.assert_not_called()
    iam.put_role_policy.assert_not_called()


def test_criar_papeis_lambda_rejeita_conta_invalida_antes_de_chamar_aws():
    iam = Mock()
    iam.meta.region_name = REGIAO

    with pytest.raises(ValueError, match="12 dígitos"):
        criar_papeis_lambda(iam, "invalid")

    iam.get_role.assert_not_called()
    iam.create_role.assert_not_called()


def test_main_sem_flag_nao_cria_papeis(monkeypatch, capsys):
    chamadas = []

    class ClienteSTS:
        def get_caller_identity(self):
            return {"Account": CONTA_ID}

    class Sessao:
        region_name = REGIAO

        def __init__(self, profile_name):
            assert profile_name == PERFIL_AWS

        def client(self, service_name):
            chamadas.append(service_name)
            return ClienteSTS()

    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(Session=Sessao))
    monkeypatch.setattr(sys, "argv", ["implantar_iam.py"])

    main()

    assert chamadas == ["sts"]
    assert "Nenhum recurso foi criado" in capsys.readouterr().out


def test_main_rejeita_regiao_incorreta_antes_de_consultar_aws(monkeypatch):
    class Sessao:
        region_name = "us-west-2"

        def __init__(self, profile_name):
            assert profile_name == PERFIL_AWS

    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(Session=Sessao))
    monkeypatch.setattr(sys, "argv", ["implantar_iam.py"])

    with pytest.raises(ValueError, match="us-east-1"):
        main()
