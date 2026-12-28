import base64
import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from infra.config import (
    ARQUITETURA_LAMBDA,
    MEMORIA_INGESTAO_MB,
    MEMORIA_PROCESSAMENTO_MB,
    NOME_INGESTAO,
    NOME_PROCESSAMENTO,
    RUNTIME_LAMBDA,
    TIMEOUT_INGESTAO_SEGUNDOS,
    TIMEOUT_PROCESSAMENTO_SEGUNDOS,
)
from infra.implantar_lambdas import (
    _carregar_pacotes,
    _configuracao_notificacao_atualizada,
    _configuracoes_funcoes,
    _criar_ou_atualizar_funcao,
    _garantir_grupo_logs,
    _garantir_permissao_s3,
    _permissao_existente_corresponde,
    _validar_retencao_logs,
    main,
    provisionar_lambdas,
)


def _criar_zip_fake(diretorio, nome, arquitetura, incluir_pyarrow):
    caminho = diretorio / f"{nome}-{arquitetura}.zip"
    arquivos = {
        "infra/config.py": b"REGIAO = 'us-east-1'\n",
        "src/__init__.py": b"",
    }
    if nome == NOME_INGESTAO:
        arquivos.update(
            {
                "src/ingestao/__init__.py": b"",
                "src/ingestao/handler.py": b"def handler(event, context): pass\n",
            }
        )
    else:
        arquivos.update(
            {
                "src/processamento/__init__.py": b"",
                "src/processamento/extrair.py": b"",
                "src/processamento/handler.py": b"def handler(event, context): pass\n",
            }
        )
    if incluir_pyarrow:
        sufixo = "x86_64" if arquitetura == "x86_64" else "aarch64"
        arquivos.update(
            {
                "pyarrow/__init__.py": b"",
                f"pyarrow/_core.cpython-313-{sufixo}-linux-gnu.so": b"native",
            }
        )
    with zipfile.ZipFile(caminho, "w", zipfile.ZIP_DEFLATED) as pacote:
        for nome_arquivo, conteudo in arquivos.items():
            pacote.writestr(nome_arquivo, conteudo)
    return caminho


def _criar_pacotes_fake(diretorio, arquitetura="x86_64"):
    diretorio.mkdir(parents=True, exist_ok=True)
    _criar_zip_fake(diretorio, NOME_INGESTAO, arquitetura, False)
    _criar_zip_fake(diretorio, NOME_PROCESSAMENTO, arquitetura, True)


def _erro_aws(codigo, operacao):
    return ClientError(
        {
            "Error": {"Code": codigo, "Message": codigo},
            "ResponseMetadata": {"HTTPStatusCode": 404},
        },
        operacao,
    )


def test_configuracoes_usa_runtime_papeis_e_limites_propostos():
    funcoes = _configuracoes_funcoes(ARQUITETURA_LAMBDA, Path("dist/lambda"))

    assert [funcao.nome for funcao in funcoes] == [
        NOME_INGESTAO,
        NOME_PROCESSAMENTO,
    ]
    assert funcoes[0].handler == "src.ingestao.handler.handler"
    assert funcoes[0].memoria_mb == MEMORIA_INGESTAO_MB == 128
    assert funcoes[0].timeout_segundos == TIMEOUT_INGESTAO_SEGUNDOS == 30
    assert funcoes[1].handler == "src.processamento.handler.handler"
    assert funcoes[1].memoria_mb == MEMORIA_PROCESSAMENTO_MB == 512
    assert funcoes[1].timeout_segundos == TIMEOUT_PROCESSAMENTO_SEGUNDOS == 60
    assert all(funcao.caminho_zip.parent == Path("dist/lambda") for funcao in funcoes)
    assert RUNTIME_LAMBDA == "python3.13"


@pytest.mark.parametrize("dias", [1, 7, 14, 30, 365])
def test_validar_retencao_logs_aceita_valores_cloudwatch(dias):
    _validar_retencao_logs(dias)


