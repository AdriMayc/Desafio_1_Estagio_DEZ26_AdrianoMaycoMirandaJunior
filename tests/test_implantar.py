import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import ClientError
from botocore.stub import ANY, Stubber

from infra.config import PERFIL_AWS, REGIAO
from infra.implantar import criar_bucket, main, validar_contexto


def test_validar_contexto_retorna_bucket_da_conta():
    identidade = {"Account": "123456789012", "Arn": "arn:aws:iam::123456789012:role/test"}

    assert validar_contexto(identidade, REGIAO) == "ht-datalake-123456789012"


@pytest.mark.parametrize("regiao", [None, "us-west-2"])
def test_validar_contexto_rejeita_regiao_incorreta(regiao):
    identidade = {"Account": "123456789012"}

    with pytest.raises(ValueError, match="us-east-1"):
        validar_contexto(identidade, regiao)


def test_validar_contexto_rejeita_identidade_sem_conta():
    with pytest.raises(ValueError, match="não contém o ID da conta"):
        validar_contexto({}, REGIAO)


def test_main_consulta_sts_sem_criar_recursos(monkeypatch, capsys):
    chamadas = []

    class ClienteSTS:
        def get_caller_identity(self):
            chamadas.append("get_caller_identity")
            return {
                "Account": "123456789012",
                "Arn": "arn:aws:iam::123456789012:role/test",
            }

    class Sessao:
        region_name = REGIAO

        def __init__(self, profile_name):
            assert profile_name == PERFIL_AWS

        def client(self, service_name):
            chamadas.append(service_name)
            return ClienteSTS()

    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(Session=Sessao))
    monkeypatch.setattr(sys, "argv", ["implantar.py"])

    main()

    assert chamadas == ["sts", "get_caller_identity"]
    assert "Nenhum recurso foi criado" in capsys.readouterr().out


def test_main_nao_consulta_sts_quando_regiao_incorreta(monkeypatch):
    class Sessao:
        region_name = "us-west-2"

        def __init__(self, profile_name):
            pass

    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(Session=Sessao))
    monkeypatch.setattr(sys, "argv", ["implantar.py"])

    with pytest.raises(ValueError, match="us-east-1"):
        main()


def test_main_cria_bucket_somente_com_flag_explicita(monkeypatch, capsys):
    s3 = Mock()
    s3.meta.region_name = REGIAO
    s3.head_bucket.side_effect = ClientError({"Error": {"Code": "404"}, "ResponseMetadata": {"HTTPStatusCode": 404}}, "HeadBucket")

    class ClienteSTS:
        def get_caller_identity(self):
            return {"Account": "123456789012", "Arn": "arn:aws:iam::123456789012:role/test"}

    class Sessao:
        region_name = REGIAO

        def __init__(self, profile_name):
            assert profile_name == PERFIL_AWS

        def client(self, service_name):
            if service_name == "sts":
                return ClienteSTS()
            return s3

    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(Session=Sessao))
    monkeypatch.setattr(sys, "argv", ["implantar.py", "--criar-bucket"])

    main()

    s3.create_bucket.assert_called_once_with(Bucket="ht-datalake-123456789012")
    assert "Configuração do bucket concluída" in capsys.readouterr().out


def test_criar_bucket_aplica_controles_de_seguranca_e_expiracao():
    s3 = Mock()
    s3.meta.region_name = REGIAO
    s3.head_bucket.side_effect = ClientError({"Error": {"Code": "404"}, "ResponseMetadata": {"HTTPStatusCode": 404}}, "HeadBucket")

    bucket = criar_bucket(s3, "123456789012")

    assert bucket == "ht-datalake-123456789012"
    s3.create_bucket.assert_called_once_with(Bucket=bucket)
    s3.put_bucket_tagging.assert_called_once()
    assert s3.put_bucket_tagging.call_args.kwargs["Tagging"]["TagSet"] == [
        {"Key": "Name", "Value": bucket},
        {"Key": "Project", "Value": "horizontetech"},
    ]

    bloqueio = s3.put_public_access_block.call_args.kwargs
    assert all(bloqueio["PublicAccessBlockConfiguration"].values())

    criptografia = s3.put_bucket_encryption.call_args.kwargs
    assert (
        criptografia["ServerSideEncryptionConfiguration"]["Rules"][0][
            "ApplyServerSideEncryptionByDefault"
        ]["SSEAlgorithm"]
        == "AES256"
    )

    politica = json.loads(s3.put_bucket_policy.call_args.kwargs["Policy"])
    regra_tls = politica["Statement"][0]
    assert regra_tls["Effect"] == "Deny"
    assert regra_tls["Resource"] == [
        f"arn:aws:s3:::{bucket}",
        f"arn:aws:s3:::{bucket}/*",
    ]
    assert regra_tls["Condition"]["Bool"]["aws:SecureTransport"] == "false"

    regra_expiracao = s3.put_bucket_lifecycle_configuration.call_args.kwargs[
        "LifecycleConfiguration"
    ]["Rules"][0]
    assert regra_expiracao["Filter"]["Prefix"] == "refined/athena-results/"
    assert regra_expiracao["Expiration"]["Days"] == 14


