import io
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from src.processamento.extrair import (
    MetadadoDocumento,
    extrair_secoes,
    gerar_parquet_chunks,
    gerar_parquet_documentos,
    ler_metadados_csv,
)
from src.verificacao.qualidade import verificar_qualidade
from src.verificacao.reconciliar import reconciliar


def _parquet_bytes(tabela: pa.Table) -> bytes:
    buffer = io.BytesIO()
    pq.write_table(tabela, buffer)
    return buffer.getvalue()


@pytest.fixture
def artefatos_reais():
    raiz = Path(__file__).resolve().parents[1]
    metadados = ler_metadados_csv((raiz / "metadados.csv").read_bytes())
    arquivos_raw = {
        item.arquivo: (raiz / "corpus" / item.arquivo).read_bytes()
        for item in metadados
    }
    documentos = gerar_parquet_documentos(metadados)
    chunks = {
        (
            f"trusted/chunks/status={item.status}/{item.doc_id}.parquet"
        ): gerar_parquet_chunks(
            extrair_secoes(
                arquivos_raw[item.arquivo],
                item.doc_id,
                item.status,
            )
        )
        for item in metadados
    }
    return metadados, arquivos_raw, documentos, chunks


def test_qualidade_aprova_contagem_nulos_duplicidade_e_schema(
    artefatos_reais,
    capsys,
):
    _, _, documentos, chunks = artefatos_reais

    resultados = verificar_qualidade(documentos, chunks, 12, 46)

    assert [item["verificacao"] for item in resultados] == [
        "contagem",
        "nulos",
        "duplicidade",
        "schema",
    ]
    assert all(item["resultado"] == "aprovado" for item in resultados)
    logs = [json.loads(linha) for linha in capsys.readouterr().out.splitlines()]
    assert len(logs) == 4
    assert logs[0]["detalhes"]["secoes_encontradas"] == 46


def test_qualidade_identifica_contagem_e_chave_duplicada(
    artefatos_reais,
    capsys,
):
    _, _, documentos, chunks = artefatos_reais
    chave = next(iter(chunks))
    tabela = pq.read_table(pa.BufferReader(chunks[chave]))
    duplicada = pa.concat_tables([tabela, tabela.slice(0, 1)])
    buffer = io.BytesIO()
    pq.write_table(duplicada, buffer)
    chunks[chave] = buffer.getvalue()

    resultados = verificar_qualidade(documentos, chunks, 12, 46)

    assert resultados[0]["resultado"] == "falha"
    assert resultados[2]["resultado"] == "falha"
    assert resultados[2]["detalhes"]["chaves_doc_id_secao_duplicadas"]
    capsys.readouterr()


def test_qualidade_reprova_chaves_com_tipo_de_schema_invalido(capsys):
    documentos = pa.table(
        {
            "doc_id": [["id-1"]],
            "titulo": ["Título"],
            "area_responsavel": ["Área"],
            "vigencia_inicio": [None],
            "versao": ["1"],
            "status": ["vigente"],
            "arquivo": ["doc.md"],
        }
    )
    chunks = {
        "trusted/chunks/status=vigente/doc-1.parquet": _parquet_bytes(
            pa.table(
                {
                    "doc_id": [["id-1"]],
                    "secao": ["Seção"],
                    "texto": ["Conteúdo"],
                }
            )
        )
    }

    resultados = verificar_qualidade(
        _parquet_bytes(documentos),
        chunks,
        1,
        1,
    )

    assert resultados[2]["resultado"] == "falha"
    assert resultados[2]["detalhes"]["chaves_documentos_validas"] is False
    assert resultados[2]["detalhes"]["chaves_chunks_validas"] is False
    assert resultados[3]["resultado"] == "falha"
    capsys.readouterr()


def test_reconciliacao_confirma_12_documentos_e_46_secoes(
    artefatos_reais,
    capsys,
):
    metadados, arquivos_raw, documentos, chunks = artefatos_reais

    resultado = reconciliar(metadados, arquivos_raw, documentos, chunks)

    assert resultado["resultado"] == "aprovado"
    assert resultado["documentos_raw"] == 12
    assert resultado["documentos_trusted"] == 12
    assert resultado["secoes_raw"] == 46
    assert resultado["secoes_trusted"] == 46
    assert resultado["divergencias"] == []
    assert json.loads(capsys.readouterr().out)["resultado"] == "aprovado"


def test_reconciliacao_detecta_documento_raw_ausente(
    artefatos_reais,
    capsys,
):
    metadados, arquivos_raw, documentos, chunks = artefatos_reais
    arquivos_raw.pop(metadados[0].arquivo)

    resultado = reconciliar(metadados, arquivos_raw, documentos, chunks)

    assert resultado["resultado"] == "falha"
    assert any("ausentes em raw" in item for item in resultado["divergencias"])
    capsys.readouterr()


def test_reconciliacao_detecta_metadado_trusted_divergente(
    artefatos_reais,
    capsys,
):
    metadados, arquivos_raw, documentos, chunks = artefatos_reais
    tabela = pq.read_table(pa.BufferReader(documentos))
    indice_titulo = tabela.schema.get_field_index("titulo")
    titulos = tabela.column("titulo").to_pylist()
    titulos[0] = "Título divergente"
    tabela = tabela.set_column(
        indice_titulo,
        "titulo",
        pa.array(titulos, type=pa.string()),
    )
    documentos = _parquet_bytes(tabela)

    resultado = reconciliar(metadados, arquivos_raw, documentos, chunks)

    assert resultado["resultado"] == "falha"
    assert any("titulo divergente para" in item for item in resultado["divergencias"])
    capsys.readouterr()


def test_reconciliacao_conta_secoes_sem_usar_parser_de_producao(
    artefatos_reais,
    monkeypatch,
    capsys,
):
    metadados, arquivos_raw, documentos, chunks = artefatos_reais
    monkeypatch.setattr(
        "src.processamento.extrair.extrair_secoes",
        lambda *args: pytest.fail("A reconciliação não deve reutilizar o parser."),
    )

    resultado = reconciliar(metadados, arquivos_raw, documentos, chunks)

    assert resultado["secoes_raw"] == 46
    assert resultado["resultado"] == "aprovado"
    capsys.readouterr()