@pytest.mark.parametrize("dias", [None, 0, 2, 8, 9999, True, 7.0])
def test_validar_retencao_logs_exige_valor_explicito_aceito(dias):
    with pytest.raises(ValueError, match="Informe explicitamente"):
        _validar_retencao_logs(dias)


@pytest.mark.parametrize("arquitetura", ["x86_64", "arm64"])
def test_carregar_pacotes_valida_handler_e_pyarrow_por_funcao(
    tmp_path,
    arquitetura,
):
    _criar_pacotes_fake(tmp_path, arquitetura)

    pacotes = _carregar_pacotes(arquitetura, tmp_path)

    assert set(pacotes) == {NOME_INGESTAO, NOME_PROCESSAMENTO}
    with zipfile.ZipFile(io.BytesIO(pacotes[NOME_INGESTAO])) as pacote_ingestao:
        assert "src/ingestao/handler.py" in pacote_ingestao.namelist()
        assert not any(
            nome.startswith("pyarrow/") for nome in pacote_ingestao.namelist()
        )
    with zipfile.ZipFile(io.BytesIO(pacotes[NOME_PROCESSAMENTO])) as pacote_processamento:
        assert "pyarrow/__init__.py" in pacote_processamento.namelist()


def test_carregar_pacotes_rejeita_zip_sem_handler(tmp_path):
    _criar_pacotes_fake(tmp_path)
    caminho = tmp_path / f"{NOME_INGESTAO}-x86_64.zip"
    with zipfile.ZipFile(caminho, "w") as pacote:
        pacote.writestr("src/other.py", "value = 1")

    with pytest.raises(RuntimeError, match="não contém o handler"):
        _carregar_pacotes("x86_64", tmp_path)


def test_carregar_pacotes_rejeita_pyarrow_de_arquitetura_diferente(tmp_path):
    _criar_pacotes_fake(tmp_path, "arm64")
    (tmp_path / f"{NOME_INGESTAO}-arm64.zip").rename(
        tmp_path / f"{NOME_INGESTAO}-x86_64.zip"
    )
    (tmp_path / f"{NOME_PROCESSAMENTO}-arm64.zip").rename(
        tmp_path / f"{NOME_PROCESSAMENTO}-x86_64.zip"
    )

    with pytest.raises(RuntimeError, match="para x86_64"):
        _carregar_pacotes("x86_64", tmp_path)


def test_notificacao_s3_adiciona_filtro_raw_preservando_destinos_existentes():
    atual = {
        "QueueConfigurations": [
            {
                "Id": "other-queue",
                "QueueArn": "arn:aws:sqs:us-east-1:123456789012:queue",
                "Events": ["s3:ObjectCreated:Put"],
                "Filter": {
                    "Key": {"FilterRules": [{"Name": "prefix", "Value": "other/"}]}
                },
            }
        ],
        "EventBridgeConfiguration": {},
        "ResponseMetadata": {"HTTPStatusCode": 200},
    }

    atualizada, mudou = _configuracao_notificacao_atualizada(
        atual,
        "arn:aws:lambda:us-east-1:123456789012:function:ht-ingestao",
    )

    assert mudou is True
    assert "ResponseMetadata" not in atualizada
    assert atualizada["QueueConfigurations"] == atual["QueueConfigurations"]
    assert atualizada["EventBridgeConfiguration"] == {}
    notificacao = atualizada["LambdaFunctionConfigurations"][0]
    assert notificacao["Events"] == ["s3:ObjectCreated:*"]
    assert notificacao["Filter"]["Key"]["FilterRules"] == [
        {"Name": "prefix", "Value": "raw/"}
    ]


