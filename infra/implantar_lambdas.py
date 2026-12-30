"""Prepare or explicitly provision the three Lambda functions."""

import argparse
import base64
import hashlib
import json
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
    RUNTIME_LAMBDA,
    TIMEOUT_INGESTAO_SEGUNDOS,
    TIMEOUT_PROCESSAMENTO_SEGUNDOS,
    NOME_ASSISTENTE,
    MEMORIA_ASSISTENTE_MB,
    TIMEOUT_ASSISTENTE_SEGUNDOS,
    MODELO_BEDROCK,
    nome_bucket,
)
from infra.empacotar_lambdas import LIMITE_ZIP_BYTES, PLATAFORMAS_LINUX, validar_pacote
from infra.iam import arn_modelo, carregar_documentos_iam
from infra.implantar_iam import ler_politica, validar_papel_existente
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
) -> tuple[ConfiguracaoFuncao, ...]:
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
        ConfiguracaoFuncao(
            nome=NOME_ASSISTENTE,
            papel=f"{NOME_ASSISTENTE}-role",
            handler="src.assistente.handler.handler",
            memoria_mb=MEMORIA_ASSISTENTE_MB,
            timeout_segundos=TIMEOUT_ASSISTENTE_SEGUNDOS,
            caminho_zip=diretorio_pacotes / f"{NOME_ASSISTENTE}-{arquitetura}.zip",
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
        if not 128 <= definicao.memoria_mb <= 10240 or not 1 <= definicao.timeout_segundos <= 900:
            raise ValueError(f"Memória ou timeout inválido para {definicao.nome}.")
        codigo = caminho.read_bytes()
        validar_pacote(codigo, definicao.nome, arquitetura)
        pacotes[definicao.nome] = codigo
    return pacotes


def _validar_papeis(
    iam: BaseClient, conta_id: str, definicoes: tuple[ConfiguracaoFuncao, ...], modelo: str,
    guardrail: str | None = None,
) -> dict[str, str]:
    documentos = carregar_documentos_iam(conta_id, modelo, guardrail)
    arns = {}
    for funcao in definicoes:
        nome = funcao.papel
        politica = f"{funcao.nome}-permissions"
        papel = validar_papel_existente(iam, nome, politica, documentos["trust_lambda"])
        esperado = f"arn:aws:iam::{conta_id}:role/{nome}"
        if not papel or papel.get("Arn") != esperado:
            raise RuntimeError(f"Papel ausente ou ARN inesperado para {nome}.")
        permitidas = [documentos[nome]]
        if funcao.nome == NOME_ASSISTENTE:
            # O modo extrativo pode ser implantado antes da autorização do modelo.
            permitidas.append(carregar_documentos_iam(conta_id, guardrail=guardrail)[nome])
        if ler_politica(iam, nome, politica) not in permitidas:
            raise RuntimeError(f"Política divergente em {nome}. Revise o IAM antes da implantação.")
        arns[funcao.nome] = esperado
    return arns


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


def _origem_codigo(
    s3: BaseClient | None, bucket: str, nome: str, codigo: bytes, checksum: str
) -> dict:
    if len(codigo) <= LIMITE_ZIP_BYTES:
        return {"ZipFile": codigo}
    if s3 is None:
        raise ValueError("O pacote acima de 50 MiB exige implantação via S3.")
    conta = bucket.rsplit("-", 1)[-1]
    if nome_bucket(conta) != bucket:
        raise ValueError("Bucket de artefatos inválido.")
    chave = f"artefatos/{nome}/{base64.b64decode(checksum).hex()}.zip"
    alvo = {"Bucket": bucket, "Key": chave, "ExpectedBucketOwner": conta}
    try:
        objeto = s3.head_object(**alvo, ChecksumMode="ENABLED")
    except ClientError as erro:
        if erro.response["Error"]["Code"] not in {"404", "NoSuchKey", "NotFound"}:
            raise
        objeto = s3.put_object(
            **alvo, Body=codigo, IfNoneMatch="*", ChecksumSHA256=checksum
        )
    if objeto.get("ChecksumSHA256") != checksum:
        raise RuntimeError(f"Checksum SHA-256 divergente ou ausente em {chave}.")
    origem = {"S3Bucket": bucket, "S3Key": chave}
    if objeto.get("VersionId"):
        origem["S3ObjectVersion"] = objeto["VersionId"]
    return origem


def _criar_ou_atualizar_funcao(
    cliente_lambda: BaseClient,
    definicao: ConfiguracaoFuncao,
    role_arn: str,
    bucket: str,
    arquitetura: str,
    codigo_zip: bytes,
    s3: BaseClient | None = None,
    modelo: str = MODELO_BEDROCK,
    guardrail: str | None = None,
) -> str:
    variaveis = {"BUCKET": bucket}
    if definicao.nome == NOME_ASSISTENTE:
        arn_modelo(modelo)
        variaveis["MODEL_ID"] = modelo
        if guardrail is not None:
            variaveis["GUARDRAIL"] = guardrail

    codigo_sha256 = base64.b64encode(hashlib.sha256(codigo_zip).digest()).decode(
        "ascii"
    )

    def origem() -> dict:
        return _origem_codigo(s3, bucket, definicao.nome, codigo_zip, codigo_sha256)

    desejada = {
        "Runtime": RUNTIME_LAMBDA,
        "Role": role_arn,
        "Handler": definicao.handler,
        "Timeout": definicao.timeout_segundos,
        "MemorySize": definicao.memoria_mb,
        "Environment": {"Variables": variaveis},
    }

    try:
        atual = cliente_lambda.get_function(FunctionName=definicao.nome)
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
            raise
        resposta = cliente_lambda.create_function(
            FunctionName=definicao.nome,
            **desejada,
            Code=origem(),
            Description=f"Pipeline Horizonte Tech: {definicao.nome}.",
            Publish=False,
            Architectures=[arquitetura],
            Tags={"Name": definicao.nome, "Project": _PROJETO},
        )
        _esperar_lambda(cliente_lambda, definicao.nome, "function_active_v2")
        arn = resposta.get("FunctionArn")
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
    ambiente = configuracao_atual.get("Environment", {})
    if ambiente.get("Error") or ambiente.get("Variables", {}).keys() - variaveis.keys():
        raise RuntimeError(f"Ambiente desconhecido em {definicao.nome}. Revise antes de atualizar.")
    if configuracao_atual.get("PackageType", "Zip") != "Zip":
        raise RuntimeError(
            f"A função {definicao.nome} não usa um pacote ZIP; não será alterada."
        )
    if (
        configuracao_atual.get("CodeSha256") != codigo_sha256
        or configuracao_atual.get("Architectures", ["x86_64"]) != [arquitetura]
    ):
        cliente_lambda.update_function_code(
            FunctionName=definicao.nome,
            **origem(),
            Architectures=[arquitetura],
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
        principal_correto = principal == {"Service": "s3.amazonaws.com"}
    action = statement.get("Action")
    acao_correta = action in ("lambda:InvokeFunction", ["lambda:InvokeFunction"])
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
    conta_id: str,
) -> None:
    atual = s3.get_bucket_notification_configuration(Bucket=bucket, ExpectedBucketOwner=conta_id)
    atualizada, precisa_gravar = _configuracao_notificacao_atualizada(
        atual,
        arn_lambda,
    )
    if precisa_gravar:
        s3.put_bucket_notification_configuration(
            Bucket=bucket,
            ExpectedBucketOwner=conta_id,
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
    modelo: str = MODELO_BEDROCK,
    guardrail: str | None = None,
) -> dict[str, str]:
    _validar_retencao_logs(retencao_logs_dias)
    definicoes = _configuracoes_funcoes(arquitetura, diretorio_pacotes)
    if nome_bucket(conta_id) != bucket:
        raise ValueError("O bucket não corresponde à conta AWS informada.")
    pacotes = _carregar_pacotes(arquitetura, diretorio_pacotes)
    validar_bucket_existente(s3, bucket, conta_id)
    papeis = _validar_papeis(iam, conta_id, definicoes, modelo, guardrail)

    for definicao in definicoes:
        _garantir_grupo_logs(logs, definicao.nome, retencao_logs_dias)

    arns: dict[str, str] = {}
    # Atualizar o destino antes da função que o invoca.
    for definicao in sorted(definicoes, key=lambda d: d.nome != NOME_PROCESSAMENTO):
        arns[definicao.nome] = _criar_ou_atualizar_funcao(
            cliente_lambda,
            definicao,
            papeis[definicao.nome],
            bucket,
            arquitetura,
            pacotes[definicao.nome],
            s3,
            modelo,
            guardrail,
        )

    _garantir_permissao_s3(
        cliente_lambda,
        NOME_INGESTAO,
        bucket,
        conta_id,
    )
    _garantir_notificacao_s3(s3, bucket, arns[NOME_INGESTAO], conta_id)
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
        help="Retenção dos logs do CloudWatch em dias. Obrigatória com --aplicar.",
    )
    parser.add_argument("--modelo", default=MODELO_BEDROCK)
    parser.add_argument("--guardrail", metavar="ID:VERSAO")
    args = parser.parse_args(argv)
    arn_modelo(args.modelo)
    if args.aplicar:
        if args.retencao_logs_dias is None:
            parser.error("--retencao-logs-dias é obrigatório com --aplicar.")
        _validar_retencao_logs(args.retencao_logs_dias)

    raiz = Path(__file__).resolve().parents[1]
    diretorio_pacotes = raiz / "dist" / "lambda"
    if not args.aplicar:
        _carregar_pacotes(args.architecture, diretorio_pacotes)
        print(
            "Pacotes validados localmente. Nenhuma chamada AWS foi feita. "
            "A validação local não consulta nem altera a retenção dos logs do CloudWatch."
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
        args.modelo,
        args.guardrail,
    )
    print(f"Funcoes configuradas: {', '.join(sorted(arns))}.")
    print(f"Bucket: {bucket}; regiao: {sessao.region_name}.")


if __name__ == "__main__":
    main()
