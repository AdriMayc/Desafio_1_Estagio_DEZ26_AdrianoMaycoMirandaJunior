"""Verificação sob demanda, somente leitura, após estabilizar a carga."""

import argparse
import json

from botocore.client import BaseClient

from infra.config import CORPUS_PREFIX, METADADOS_KEY, PERFIL_AWS
from infra.implantar import validar_bucket_existente, validar_contexto, validar_regiao
from src.processamento.handler import DOCUMENTOS_KEY, _ler_objeto, _listar_chaves
from src.processamento.metadados import ler_metadados_csv
from src.verificacao.qualidade import verificar_qualidade
from src.verificacao.reconciliar import reconciliar


def verificar_bucket(s3: BaseClient, bucket: str, *, corpus_original: bool = False) -> bool:
    def ler(chave: str) -> bytes:
        return _ler_objeto(s3, bucket, chave)[0]

    metadados = ler_metadados_csv(ler(METADADOS_KEY))
    raw = {
        chave.removeprefix(CORPUS_PREFIX): ler(chave)
        for chave in _listar_chaves(s3, bucket, CORPUS_PREFIX)
        if chave != CORPUS_PREFIX
    }
    documentos = _listar_chaves(s3, bucket, "trusted/documentos/")
    if set(documentos) - {"trusted/documentos/"} != {DOCUMENTOS_KEY}:
        raise ValueError(f"Inventário inesperado em trusted/documentos/: {sorted(documentos)}")
    tabela = ler(DOCUMENTOS_KEY)
    chunks = {
        chave: ler(chave) for chave in _listar_chaves(s3, bucket, "trusted/chunks/")
        if not chave.endswith("/")
    }
    resultado = reconciliar(
        metadados, raw, tabela, chunks, corpus_original=corpus_original, emitir=False
    )
    verificacoes = verificar_qualidade(
        tabela, chunks, resultado["documentos_raw"], resultado["secoes_raw"]
    )
    print(json.dumps(resultado, ensure_ascii=False))
    return all(v["resultado"] == "aprovado" for v in [*verificacoes, resultado])


def main() -> None:
    import boto3

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--s3", required=True, action="store_true")
    parser.add_argument(
        "--corpus-original", action="store_true",
        help="Exige também os IDs e totais por status do desafio (12 documentos, 46 seções).",
    )
    args = parser.parse_args()
    sessao = boto3.Session(profile_name=PERFIL_AWS)
    validar_regiao(sessao.region_name)
    identidade = sessao.client("sts").get_caller_identity()
    bucket = validar_contexto(identidade, sessao.region_name)
    s3 = sessao.client("s3")
    validar_bucket_existente(s3, bucket, identidade["Account"])
    if not verificar_bucket(s3, bucket, corpus_original=args.corpus_original):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