def test_criar_bucket_reutiliza_bucket_proprio_apenas_com_tags_e_regiao_do_projeto():
    s3 = Mock()
    s3.meta.region_name = REGIAO
    s3.get_bucket_location.return_value = {"LocationConstraint": None}
    s3.get_bucket_tagging.return_value = {
        "TagSet": [
            {"Key": "Name", "Value": "ht-datalake-123456789012"},
            {"Key": "Project", "Value": "horizontetech"},
        ]
    }

    configurar_controles(s3)
    criar_bucket(s3, "123456789012")
    s3.head_bucket.assert_called_once_with(
        Bucket="ht-datalake-123456789012", ExpectedBucketOwner="123456789012"
    )
    s3.create_bucket.assert_not_called()
    s3.put_bucket_tagging.assert_not_called()
    s3.put_public_access_block.assert_not_called()
    s3.put_bucket_policy.assert_not_called()
    s3.put_bucket_lifecycle_configuration.assert_not_called()


def test_criar_bucket_recusa_bucket_existente_de_outra_regiao():
    s3 = Mock()
    s3.meta.region_name = REGIAO
    s3.get_bucket_location.return_value = {"LocationConstraint": "us-west-2"}

    with pytest.raises(RuntimeError, match="não será alterado"):
        criar_bucket(s3, "123456789012")

    s3.put_public_access_block.assert_not_called()


def test_criar_bucket_recusa_bucket_existente_sem_tag_do_projeto():
    s3 = Mock()
    s3.meta.region_name = REGIAO
    s3.get_bucket_location.return_value = {"LocationConstraint": None}
    s3.get_bucket_tagging.return_value = {
        "TagSet": [{"Key": "Project", "Value": "outro-projeto"}]
    }

    with pytest.raises(RuntimeError, match="não está identificado"):
        criar_bucket(s3, "123456789012")

    s3.put_public_access_block.assert_not_called()


def test_criar_bucket_rejeita_cliente_s3_em_regiao_incorreta():
    s3 = Mock()
    s3.meta.region_name = "us-west-2"

    with pytest.raises(ValueError, match="us-east-1"):
        criar_bucket(s3, "123456789012")

    s3.create_bucket.assert_not_called()


def test_criar_bucket_usa_operacoes_s3_validas_sem_rede():
    import boto3

    conta_id = "123456789012"
    bucket = f"ht-datalake-{conta_id}"
    s3 = boto3.client(
        "s3",
        region_name=REGIAO,
        config=Config(signature_version=UNSIGNED),
    )

    with Stubber(s3) as stubber:
        stubber.add_client_error("head_bucket", "404", http_status_code=404,
                                 expected_params={"Bucket": bucket, "ExpectedBucketOwner": conta_id})
        stubber.add_response(
            "create_bucket",
            {"Location": f"/{bucket}"},
            {"Bucket": bucket},
        )
        stubber.add_response(
            "put_bucket_tagging",
            {},
            {
                "Bucket": bucket, "ExpectedBucketOwner": conta_id,
                "Tagging": {
                    "TagSet": [
                        {"Key": "Name", "Value": bucket},
                        {"Key": "Project", "Value": "horizontetech"},
                    ]
                },
            },
        )
        stubber.add_response(
            "put_public_access_block",
            {},
            {
                "Bucket": bucket, "ExpectedBucketOwner": conta_id,
                "PublicAccessBlockConfiguration": {
                    "BlockPublicAcls": True,
                    "IgnorePublicAcls": True,
                    "BlockPublicPolicy": True,
                    "RestrictPublicBuckets": True,
                },
            },
        )
        stubber.add_response(
            "put_bucket_ownership_controls",
            {},
            {
                "Bucket": bucket, "ExpectedBucketOwner": conta_id,
                "OwnershipControls": {
                    "Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}],
                },
            },
        )
        stubber.add_response(
            "put_bucket_encryption",
            {},
            {
                "Bucket": bucket, "ExpectedBucketOwner": conta_id,
                "ServerSideEncryptionConfiguration": {
                    "Rules": [
                        {
                            "ApplyServerSideEncryptionByDefault": {
                                "SSEAlgorithm": "AES256",
                            }
                        }
                    ]
                },
            },
        )
        stubber.add_response(
            "put_bucket_policy",
            {},
            {"Bucket": bucket, "ExpectedBucketOwner": conta_id, "Policy": ANY},
        )
        stubber.add_response(
            "put_bucket_lifecycle_configuration",
            {},
            {
                "Bucket": bucket, "ExpectedBucketOwner": conta_id,
                "LifecycleConfiguration": {
                    "Rules": [
                        {
                            "ID": "expire-athena-results-after-14-days",
                            "Filter": {"Prefix": "refined/athena-results/"},
                            "Status": "Enabled",
                            "Expiration": {"Days": 14},
                        }
                    ]
                },
            },
        )

        assert criar_bucket(s3, conta_id) == bucket


