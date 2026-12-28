"""Leitura e validação dos metadados do corpus."""

import csv
import io
import re
from dataclasses import dataclass
from datetime import date
from typing import Final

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


@dataclass(frozen=True)
class MetadadoDocumento:
    doc_id: str
    titulo: str
    area_responsavel: str
    vigencia_inicio: date
    versao: str
    status: str
    arquivo: str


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
