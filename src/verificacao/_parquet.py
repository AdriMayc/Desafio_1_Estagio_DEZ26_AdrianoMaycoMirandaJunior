"""Leitura validada de Parquet para as verificações locais e do pipeline."""

from collections.abc import Mapping
from pathlib import PurePosixPath

import pyarrow as pa
import pyarrow.parquet as pq


def ler_parquet(conteudo: bytes, nome: str) -> pa.Table:
    if not isinstance(conteudo, bytes):
        raise TypeError(f"{nome} deve ser fornecido como bytes.")
    try:
        return pq.read_table(pa.BufferReader(conteudo))
    except (OSError, pa.ArrowException) as error:
        raise ValueError(f"{nome} não é um Parquet válido.") from error


def ler_chunks_parquet(
    arquivos: Mapping[str, bytes],
) -> list[tuple[str, str | None, pa.Table]]:
    tabelas = []
    for chave, conteudo in sorted(arquivos.items()):
        partes = PurePosixPath(chave).parts
        particoes = [
            parte.split("=", 1)[1]
            for parte in partes
            if parte.startswith("status=")
        ]
        status = particoes[0] if len(particoes) == 1 else None
        if not chave.endswith(".parquet") or len(particoes) != 1:
            status = None
        tabelas.append((chave, status, ler_parquet(conteudo, chave)))
    return tabelas
