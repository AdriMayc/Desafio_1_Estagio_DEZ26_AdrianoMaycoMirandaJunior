"""Prepare or explicitly provision the two S3 pipeline Lambda functions."""

import argparse
import base64
import hashlib
import json
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from botocore.client import BaseClient
from botocore.exceptions import ClientError

from infra.config import (
    ARQUITETURA_LAMBDA,
    MEMORIA_INGESTAO_MB,
    MEMORIA_PROCESSAMENTO_MB,
    NOME_INGESTAO,
    NOME_PROCESSAMENTO,
    PERFIL_AWS,
    REGIAO,
    RUNTIME_LAMBDA,
    TIMEOUT_INGESTAO_SEGUNDOS,
    TIMEOUT_PROCESSAMENTO_SEGUNDOS,
    VERSAO_PYTHON_LAMBDA,
    nome_bucket,
)
from infra.empacotar_lambdas import LIMITE_ZIP_BYTES, PLATAFORMAS_LINUX
from infra.implantar import validar_bucket_existente, validar_regiao

_PROJETO = "horizontetech"
_NOTIFICACAO_ID = "ht-ingestao-raw-created"
_EVENTOS_CRIACAO = ["s3:ObjectCreated:*"]
_RETENCOES_LOGS_PERMITIDAS = {
    1,
    3,
    5,
    7,
    14,
    30,
    60,
    90,
    120,
    150,
    180,
    365,
    400,
    545,
    731,
    1096,
    1827,
    2192,
    2557,
    2922,
    3288,
    3653,
}


@dataclass(frozen=True)
class ConfiguracaoFuncao:
    nome: str
    papel: str
    handler: str
    memoria_mb: int
    timeout_segundos: int
    caminho_zip: Path


def _configuracoes_funcoes(
    arquitetura: str,
    diretorio_pacotes: Path,
) -> tuple[ConfiguracaoFuncao, ConfiguracaoFuncao]:
    if arquitetura not in PLATAFORMAS_LINUX:
        raise ValueError("A arquitetura deve ser 'x86_64' ou 'arm64'.")
    return (
        ConfiguracaoFuncao(
            nome=NOME_INGESTAO,
            papel=f"{NOME_INGESTAO}-role",
            handler="src.ingestao.handler.handler",
            memoria_mb=MEMORIA_INGESTAO_MB,
            timeout_segundos=TIMEOUT_INGESTAO_SEGUNDOS,
            caminho_zip=diretorio_pacotes / f"{NOME_INGESTAO}-{arquitetura}.zip",
        ),
        ConfiguracaoFuncao(
            nome=NOME_PROCESSAMENTO,
            papel=f"{NOME_PROCESSAMENTO}-role",
            handler="src.processamento.handler.handler",
            memoria_mb=MEMORIA_PROCESSAMENTO_MB,
            timeout_segundos=TIMEOUT_PROCESSAMENTO_SEGUNDOS,
            caminho_zip=diretorio_pacotes / f"{NOME_PROCESSAMENTO}-{arquitetura}.zip",
        ),
    )


def _validar_retencao_logs(dias: int | None) -> None:
    if (
        not isinstance(dias, int)
        or isinstance(dias, bool)
        or dias not in _RETENCOES_LOGS_PERMITIDAS
    ):
        valores = ", ".join(str(valor) for valor in sorted(_RETENCOES_LOGS_PERMITIDAS))
        raise ValueError(
            "Informe explicitamente --retencao-logs-dias com um valor aceito "
            f"pelo CloudWatch Logs: {valores}."
        )


