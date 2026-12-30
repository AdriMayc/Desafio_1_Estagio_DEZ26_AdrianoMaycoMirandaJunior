"""S3 bucket provisioning helpers and a read-only preflight entry point."""

import argparse
import json
from collections.abc import Mapping

from botocore.client import BaseClient
from botocore.exceptions import ClientError

from infra.config import (
    ATHENA_RESULTS_PREFIX,
    ATHENA_RESULTS_RETENTION_DAYS,
    PERFIL_AWS,
    REGIAO,
    nome_bucket,
)


def validar_regiao(regiao: str | None) -> None:
    if regiao != REGIAO:
        raise ValueError(f"A região deve ser {REGIAO}; recebida: {regiao!r}.")


def validar_contexto(identidade: Mapping[str, str], regiao: str | None) -> str:
    validar_regiao(regiao)
    conta_id = identidade.get("Account")
    if conta_id is None:
        raise ValueError("A resposta do STS não contém o ID da conta AWS.")

    return nome_bucket(conta_id)


def validar_bucket_existente(s3: BaseClient, bucket: str, conta_id: str) -> None:
    if bucket != nome_bucket(conta_id):
        raise ValueError("Bucket incompatível com a conta.")
    alvo = {"Bucket": bucket, "ExpectedBucketOwner": conta_id}
    resposta_regiao = s3.get_bucket_location(**alvo)
    regiao_bucket = resposta_regiao.get("LocationConstraint") or "us-east-1"
    if regiao_bucket != REGIAO:
        raise RuntimeError(
            f"O bucket existente está em {regiao_bucket}, não será alterado."
        )

    try:
        resposta_tags = s3.get_bucket_tagging(**alvo)
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") == "NoSuchTagSet":
            raise RuntimeError(
                "O bucket existente não tem as tags do projeto; não será alterado."
            ) from error
        raise

    tags = {tag["Key"]: tag["Value"] for tag in resposta_tags.get("TagSet", [])}
    if tags.get("Project") != "horizontetech" or tags.get("Name") != bucket:
        raise RuntimeError(
            "O bucket existente não está identificado como recurso deste projeto; "
            "não será alterado."
        )

    bloqueio = s3.get_public_access_block(**alvo)["PublicAccessBlockConfiguration"]
    if bloqueio != _BLOQUEIO:
        raise RuntimeError("Bloqueio de acesso público incompleto. Revise o bucket.")
    if s3.get_bucket_ownership_controls(**alvo)["OwnershipControls"] != _PROPRIEDADE:
        raise RuntimeError("Controle de propriedade divergente. Revise o bucket.")
    regras = s3.get_bucket_encryption(**alvo)["ServerSideEncryptionConfiguration"]["Rules"]
    if len(regras) != 1 or regras[0].get("ApplyServerSideEncryptionByDefault") != _AES:
        raise RuntimeError("Criptografia divergente. Revise o bucket.")
    politica = json.loads(s3.get_bucket_policy(**alvo)["Policy"])
    if politica != _politica_tls(bucket):
        raise RuntimeError("Política S3 divergente. Revise manualmente, sem sobrescrever.")
    if s3.get_bucket_lifecycle_configuration(**alvo)["Rules"] != _CICLO["Rules"]:
        raise RuntimeError("Ciclo de vida divergente. Revise manualmente, sem sobrescrever.")


_BLOQUEIO = {
    "BlockPublicAcls": True,
    "IgnorePublicAcls": True,
    "BlockPublicPolicy": True,
    "RestrictPublicBuckets": True,
}
_PROPRIEDADE = {"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]}
_AES = {"SSEAlgorithm": "AES256"}
_CICLO = {
    "Rules": [{
        "ID": f"expire-athena-results-after-{ATHENA_RESULTS_RETENTION_DAYS}-days",
        "Filter": {"Prefix": ATHENA_RESULTS_PREFIX},
        "Status": "Enabled",
        "Expiration": {"Days": ATHENA_RESULTS_RETENTION_DAYS},
    }]
}


def _politica_tls(bucket: str) -> dict:
    arn = f"arn:aws:s3:::{bucket}"
    return {
        "Version": "2012-10-17",
        "Statement": [{
            "Sid": "DenyInsecureTransport",
            "Effect": "Deny",
            "Principal": "*",
            "Action": "s3:*",
            "Resource": [arn, f"{arn}/*"],
            "Condition": {"Bool": {"aws:SecureTransport": "false"}},
        }],
    }


def criar_bucket(s3: BaseClient, conta_id: str) -> str:
    if s3.meta.region_name != REGIAO:
        raise ValueError(f"O cliente S3 deve usar a região {REGIAO}.")

    bucket = nome_bucket(conta_id)
    alvo = {"Bucket": bucket, "ExpectedBucketOwner": conta_id}
    try:
        s3.head_bucket(**alvo)
    except ClientError as error:
        codigo = error.response["Error"]["Code"]
        status = error.response["ResponseMetadata"]["HTTPStatusCode"]
        if status != 404 or codigo not in {"404", "NoSuchBucket", "NotFound"}:
            raise
    else:
        validar_bucket_existente(s3, bucket, conta_id)
        return bucket

    # Não repetir CreateBucket em caso de conflito. Em us-east-1 isso pode alterar ACLs.
    s3.create_bucket(Bucket=bucket)
    s3.put_bucket_tagging(
        **alvo,
        Tagging={"TagSet": [
            {"Key": "Name", "Value": bucket},
            {"Key": "Project", "Value": "horizontetech"},
        ]},
    )
    s3.put_public_access_block(**alvo, PublicAccessBlockConfiguration=_BLOQUEIO)
    s3.put_bucket_ownership_controls(**alvo, OwnershipControls=_PROPRIEDADE)
    s3.put_bucket_encryption(
        **alvo,
        ServerSideEncryptionConfiguration={
            "Rules": [{"ApplyServerSideEncryptionByDefault": _AES}]
        },
    )
    s3.put_bucket_policy(**alvo, Policy=json.dumps(_politica_tls(bucket)))
    s3.put_bucket_lifecycle_configuration(**alvo, LifecycleConfiguration=_CICLO)
    return bucket


def main() -> None:
    import boto3

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--criar-bucket",
        action="store_true",
        help="Cria e configura somente o bucket S3 do projeto.",
    )
    args = parser.parse_args()

    sessao = boto3.Session(profile_name=PERFIL_AWS)
    validar_regiao(sessao.region_name)

    identidade = sessao.client("sts").get_caller_identity()
    bucket = validar_contexto(identidade, sessao.region_name)

    if args.criar_bucket:
        criar_bucket(sessao.client("s3"), identidade["Account"])
        print("Configuração do bucket concluída.")
    else:
        print("Acesso validado. Nenhum recurso foi criado.")

    print(f"Região: {sessao.region_name}")
    print(f"Bucket previsto: {bucket}")


if __name__ == "__main__":
    main()

