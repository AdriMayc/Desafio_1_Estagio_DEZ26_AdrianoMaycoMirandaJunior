"""Provision only the ingestion and processing Lambda execution roles."""

import argparse
import json
from collections.abc import Mapping
from typing import Any
from urllib.parse import unquote

from botocore.client import BaseClient
from botocore.exceptions import ClientError

from infra.config import NOME_INGESTAO, NOME_PROCESSAMENTO, PERFIL_AWS, REGIAO, nome_bucket
from infra.iam import carregar_documentos_iam

_PAPEIS = (
    (f"{NOME_INGESTAO}-role", f"{NOME_INGESTAO}-permissions"),
    (f"{NOME_PROCESSAMENTO}-role", f"{NOME_PROCESSAMENTO}-permissions"),
)


def _validar_papel_existente(
    iam: BaseClient,
    nome_papel: str,
    nome_politica: str,
    trust_policy: Mapping[str, Any],
) -> bool:
    try:
        papel = iam.get_role(RoleName=nome_papel)["Role"]
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") == "NoSuchEntity":
            return False
        raise

    tags = {tag["Key"]: tag["Value"] for tag in papel.get("Tags", [])}
    if tags.get("Project") != "horizontetech" or tags.get("Name") != nome_papel:
        raise RuntimeError(
            f"O papel {nome_papel} já existe e não está identificado como "
            "recurso deste projeto; não será alterado."
        )

    if papel.get("AssumeRolePolicyDocument") != trust_policy:
        raise RuntimeError(
            f"A política de confiança do papel {nome_papel} difere do template; "
            "não será alterada."
        )

    politicas_anexadas = iam.list_attached_role_policies(RoleName=nome_papel)
    if politicas_anexadas.get("IsTruncated") or politicas_anexadas.get(
        "AttachedPolicies"
    ):
        raise RuntimeError(
            f"O papel {nome_papel} possui políticas gerenciadas anexadas; "
            "não será alterado."
        )

    politicas_inline = iam.list_role_policies(RoleName=nome_papel)
    nomes_inline = set(politicas_inline.get("PolicyNames", []))
    if politicas_inline.get("IsTruncated") or nomes_inline - {nome_politica}:
        raise RuntimeError(
            f"O papel {nome_papel} possui políticas inline não previstas; "
            "não será alterado."
        )

    return True


def criar_papeis_lambda(iam: BaseClient, conta_id: str) -> list[str]:
    nome_bucket(conta_id)
    documentos = carregar_documentos_iam(conta_id)
    trust_policy = documentos["trust_lambda"]
    papeis = [
        (nome_papel, nome_politica, documentos[nome_papel])
        for nome_papel, nome_politica in _PAPEIS
    ]

    existentes = {}
    for nome_papel, nome_politica, _ in papeis:
        existentes[nome_papel] = _validar_papel_existente(
            iam, nome_papel, nome_politica, trust_policy
        )

    for nome_papel, nome_politica, politica in papeis:
        if not existentes[nome_papel]:
            iam.create_role(
                RoleName=nome_papel,
                AssumeRolePolicyDocument=json.dumps(trust_policy),
                Description=f"Papel de execução da Lambda {nome_papel[:-5]}.",
                Tags=[
                    {"Key": "Name", "Value": nome_papel},
                    {"Key": "Project", "Value": "horizontetech"},
                ],
            )

        iam.put_role_policy(
            RoleName=nome_papel,
            PolicyName=nome_politica,
            PolicyDocument=json.dumps(politica),
        )

        resposta = iam.get_role_policy(
            RoleName=nome_papel,
            PolicyName=nome_politica,
        )
        documento_remoto = resposta.get("PolicyDocument")
        if isinstance(documento_remoto, str):
            documento_remoto = json.loads(unquote(documento_remoto))
        if documento_remoto != politica:
            raise RuntimeError(
                f"A política anexada ao papel {nome_papel} não corresponde "
                "ao template."
            )

    return [nome_papel for nome_papel, _, _ in papeis]


def main() -> None:
    import boto3

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--criar-papeis",
        action="store_true",
        help="Cria somente os papéis IAM de ingestão e processamento.",
    )
    args = parser.parse_args()

    sessao = boto3.Session(profile_name=PERFIL_AWS)
    if sessao.region_name != REGIAO:
        raise ValueError(f"A região deve ser {REGIAO}; recebida: {sessao.region_name!r}.")

    identidade = sessao.client("sts").get_caller_identity()
    conta_id = identidade.get("Account")
    if conta_id is None:
        raise ValueError("A resposta do STS não contém o ID da conta AWS.")
    nome_bucket(conta_id)

    if args.criar_papeis:
        papeis = criar_papeis_lambda(sessao.client("iam"), conta_id)
        print(f"Papéis IAM configurados: {', '.join(papeis)}.")
    else:
        print("Acesso validado. Nenhum recurso foi criado.")

    print(f"Região: {sessao.region_name}")


if __name__ == "__main__":
    main()