def _carregar_pacotes(
    arquitetura: str,
    diretorio_pacotes: Path,
) -> dict[str, bytes]:
    definicoes = _configuracoes_funcoes(arquitetura, diretorio_pacotes)
    pacotes: dict[str, bytes] = {}
    for definicao in definicoes:
        caminho = definicao.caminho_zip
        if not caminho.is_file():
            raise FileNotFoundError(f"Pacote Lambda ausente: {caminho}")
        tamanho = caminho.stat().st_size
        if tamanho > LIMITE_ZIP_BYTES:
            raise ValueError(
                f"{caminho.name} tem {tamanho} bytes e excede o limite de "
                f"upload direto de {LIMITE_ZIP_BYTES}; este provisionador não "
                "faz upload para S3."
            )
        try:
            with zipfile.ZipFile(caminho) as pacote:
                corrompido = pacote.testzip()
                if corrompido:
                    raise RuntimeError(
                        f"Arquivo corrompido em {caminho.name}: {corrompido}"
                    )
                nomes = set(pacote.namelist())
        except zipfile.BadZipFile as error:
            raise RuntimeError(f"Pacote inválido: {caminho}") from error

        modulo = definicao.handler.rsplit(".", 1)[0].replace(".", "/") + ".py"
        if modulo not in nomes:
            raise RuntimeError(
                f"{caminho.name} não contém o handler {definicao.handler}."
            )
        tem_pyarrow = any(nome.startswith("pyarrow/") for nome in nomes)
        if definicao.nome == NOME_INGESTAO and tem_pyarrow:
            raise RuntimeError("O pacote de ingestão não deve conter PyArrow.")
        if definicao.nome == NOME_PROCESSAMENTO:
            if not tem_pyarrow:
                raise RuntimeError(
                    "O pacote de processamento precisa conter PyArrow."
                )
            sufixo = {
                "x86_64": "x86_64-linux-gnu.so",
                "arm64": "aarch64-linux-gnu.so",
            }[arquitetura]
            if not any(
                nome.lower().endswith(sufixo) and "cpython-313" in nome.lower()
                for nome in nomes
            ):
                raise RuntimeError(
                    f"{caminho.name} não contém PyArrow Linux/Python 3.13 "
                    f"para {arquitetura}."
                )
        pacotes[definicao.nome] = caminho.read_bytes()
    return pacotes


def _validar_papel(iam: BaseClient, nome_papel: str) -> str:
    papel = iam.get_role(RoleName=nome_papel).get("Role", {})
    tags = {tag["Key"]: tag["Value"] for tag in papel.get("Tags", [])}
    if tags.get("Project") != _PROJETO or tags.get("Name") != nome_papel:
        raise RuntimeError(
            f"O papel {nome_papel} não está identificado como recurso do projeto."
        )
    arn = papel.get("Arn")
    if not isinstance(arn, str) or not arn:
        raise RuntimeError(f"O papel {nome_papel} não retornou um ARN válido.")
    return arn


def _garantir_grupo_logs(
    logs: BaseClient,
    nome_funcao: str,
    retencao_dias: int,
) -> None:
    nome_grupo = f"/aws/lambda/{nome_funcao}"
    try:
        logs.create_log_group(
            logGroupName=nome_grupo,
            tags={"Name": nome_grupo, "Project": _PROJETO},
        )
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") != "ResourceAlreadyExistsException":
            raise
        tags = logs.list_tags_log_group(logGroupName=nome_grupo).get("tags", {})
        if tags.get("Project") != _PROJETO or tags.get("Name") != nome_grupo:
            raise RuntimeError(
                f"O grupo {nome_grupo} já existe sem as tags do projeto; "
                "não será alterado."
            ) from error

    logs.put_retention_policy(
        logGroupName=nome_grupo,
        retentionInDays=retencao_dias,
    )


def _esperar_lambda(
    cliente_lambda: BaseClient,
    nome_funcao: str,
    waiter: str,
) -> None:
    cliente_lambda.get_waiter(waiter).wait(
        FunctionName=nome_funcao,
        WaiterConfig={"Delay": 2, "MaxAttempts": 30},
    )


