import json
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


def carregar_documentos_iam(conta_id: str) -> dict[str, dict[str, Any]]:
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

    return documentos