def test_notificacao_s3_idempotente_nao_cria_duplicata():
    arn = "arn:aws:lambda:us-east-1:123456789012:function:ht-ingestao"
    atual = {
        "LambdaFunctionConfigurations": [
            {
                "Id": "existing-project-rule",
                "LambdaFunctionArn": arn,
                "Events": ["s3:ObjectCreated:*"],
                "Filter": {
                    "Key": {"FilterRules": [{"Name": "prefix", "Value": "raw/"}]}
                },
            }
        ]
    }

    atualizada, mudou = _configuracao_notificacao_atualizada(atual, arn)

    assert mudou is False
    assert atualizada == atual
    assert len(atualizada["LambdaFunctionConfigurations"]) == 1


@pytest.mark.parametrize(
    "tipo",
    [
        "LambdaFunctionConfigurations",
        "QueueConfigurations",
        "TopicConfigurations",
    ],
)
def test_notificacao_s3_recusa_prefixo_objectcreated_sobreposto(tipo):
    atual = {
        tipo: [
            {
                "Id": "existing-rule",
                "LambdaFunctionArn": "arn:aws:lambda:us-east-1:123:function:other",
                "QueueArn": "arn:aws:sqs:us-east-1:123:other",
                "TopicArn": "arn:aws:sns:us-east-1:123:other",
                "Events": ["s3:ObjectCreated:Put"],
                "Filter": {
                    "Key": {"FilterRules": [{"Name": "prefix", "Value": "raw/in/"}]}
                },
            }
        ]
    }

    with pytest.raises(RuntimeError, match="sobreposto"):
        _configuracao_notificacao_atualizada(
            atual,
            "arn:aws:lambda:us-east-1:123:function:ht-ingestao",
        )


def test_grupo_logs_novo_recebe_tags_e_retencao_explicita():
    logs = Mock()

    _garantir_grupo_logs(logs, NOME_INGESTAO, 7)

    logs.create_log_group.assert_called_once_with(
        logGroupName="/aws/lambda/ht-ingestao",
        tags={"Name": "/aws/lambda/ht-ingestao", "Project": "horizontetech"},
    )
    logs.put_retention_policy.assert_called_once_with(
        logGroupName="/aws/lambda/ht-ingestao",
        retentionInDays=7,
    )
    logs.list_tags_log_group.assert_not_called()


def test_grupo_logs_existente_sem_tag_do_projeto_nao_e_alterado():
    logs = Mock()
    logs.create_log_group.side_effect = _erro_aws(
        "ResourceAlreadyExistsException",
        "CreateLogGroup",
    )
    logs.list_tags_log_group.return_value = {"tags": {"Project": "outro"}}

    with pytest.raises(RuntimeError, match="não será alterado"):
        _garantir_grupo_logs(logs, NOME_INGESTAO, 14)

    logs.put_retention_policy.assert_not_called()


def test_permissao_existente_so_e_aceita_com_escopo_exato():
    statement = {
        "Effect": "Allow",
        "Principal": {"Service": "s3.amazonaws.com"},
        "Action": "lambda:InvokeFunction",
        "Condition": {
            "ArnLike": {"AWS:SourceArn": "arn:aws:s3:::ht-datalake-123456789012"},
            "StringEquals": {"AWS:SourceAccount": "123456789012"},
        },
    }

    assert _permissao_existente_corresponde(
        statement,
        "arn:aws:s3:::ht-datalake-123456789012",
        "123456789012",
    )
    assert not _permissao_existente_corresponde(
        statement,
        "arn:aws:s3:::another-bucket",
        "123456789012",
    )


def test_permissao_s3_existente_com_escopo_igual_e_idempotente():
    cliente_lambda = Mock()
    cliente_lambda.add_permission.side_effect = _erro_aws(
        "ResourceConflictException",
        "AddPermission",
    )
    cliente_lambda.get_policy.return_value = {
        "Policy": json.dumps(
            {
                "Statement": [
                    {
                        "Sid": "allow-s3-raw-created",
                        "Effect": "Allow",
                        "Principal": {"Service": "s3.amazonaws.com"},
                        "Action": "lambda:InvokeFunction",
                        "Condition": {
                            "ArnLike": {
                                "AWS:SourceArn": (
                                    "arn:aws:s3:::ht-datalake-123456789012"
                                )
                            },
                            "StringEquals": {
                                "AWS:SourceAccount": "123456789012"
                            },
                        },
                    }
                ]
            }
        )
    }

    _garantir_permissao_s3(
        cliente_lambda,
        NOME_INGESTAO,
        "ht-datalake-123456789012",
        "123456789012",
    )

    cliente_lambda.get_policy.assert_called_once_with(FunctionName=NOME_INGESTAO)