def _criar_ou_atualizar_funcao(
    cliente_lambda: BaseClient,
    definicao: ConfiguracaoFuncao,
    role_arn: str,
    bucket: str,
    arquitetura: str,
    codigo_zip: bytes,
) -> str:
    codigo_sha256 = base64.b64encode(hashlib.sha256(codigo_zip).digest()).decode(
        "ascii"
    )
    desejada = {
        "Runtime": RUNTIME_LAMBDA,
        "Role": role_arn,
        "Handler": definicao.handler,
        "Timeout": definicao.timeout_segundos,
        "MemorySize": definicao.memoria_mb,
        "Environment": {"Variables": {"BUCKET": bucket}},
        "Architectures": [arquitetura],
    }

    try:
        atual = cliente_lambda.get_function(FunctionName=definicao.nome)
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
            raise
        resposta = cliente_lambda.create_function(
            FunctionName=definicao.nome,
            Runtime=RUNTIME_LAMBDA,
            Role=role_arn,
            Handler=definicao.handler,
            Code={"ZipFile": codigo_zip},
            Description=f"Pipeline Horizonte Tech: {definicao.nome}.",
            Timeout=definicao.timeout_segundos,
            MemorySize=definicao.memoria_mb,
            Publish=False,
            Environment={"Variables": {"BUCKET": bucket}},
            Architectures=[arquitetura],
            Tags={"Name": definicao.nome, "Project": _PROJETO},
        )
        _esperar_lambda(cliente_lambda, definicao.nome, "function_active_v2")
        arn = resposta.get("Configuration", {}).get("FunctionArn")
        if not isinstance(arn, str) or not arn:
            raise RuntimeError(
                f"A criação de {definicao.nome} não retornou FunctionArn."
            )
        return arn

    tags = atual.get("Tags", {})
    if tags.get("Project") != _PROJETO or tags.get("Name") != definicao.nome:
        raise RuntimeError(
            f"A função {definicao.nome} já existe e não está identificada "
            "como recurso do projeto; não será alterada."
        )

    configuracao_atual = atual.get("Configuration", {})
    if configuracao_atual.get("PackageType", "Zip") != "Zip":
        raise RuntimeError(
            f"A função {definicao.nome} não usa um pacote ZIP; não será alterada."
        )
    if configuracao_atual.get("CodeSha256") != codigo_sha256:
        cliente_lambda.update_function_code(
            FunctionName=definicao.nome,
            ZipFile=codigo_zip,
            Publish=False,
        )
        _esperar_lambda(cliente_lambda, definicao.nome, "function_updated_v2")

    if any(configuracao_atual.get(chave) != valor for chave, valor in desejada.items()):
        cliente_lambda.update_function_configuration(
            FunctionName=definicao.nome,
            **desejada,
        )
        _esperar_lambda(cliente_lambda, definicao.nome, "function_updated_v2")

    arn = configuracao_atual.get("FunctionArn")
    if not isinstance(arn, str) or not arn:
        raise RuntimeError(f"A função {definicao.nome} não retornou FunctionArn.")
    return arn


def _condicao_corresponde(
    condicoes: Mapping[str, Any],
    chave: str,
    valor_esperado: str,
) -> bool:
    for operador, valores in condicoes.items():
        if not isinstance(valores, Mapping):
            continue
        for nome, valor in valores.items():
            if nome.lower() == chave.lower() and valor == valor_esperado:
                if operador in {"ArnLike", "ArnEquals", "StringEquals"}:
                    return True
    return False


def _permissao_existente_corresponde(
    statement: Mapping[str, Any],
    source_arn: str,
    source_account: str,
) -> bool:
    principal = statement.get("Principal", {})
    if isinstance(principal, str):
        principal_correto = principal == "s3.amazonaws.com"
    else:
        principal_correto = principal.get("Service") == "s3.amazonaws.com"
    action = statement.get("Action")
    acao_correta = action == "lambda:InvokeFunction" or (
        isinstance(action, list) and "lambda:InvokeFunction" in action
    )
    condicoes = statement.get("Condition", {})
    return (
        statement.get("Effect") == "Allow"
        and principal_correto
        and acao_correta
        and _condicao_corresponde(condicoes, "AWS:SourceArn", source_arn)
        and _condicao_corresponde(condicoes, "AWS:SourceAccount", source_account)
    )