def configurar_controles(s3):
    from infra.implantar import _politica_tls, _BLOQUEIO, _PROPRIEDADE, _AES, _CICLO

    s3.get_public_access_block.return_value = {"PublicAccessBlockConfiguration": _BLOQUEIO}
    s3.get_bucket_ownership_controls.return_value = {"OwnershipControls": _PROPRIEDADE}
    s3.get_bucket_encryption.return_value = {
        "ServerSideEncryptionConfiguration": {"Rules": [{"ApplyServerSideEncryptionByDefault": _AES}]}
    }
    s3.get_bucket_policy.return_value = {"Policy": json.dumps(_politica_tls("ht-datalake-123456789012"))}
    s3.get_bucket_lifecycle_configuration.return_value = _CICLO


@pytest.mark.parametrize("codigo", ["403", "AccessDenied", "301", "500"])
def test_existencia_ou_proprietario_incerto_impede_criacao(codigo):
    s3 = Mock()
    s3.meta.region_name = REGIAO
    s3.head_bucket.side_effect = ClientError(
        {"Error": {"Code": codigo}, "ResponseMetadata": {"HTTPStatusCode": 403}}, "HeadBucket"
    )
    with pytest.raises(ClientError):
        criar_bucket(s3, "123456789012")
    assert len(s3.method_calls) == 1


@pytest.mark.parametrize("campo", ["politica", "ciclo", "criptografia"])
def test_nao_sobrescreve_configuracao_desconhecida(campo):
    s3 = Mock()
    s3.meta.region_name = REGIAO
    configurar_controles(s3)
    s3.get_bucket_location.return_value = {}
    s3.get_bucket_tagging.return_value = {"TagSet": [
        {"Key": "Project", "Value": "horizontetech"},
        {"Key": "Name", "Value": "ht-datalake-123456789012"},
    ]}
    if campo == "politica":
        s3.get_bucket_policy.return_value = {"Policy": "{}"}
    elif campo == "ciclo":
        s3.get_bucket_lifecycle_configuration.return_value = {"Rules": [{"ID": "outra"}]}
    else:
        s3.get_bucket_encryption.return_value = {"ServerSideEncryptionConfiguration": {"Rules": []}}
    with pytest.raises(RuntimeError, match="divergente"):
        criar_bucket(s3, "123456789012")
    assert all(c[0].startswith(("get_", "head_")) for c in s3.method_calls)


def test_reutilizacao_s3_somente_leitura_e_conta_obrigatoria():
    import boto3
    from infra.implantar import _politica_tls, _BLOQUEIO, _PROPRIEDADE, _AES, _CICLO

    conta = "123456789012"
    bucket = f"ht-datalake-{conta}"
    alvo = {"Bucket": bucket, "ExpectedBucketOwner": conta}
    cliente = boto3.client("s3", region_name=REGIAO, config=Config(signature_version=UNSIGNED))
    with Stubber(cliente) as sdk:
        sdk.add_response("head_bucket", {}, alvo)
        sdk.add_response("get_bucket_location", {}, alvo)
        sdk.add_response("get_bucket_tagging", {"TagSet": [
            {"Key": "Project", "Value": "horizontetech"},
            {"Key": "Name", "Value": bucket},
        ]}, alvo)
        sdk.add_response("get_public_access_block", {"PublicAccessBlockConfiguration": _BLOQUEIO}, alvo)
        sdk.add_response("get_bucket_ownership_controls", {"OwnershipControls": _PROPRIEDADE}, alvo)
        sdk.add_response("get_bucket_encryption", {
            "ServerSideEncryptionConfiguration": {
                "Rules": [{"ApplyServerSideEncryptionByDefault": _AES, "BucketKeyEnabled": False}]
            }
        }, alvo)
        sdk.add_response("get_bucket_policy", {"Policy": json.dumps(_politica_tls(bucket))}, alvo)
        sdk.add_response("get_bucket_lifecycle_configuration", _CICLO, alvo)
        assert criar_bucket(cliente, conta) == bucket
        sdk.assert_no_pending_responses()