def test_criar_funcao_define_runtime_arquitetura_bucket_e_tags():
    cliente_lambda = Mock()
    cliente_lambda.get_function.side_effect = _erro_aws(
        "ResourceNotFoundException",
        "GetFunction",
    )
    cliente_lambda.create_function.return_value = {
        "Configuration": {
            "FunctionArn": "arn:aws:lambda:us-east-1:123:function:ht-processamento"
        }
    }
    definicao = _configuracoes_funcoes("x86_64", Path("dist/lambda"))[1]

    arn = _criar_ou_atualizar_funcao(
        cliente_lambda,
        definicao,
        "arn:aws:iam::123456789012:role/ht-processamento-role",
        "ht-datalake-123456789012",
        "x86_64",
        b"zip-bytes",
    )

    chamada = cliente_lambda.create_function.call_args.kwargs
    assert chamada["Runtime"] == "python3.13"
    assert chamada["Architectures"] == ["x86_64"]
    assert chamada["Environment"] == {
        "Variables": {"BUCKET": "ht-datalake-123456789012"}
    }
    assert chamada["MemorySize"] == MEMORIA_PROCESSAMENTO_MB
    assert chamada["Timeout"] == TIMEOUT_PROCESSAMENTO_SEGUNDOS
    assert chamada["Tags"] == {
        "Name": NOME_PROCESSAMENTO,
        "Project": "horizontetech",
    }
    assert arn.endswith(":function:ht-processamento")
    cliente_lambda.get_waiter.assert_called_once_with("function_active_v2")


def test_funcao_existente_igual_nao_recebe_atualizacoes():
    cliente_lambda = Mock()
    definicao = _configuracoes_funcoes("x86_64", Path("dist/lambda"))[0]
    codigo_zip = b"existing-zip"
    codigo_sha256 = base64.b64encode(hashlib.sha256(codigo_zip).digest()).decode(
        "ascii"
    )
    cliente_lambda.get_function.return_value = {
        "Tags": {"Name": definicao.nome, "Project": "horizontetech"},
        "Configuration": {
            "CodeSha256": codigo_sha256,
            "Runtime": RUNTIME_LAMBDA,
            "Role": "arn:aws:iam::123456789012:role/ht-ingestao-role",
            "Handler": definicao.handler,
            "Timeout": definicao.timeout_segundos,
            "MemorySize": definicao.memoria_mb,
            "Environment": {"Variables": {"BUCKET": "ht-datalake-123456789012"}},
            "Architectures": ["x86_64"],
            "PackageType": "Zip",
            "FunctionArn": "arn:aws:lambda:us-east-1:123:function:ht-ingestao",
        },
    }

    arn = _criar_ou_atualizar_funcao(
        cliente_lambda,
        definicao,
        "arn:aws:iam::123456789012:role/ht-ingestao-role",
        "ht-datalake-123456789012",
        "x86_64",
        codigo_zip,
    )

    cliente_lambda.update_function_code.assert_not_called()
    cliente_lambda.update_function_configuration.assert_not_called()
    assert arn.endswith(":function:ht-ingestao")


