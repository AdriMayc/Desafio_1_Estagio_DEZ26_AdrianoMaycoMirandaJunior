"""Leitura dos metadados e extração de seções para Parquet."""

from dataclasses import dataclass

import pyarrow as pa
import pyarrow.parquet as pq

from src.processamento.metadados import (
    COLUNAS_DOCUMENTOS,
    STATUS_VALIDOS,
    MetadadoDocumento,
    ler_metadados_csv,
)

__all__ = [
    "COLUNAS_DOCUMENTOS",
    "STATUS_VALIDOS",
    "MetadadoDocumento",
    "SecaoDocumento",
    "extrair_secoes",
    "gerar_parquet_chunks",
    "gerar_parquet_documentos",
    "ler_metadados_csv",
]

_DOCUMENTOS_SCHEMA = pa.schema(
    [
        pa.field("doc_id", pa.string(), nullable=False),
        pa.field("titulo", pa.string(), nullable=False),
        pa.field("area_responsavel", pa.string(), nullable=False),
        pa.field("vigencia_inicio", pa.date32(), nullable=False),
        pa.field("versao", pa.string(), nullable=False),
        pa.field("status", pa.string(), nullable=False),
        pa.field("arquivo", pa.string(), nullable=False),
    ]
)
_CHUNKS_SCHEMA = pa.schema(
    [
        pa.field("doc_id", pa.string(), nullable=False),
        pa.field("secao", pa.string(), nullable=False),
        pa.field("texto", pa.string(), nullable=False),
    ]
)


@dataclass(frozen=True)
class SecaoDocumento:
    doc_id: str
    secao: str
    texto: str
    status: str


def extrair_secoes(
    conteudo: bytes,
    doc_id: str,
    status: str,
) -> list[SecaoDocumento]:
    if status not in STATUS_VALIDOS:
        raise ValueError(f"Status não reconhecido: {status}.")
    try:
        texto = conteudo.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError(f"O documento {doc_id} deve estar codificado em UTF-8.") from error

    secoes: list[SecaoDocumento] = []
    titulos_vistos: set[str] = set()
    titulo_secao: str | None = None
    linhas_secao: list[str] = []
    em_bloco_codigo = False

    def finalizar_secao() -> None:
        if titulo_secao is None:
            return
        corpo = "\n".join(linhas_secao).strip()
        if not corpo:
            raise ValueError(f"A seção {titulo_secao} de {doc_id} está vazia.")
        if titulo_secao in titulos_vistos:
            raise ValueError(f"A seção {titulo_secao} está duplicada em {doc_id}.")
        secoes.append(
            SecaoDocumento(
                doc_id=doc_id,
                secao=titulo_secao,
                texto=corpo,
                status=status,
            )
        )
        titulos_vistos.add(titulo_secao)

    for linha in texto.splitlines():
        if linha.lstrip().startswith("```"):
            if titulo_secao is not None:
                linhas_secao.append(linha)
            em_bloco_codigo = not em_bloco_codigo
            continue

        if not em_bloco_codigo and linha.startswith("## "):
            finalizar_secao()
            titulo_secao = linha[3:].strip()
            if not titulo_secao:
                raise ValueError(f"O documento {doc_id} contém uma seção sem título.")
            linhas_secao = []
        elif titulo_secao is not None:
            linhas_secao.append(linha)

    finalizar_secao()
    if not secoes:
        raise ValueError(f"O documento {doc_id} não contém seções iniciadas por '## '.")
    return secoes


def _serializar_parquet(tabela: pa.Table) -> bytes:
    buffer = pa.BufferOutputStream()
    pq.write_table(tabela, buffer, compression="snappy")
    return buffer.getvalue().to_pybytes()


def gerar_parquet_documentos(metadados: list[MetadadoDocumento]) -> bytes:
    if not metadados:
        raise ValueError("Não é possível gerar documentos.parquet vazio.")
    tabela = pa.Table.from_pylist(
        [
            {
                "doc_id": item.doc_id,
                "titulo": item.titulo,
                "area_responsavel": item.area_responsavel,
                "vigencia_inicio": item.vigencia_inicio,
                "versao": item.versao,
                "status": item.status,
                "arquivo": item.arquivo,
            }
            for item in metadados
        ],
        schema=_DOCUMENTOS_SCHEMA,
    )
    return _serializar_parquet(tabela)


def gerar_parquet_chunks(secoes: list[SecaoDocumento]) -> bytes:
    """Gera as colunas físicas; status é fornecido pela partição S3."""
    if not secoes:
        raise ValueError("Não é possível gerar chunks.parquet vazio.")
    if len({item.doc_id for item in secoes}) != 1:
        raise ValueError("Cada arquivo de chunks deve conter um único doc_id.")
    if len({item.status for item in secoes}) != 1:
        raise ValueError("Cada arquivo de chunks deve conter um único status.")
    if secoes[0].status not in STATUS_VALIDOS:
        raise ValueError(f"Status não reconhecido: {secoes[0].status}.")
    if len({item.secao for item in secoes}) != len(secoes):
        raise ValueError("Cada arquivo de chunks deve conter seções únicas.")

    tabela = pa.Table.from_pylist(
        [
            {"doc_id": item.doc_id, "secao": item.secao, "texto": item.texto}
            for item in secoes
        ],
        schema=_CHUNKS_SCHEMA,
    )
    return _serializar_parquet(tabela)