def _garantir_permissao_s3(
    cliente_lambda: BaseClient,
    nome_funcao: str,
    bucket: str,
    conta_id: str,
) -> None:
    source_arn = f"arn:aws:s3:::{bucket}"
    statement_id = "allow-s3-raw-created"
    try:
        cliente_lambda.add_permission(
            FunctionName=nome_funcao,
            StatementId=statement_id,
            Action="lambda:InvokeFunction",
            Principal="s3.amazonaws.com",
            SourceArn=source_arn,
            SourceAccount=conta_id,
        )
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") != "ResourceConflictException":
            raise
        policy = json.loads(
            cliente_lambda.get_policy(FunctionName=nome_funcao)["Policy"]
        )
        statement = next(
            (
                item
                for item in policy.get("Statement", [])
                if item.get("Sid") == statement_id
            ),
            None,
        )
        if statement is None or not _permissao_existente_corresponde(
            statement,
            source_arn,
            conta_id,
        ):
            raise RuntimeError(
                f"A permissão {statement_id} da função {nome_funcao} "
                "existe com escopo diferente; não será alterada."
            ) from error


def _prefixo_notificacao(configuracao: Mapping[str, Any]) -> str | None:
    regras = (
        configuracao.get("Filter", {})
        .get("Key", {})
        .get("FilterRules", [])
    )
    prefixos = [
        regra.get("Value")
        for regra in regras
        if regra.get("Name", "").lower() == "prefix"
    ]
    return prefixos[0] if len(prefixos) == 1 else None


def _notificacao_alvo(configuracao: Mapping[str, Any], arn_lambda: str) -> bool:
    return (
        configuracao.get("LambdaFunctionArn") == arn_lambda
        and configuracao.get("Events") == _EVENTOS_CRIACAO
        and _prefixo_notificacao(configuracao) == "raw/"
        and len(
            configuracao.get("Filter", {})
            .get("Key", {})
            .get("FilterRules", [])
        )
        == 1
    )


def _evento_de_criacao(configuracao: Mapping[str, Any]) -> bool:
    return any(
        isinstance(evento, str) and evento.startswith("s3:ObjectCreated:")
        for evento in configuracao.get("Events", [])
    )


def _prefixos_sobrepoem(primeiro: str | None, segundo: str) -> bool:
    if primeiro is None:
        return True
    return primeiro.startswith(segundo) or segundo.startswith(primeiro)


def _configuracao_notificacao_atualizada(
    atual: Mapping[str, Any],
    arn_lambda: str,
) -> tuple[dict[str, Any], bool]:
    configuracoes_lambda = list(atual.get("LambdaFunctionConfigurations", []))
    alvos_existentes = 0
    for tipo in (
        "LambdaFunctionConfigurations",
        "QueueConfigurations",
        "TopicConfigurations",
    ):
        for configuracao in atual.get(tipo, []):
            if tipo == "LambdaFunctionConfigurations":
                if _notificacao_alvo(configuracao, arn_lambda):
                    alvos_existentes += 1
                    continue
                if configuracao.get("Id") == _NOTIFICACAO_ID:
                    raise RuntimeError(
                        f"A notificação {_NOTIFICACAO_ID} já existe com "
                        "configuração diferente; não será alterada."
                    )
            if _evento_de_criacao(configuracao) and _prefixos_sobrepoem(
                _prefixo_notificacao(configuracao),
                "raw/",
            ):
                raise RuntimeError(
                    "Existe notificação S3 ObjectCreated com prefixo "
                    "sobreposto a raw/; a configuração não será substituída."
                )

    if alvos_existentes > 1:
        raise RuntimeError(
            "Há mais de uma notificação S3 equivalente para ht-ingestao/raw/."
        )
    if alvos_existentes == 1:
        return dict(atual), False

    atualizada = {
        chave: atual[chave]
        for chave in (
            "LambdaFunctionConfigurations",
            "QueueConfigurations",
            "TopicConfigurations",
            "EventBridgeConfiguration",
        )
        if chave in atual
    }
    configuracoes_lambda.append(
        {
            "Id": _NOTIFICACAO_ID,
            "LambdaFunctionArn": arn_lambda,
            "Events": _EVENTOS_CRIACAO,
            "Filter": {
                "Key": {
                    "FilterRules": [{"Name": "prefix", "Value": "raw/"}],
                }
            },
        }
    )
    atualizada["LambdaFunctionConfigurations"] = configuracoes_lambda
    return atualizada, True


