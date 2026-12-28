"""Leitura dos metadados e extração de seções para Parquet."""

import csv
import io
import re
from dataclasses import dataclass
from datetime import date
from typing import Final

import pyarrow as pa
import pyarrow.parquet as pq

COLUNAS_DOCUMENTOS: Final = (
    "doc_id",
    "titulo",
    "area_responsavel",
    "vigencia_inicio",
    "versao",
    "status",
    "arquivo",
)
STATUS_VALIDOS: Final = frozenset({"vigente", "revogada"})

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
class MetadadoDocumento:
    doc_id: str
    titulo: str
    area_responsavel: str
    vigencia_inicio: date
    versao: str
    status: str
    arquivo: str


@dataclass(frozen=True)
class SecaoDocumento:
    doc_id: str
    secao: str
    texto: str
    status: str


def ler_metadados_csv(conteudo: bytes) -> list[MetadadoDocumento]:
    try:
        texto = conteudo.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError("metadados.csv deve estar codificado em UTF-8.") from error

    leitor = csv.DictReader(io.StringIO(texto))
    if tuple(leitor.fieldnames or ()) != COLUNAS_DOCUMENTOS:
        raise ValueError("metadados.csv deve conter exatamente as sete colunas esperadas.")

    metadados: list[MetadadoDocumento] = []
    ids_vistos: set[str] = set()
    arquivos_vistos: set[str] = set()
    for numero_linha, linha in enumerate(leitor, start=2):
        if None in linha or any(valor is None for valor in linha.values()):
            raise ValueError(f"Linha {numero_linha} de metadados.csv está incompleta.")

        valores = {coluna: linha[coluna].strip() for coluna in COLUNAS_DOCUMENTOS}
        if any(not valor for valor in valores.values()):
            raise ValueError(f"Linha {numero_linha} de metadados.csv tem campo vazio.")

        doc_id = valores["doc_id"]
        arquivo = valores["arquivo"]
        status = valores["status"]
        if re.fullmatch(r"(?:POL|FAQ)-\d{3}", doc_id) is None:
            raise ValueError(f"doc_id inválido na linha {numero_linha}: {doc_id}.")
        if "/" in arquivo or "\\" in arquivo or not arquivo.endswith(".md"):
            raise ValueError(f"Nome de arquivo inválido na linha {numero_linha}.")
        if status not in STATUS_VALIDOS:
            raise ValueError(f"Status não reconhecido na linha {numero_linha}: {status}.")
        if doc_id in ids_vistos or arquivo in arquivos_vistos:
            raise ValueError(f"doc_id ou arquivo duplicado na linha {numero_linha}.")

        try:
            vigencia_inicio = date.fromisoformat(valores["vigencia_inicio"])
        except ValueError as error:
            raise ValueError(
                f"vigencia_inicio inválida na linha {numero_linha}."
            ) from error

        metadados.append(
            MetadadoDocumento(
                doc_id=doc_id,
                titulo=valores["titulo"],
                area_responsavel=valores["area_responsavel"],
                vigencia_inicio=vigencia_inicio,
                versao=valores["versao"],
                status=status,
                arquivo=arquivo,
            )
        )
        ids_vistos.add(doc_id)
        arquivos_vistos.add(arquivo)

    if not metadados:
        raise ValueError("metadados.csv não contém documentos.")
    return metadados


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
