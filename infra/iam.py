import json
import re
from pathlib import Path
from typing import Any

from infra.config import REGIAO, nome_bucket

_DIRETORIO_POLITICAS = Path(__file__).parent / "politicas"
_ARQUIVOS_IAM = {
    "trust_lambda": "lambda-trust.json",
    "ht-ingestao-role": "ht-ingestao-role.json",
    "ht-processamento-role": "ht-processamento-role.json",
    "ht-assistente-role": "ht-assistente-role.json",
}


def arn_modelo(modelo: str) -> str:
    if not re.fullmatch(r"[a-z0-9-]+\.[a-zA-Z0-9.:-]+", modelo):
        raise ValueError("Informe o ID exato do modelo regional autorizado.")
    return f"arn:aws:bedrock:{REGIAO}::foundation-model/{modelo}"


def carregar_documentos_iam(
    conta_id: str, modelo: str | None = None, guardrail: str | None = None
) -> dict[str, dict[str, Any]]:
    bucket = nome_bucket(conta_id)
    substituicoes = {
        "${AWS_ACCOUNT_ID}": conta_id,
        "${AWS_REGION}": REGIAO,
        "${BUCKET_NAME}": bucket,
    }
    documentos: dict[str, dict[str, Any]] = {}

    for nome, arquivo in _ARQUIVOS_IAM.items():
        conteudo = (_DIRETORIO_POLITICAS / arquivo).read_text(encoding="utf-8")
        for marcador, valor in substituicoes.items():
            conteudo = conteudo.replace(marcador, valor)
        if "${" in conteudo:
            raise ValueError(f"Template IAM contém marcador não resolvido: {arquivo}.")
        documentos[nome] = json.loads(conteudo)

    if modelo is not None:
        documentos["ht-assistente-role"]["Statement"].append({
            "Sid": "InvokeAuthorizedModel",
            "Effect": "Allow",
            "Action": "bedrock:InvokeModel",
            "Resource": arn_modelo(modelo),
        })
    if guardrail is not None:
        if not re.fullmatch(r"[a-z0-9]+:[1-9][0-9]*", guardrail):
            raise ValueError("Informe o guardrail no formato ID:VERSAO numerada.")
        identificador = guardrail.split(":")[0]
        documentos["ht-assistente-role"]["Statement"].append({
            "Sid": "ApplyAssistantGuardrail",
            "Effect": "Allow",
            "Action": "bedrock:ApplyGuardrail",
            "Resource": f"arn:aws:bedrock:{REGIAO}:{conta_id}:guardrail/{identificador}",
        })
    return documentos