def test_provisiona_pipeline_com_roles_logs_permissao_e_evento_restritos(tmp_path):
    conta_id = "123456789012"
    bucket = f"ht-datalake-{conta_id}"
    _criar_pacotes_fake(tmp_path)

    cliente_lambda = Mock()

    def funcao_ausente(FunctionName):
        raise _erro_aws("ResourceNotFoundException", "GetFunction")

    cliente_lambda.get_function.side_effect = funcao_ausente
    cliente_lambda.create_function.side_effect = lambda FunctionName, **kwargs: {
        "Configuration": {
            "FunctionArn": (
                f"arn:aws:lambda:us-east-1:{conta_id}:function:{FunctionName}"
            )
        }
    }

    iam = Mock()

    def papel_existente(RoleName):
        return {
            "Role": {
                "Arn": f"arn:aws:iam::{conta_id}:role/{RoleName}",
                "Tags": [
                    {"Key": "Name", "Value": RoleName},
                    {"Key": "Project", "Value": "horizontetech"},
                ],
            }
        }

    iam.get_role.side_effect = papel_existente
    logs = Mock()
    s3 = Mock()
    s3.get_bucket_location.return_value = {"LocationConstraint": None}
    s3.get_bucket_tagging.return_value = {
        "TagSet": [
            {"Key": "Name", "Value": bucket},
            {"Key": "Project", "Value": "horizontetech"},
        ]
    }
    s3.get_bucket_notification_configuration.return_value = {}

    resultado = provisionar_lambdas(
        cliente_lambda,
        logs,
        iam,
        s3,
        conta_id,
        bucket,
        "x86_64",
        tmp_path,
        7,
    )

    assert set(resultado) == {NOME_INGESTAO, NOME_PROCESSAMENTO}
    assert [
        chamada.kwargs["FunctionName"]
        for chamada in cliente_lambda.create_function.call_args_list
    ] == [NOME_PROCESSAMENTO, NOME_INGESTAO]
    assert logs.put_retention_policy.call_count == 2
    cliente_lambda.add_permission.assert_called_once_with(
        FunctionName=NOME_INGESTAO,
        StatementId="allow-s3-raw-created",
        Action="lambda:InvokeFunction",
        Principal="s3.amazonaws.com",
        SourceArn=f"arn:aws:s3:::{bucket}",
        SourceAccount=conta_id,
    )
    notification = s3.put_bucket_notification_configuration.call_args.kwargs[
        "NotificationConfiguration"
    ]["LambdaFunctionConfigurations"][0]
    assert notification["LambdaFunctionArn"] == resultado[NOME_INGESTAO]
    assert notification["Filter"]["Key"]["FilterRules"] == [
        {"Name": "prefix", "Value": "raw/"}
    ]


def test_main_sem_aplicar_valida_local_sem_importar_boto3(monkeypatch, capsys):
    chamada = []
    monkeypatch.setattr(
        "infra.implantar_lambdas._carregar_pacotes",
        lambda arquitetura, diretorio: chamada.append((arquitetura, diretorio)) or {},
    )
    monkeypatch.setattr(sys, "argv", ["implantar_lambdas.py"])

    main()

    assert chamada == [
        (ARQUITETURA_LAMBDA, Path(__file__).resolve().parents[1] / "dist" / "lambda")
    ]
    assert "Nenhuma chamada AWS foi feita" in capsys.readouterr().out


def test_main_exige_retencao_antes_de_importar_boto3(monkeypatch):
    carregou_pacotes = []
    monkeypatch.setattr(
        "infra.implantar_lambdas._carregar_pacotes",
        lambda *args: carregou_pacotes.append(args) or {},
    )
    monkeypatch.setattr(sys, "argv", ["implantar_lambdas.py", "--aplicar"])
    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace())

    with pytest.raises(SystemExit) as erro:
        main()

    assert erro.value.code == 2
    assert carregou_pacotes == []


def test_provisionador_rejeita_bucket_de_outra_conta_antes_de_chamar_aws(
    tmp_path,
):
    s3 = Mock()
    _criar_pacotes_fake(tmp_path)

    with pytest.raises(ValueError, match="não corresponde"):
        provisionar_lambdas(
            Mock(),
            Mock(),
            Mock(),
            s3,
            "123456789012",
            "another-bucket",
            "x86_64",
            tmp_path,
            14,
        )

    s3.get_bucket_location.assert_not_called()
