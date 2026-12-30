"""Planeja a limpeza manual. Não acessa a AWS nem exclui recursos."""

import argparse

from infra.config import (
    ATHENA_RESULTS_PREFIX, BANCO_GLUE, NOME_ASSISTENTE, NOME_INGESTAO,
    NOME_PROCESSAMENTO, REGIAO, WORKGROUP_ATHENA, nome_bucket,
)


def inventario(conta: str) -> list[str]:
    bucket = nome_bucket(conta)
    funcoes = (NOME_INGESTAO, NOME_PROCESSAMENTO, NOME_ASSISTENTE)
    return [
        f"Notificação ht-ingestao-raw-created de {bucket} e permissão allow-s3-raw-created",
        *[f"Lambda {nome}, grupo /aws/lambda/{nome}, papel {nome}-role" for nome in funcoes],
        "Bedrock Guardrail ht-assistente-guardrail e versões exclusivas do projeto",
        f"Glue {BANCO_GLUE}.chunks e .documentos, partições e banco se exclusivo",
        f"Workgroup {WORKGROUP_ATHENA} e alerta de orçamento, se criados pelo projeto",
        f"Objetos próprios em {bucket} sob artefatos/, {ATHENA_RESULTS_PREFIX}, trusted/ e raw/",
        f"Bucket {bucket} somente se criado para o desafio, exclusivo e vazio",
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--conta", help="ID para montar nomes localmente (12 dígitos)")
    args = parser.parse_args()
    print(f"PLANO LOCAL em {REGIAO}. Inventário previsto, sem consulta à conta.")
    for item in inventario(args.conta or "000000000000"):
        print("-", item if args.conta else item.replace("000000000000", "<conta>"))
    print("Antes de qualquer remoção manual, siga docs/AWS_GOVERNANCE.md e confirme cada recurso.")


if __name__ == "__main__":
    main()