def _garantir_notificacao_s3(
    s3: BaseClient,
    bucket: str,
    arn_lambda: str,
) -> None:
    atual = s3.get_bucket_notification_configuration(Bucket=bucket)
    atualizada, precisa_gravar = _configuracao_notificacao_atualizada(
        atual,
        arn_lambda,
    )
    if precisa_gravar:
        s3.put_bucket_notification_configuration(
            Bucket=bucket,
            NotificationConfiguration=atualizada,
        )


def provisionar_lambdas(
    cliente_lambda: BaseClient,
    logs: BaseClient,
    iam: BaseClient,
    s3: BaseClient,
    conta_id: str,
    bucket: str,
    arquitetura: str,
    diretorio_pacotes: Path,
    retencao_logs_dias: int,
) -> dict[str, str]:
    _validar_retencao_logs(retencao_logs_dias)
    definicoes = _configuracoes_funcoes(arquitetura, diretorio_pacotes)
    if nome_bucket(conta_id) != bucket:
        raise ValueError("O bucket não corresponde à conta AWS informada.")
    pacotes = _carregar_pacotes(arquitetura, diretorio_pacotes)
    validar_bucket_existente(s3, bucket)

    papeis = {
        definicao.nome: _validar_papel(iam, definicao.papel)
        for definicao in definicoes
    }

    for definicao in definicoes:
        _garantir_grupo_logs(logs, definicao.nome, retencao_logs_dias)

    arns: dict[str, str] = {}
    for definicao in (
        next(item for item in definicoes if item.nome == NOME_PROCESSAMENTO),
        next(item for item in definicoes if item.nome == NOME_INGESTAO),
    ):
        arns[definicao.nome] = _criar_ou_atualizar_funcao(
            cliente_lambda,
            definicao,
            papeis[definicao.nome],
            bucket,
            arquitetura,
            pacotes[definicao.nome],
        )

    _garantir_permissao_s3(
        cliente_lambda,
        NOME_INGESTAO,
        bucket,
        conta_id,
    )
    _garantir_notificacao_s3(s3, bucket, arns[NOME_INGESTAO])
    return arns


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Prepara ou provisiona as Lambdas do pipeline Horizonte Tech."
    )
    parser.add_argument(
        "--aplicar",
        action="store_true",
        help="Permite criar/atualizar recursos AWS; exige retenção explícita.",
    )
    parser.add_argument(
        "--architecture",
        choices=sorted(PLATAFORMAS_LINUX),
        default=ARQUITETURA_LAMBDA,
    )
    parser.add_argument(
        "--retencao-logs-dias",
        type=int,
        help="Obrigatória com --aplicar; ainda não há valor padrão aprovado.",
    )
    args = parser.parse_args(argv)
    if args.aplicar:
        if args.retencao_logs_dias is None:
            parser.error("--retencao-logs-dias é obrigatório com --aplicar.")
        _validar_retencao_logs(args.retencao_logs_dias)

    raiz = Path(__file__).resolve().parents[1]
    diretorio_pacotes = raiz / "dist" / "lambda"
    _carregar_pacotes(args.architecture, diretorio_pacotes)
    if not args.aplicar:
        print(
            "Pacotes validados localmente. Nenhuma chamada AWS foi feita. "
            "A retencao do CloudWatch continua pendente."
        )
        return

    import boto3

    sessao = boto3.Session(profile_name=PERFIL_AWS)
    validar_regiao(sessao.region_name)
    sts = sessao.client("sts")
    identidade = sts.get_caller_identity()
    conta_id = identidade.get("Account")
    if not isinstance(conta_id, str):
        raise RuntimeError("A resposta do STS não contém um ID de conta válido.")
    bucket = nome_bucket(conta_id)

    arns = provisionar_lambdas(
        sessao.client("lambda"),
        sessao.client("logs"),
        sessao.client("iam"),
        sessao.client("s3"),
        conta_id,
        bucket,
        args.architecture,
        diretorio_pacotes,
        args.retencao_logs_dias,
    )
    print(f"Funcoes configuradas: {', '.join(sorted(arns))}.")
    print(f"Bucket: {bucket}; regiao: {sessao.region_name}.")


if __name__ == "__main__":
    main()
