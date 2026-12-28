"""Prepara os documentos e chunks conforme o notebook original do Bootcamp."""

import re
from collections.abc import Mapping, Sequence

import pandas as pd

from src.processamento.metadados import MetadadoDocumento


def titulo_markdown_nivel_1(doc_id: str, texto: str) -> str:
    """Obtém o título do primeiro H1, sem repetir o doc_id na fonte."""
    for linha in texto.splitlines():
        if linha.startswith("# "):
            titulo = linha[2:].strip()
            return re.sub(rf"^{re.escape(doc_id)}\s*", "", titulo)
    return ""


def criar_documentos(
    metadados: Sequence[MetadadoDocumento],
    conteudos: Mapping[str, bytes],
) -> tuple[pd.DataFrame, dict[str, str]]:
    linhas: list[dict[str, str]] = []
    titulos_por_doc: dict[str, str] = {}

    for metadado in metadados:
        conteudo = conteudos.get(metadado.arquivo)
        if conteudo is None:
            raise ValueError(f"Conteúdo ausente para {metadado.arquivo}.")
        try:
            texto = conteudo.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ValueError(
                f"O documento {metadado.arquivo} deve estar codificado em UTF-8."
            ) from error

        linhas.append(
            {
                "doc_id": metadado.doc_id,
                "titulo": metadado.titulo,
                "status": metadado.status,
                "texto": texto,
            }
        )
        titulos_por_doc[metadado.doc_id] = titulo_markdown_nivel_1(
            metadado.doc_id, texto
        )

    return pd.DataFrame(linhas), titulos_por_doc


def criar_chunks(documentos: pd.DataFrame) -> list[dict[str, str]]:
    """Divide cada documento em um chunk por seção Markdown marcada por ##."""
    chunks: list[dict[str, str]] = []

    for _, row in documentos.iterrows():
        linhas = row["texto"].splitlines()
        nome_secao_atual: str | None = None
        texto_secao: list[str] = []

        for linha in linhas:
            if linha.startswith("Empresa:"):
                continue

            if re.match(r"^##\s+", linha):
                if nome_secao_atual is not None:
                    chunks.append(
                        {
                            "doc_id": row["doc_id"],
                            "titulo do documento": row["titulo"],
                            "nome da seção": nome_secao_atual,
                            "status": row["status"],
                            "texto da seção": " ".join(texto_secao).strip(),
                        }
                    )

                nome_secao_atual = re.sub(r"^##\s*", "", linha).strip()
                texto_secao = []
            elif nome_secao_atual is not None:
                texto_secao.append(linha.rstrip())

        if nome_secao_atual is not None:
            chunks.append(
                {
                    "doc_id": row["doc_id"],
                    "titulo do documento": row["titulo"],
                    "nome da seção": nome_secao_atual,
                    "status": row["status"],
                    "texto da seção": " ".join(texto_secao).strip(),
                }
            )

    return chunks
