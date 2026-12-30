import io
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from src.processamento.extrair import (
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


@pytest.mark.parametrize("coluna", ["texto", "secao"])
def test_mesma_contagem_com_conteudo_incorreto_falha(artefatos_reais, coluna):
    metadados, raw, documentos, chunks = artefatos_reais
    chave = next(iter(chunks))
    tabela = pq.read_table(pa.BufferReader(chunks[chave]))
    i = tabela.column_names.index(coluna)
    chunks[chave] = _parquet_bytes(tabela.set_column(i, coluna, pa.array(["outro"] * tabela.num_rows)))
    resultado = reconciliar(metadados, raw, documentos, chunks)
    assert resultado["secoes_trusted"] == 46
    assert resultado["resultado"] == "falha"
    assert any("texto divergente" in d for d in resultado["divergencias"])


def test_verificacao_s3_detecta_falha_e_recuperacao(artefatos_reais, capsys):
    from test_processamento import BUCKET, FakeS3
    from src.processamento.handler import DOCUMENTOS_KEY, METADADOS_KEY, processar_evento_s3
    from src.verificacao.executar import verificar_bucket

    _, raw, _, _ = artefatos_reais
    s3 = FakeS3({f"raw/corpus/{nome}": valor for nome, valor in raw.items()})
    s3.objetos[METADADOS_KEY] = (Path(__file__).parents[1] / "metadados.csv").read_bytes()
    processar_evento_s3({"bucket": BUCKET, "key": METADADOS_KEY}, s3, BUCKET)
    assert verificar_bucket(s3, BUCKET, corpus_original=True)
    res = json.loads(capsys.readouterr().out.splitlines()[-1])
    for zona in ("raw", "trusted"):
        assert res["por_status"]["documentos_" + zona] == {"vigente": 11, "revogada": 1}
        assert res["por_status"]["secoes_" + zona] == {"vigente": 43, "revogada": 3}
    del s3.objetos["trusted/chunks/status=vigente/POL-005.parquet"]
    assert not verificar_bucket(s3, BUCKET)
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["secoes_trusted"] == 43
    chave = "raw/corpus/POL-005_trabalho_hibrido_v2.md"
    processar_evento_s3({"bucket": BUCKET, "key": chave}, s3, BUCKET)
    assert verificar_bucket(s3, BUCKET)
    s3.objetos["raw/corpus/extra.md"] = b"extra"
    assert not verificar_bucket(s3, BUCKET)
    s3.objetos["trusted/documentos/extra.parquet"] = s3.objetos[DOCUMENTOS_KEY]
    with pytest.raises(ValueError, match="Inventário"):
        verificar_bucket(s3, BUCKET)


@pytest.mark.parametrize("csv_primeiro", [True, False])
def test_expansao_do_corpus_e_reenvio(artefatos_reais, capsys, csv_primeiro):
    from test_processamento import BUCKET, FakeS3
    from src.processamento.handler import METADADOS_KEY, processar_evento_s3
    from src.verificacao.executar import verificar_bucket

    _, raw, _, _ = artefatos_reais
    csv = (Path(__file__).parents[1] / "metadados.csv").read_bytes()
    s3 = FakeS3({f"raw/corpus/{nome}": valor for nome, valor in raw.items()})

    def enviar(chave, conteudo):
        s3.objetos[chave] = conteudo
        return processar_evento_s3({"bucket": BUCKET, "key": chave}, s3, BUCKET)

    enviar(METADADOS_KEY, csv)
    md = "raw/corpus/POL-012_bicicletario.md"
    novos = {
        md: b"# POL-012 Bicicletario\n## Horario\nDiariamente.\n## Chaves\nNa portaria.",
        METADADOS_KEY: csv.rstrip() + (
            b"\nPOL-012,Bicicletario,TI,2026-02-01,1.0,vigente,POL-012_bicicletario.md\n"
        ),
    }
    primeiro, segundo = (METADADOS_KEY, md) if csv_primeiro else (md, METADADOS_KEY)
    enviar(primeiro, novos[primeiro])
    assert not verificar_bucket(s3, BUCKET)
    enviar(segundo, novos[segundo])
    capsys.readouterr()
    assert verificar_bucket(s3, BUCKET)
    eventos = [json.loads(linha) for linha in capsys.readouterr().out.splitlines()]
    assert eventos[0]["detalhes"]["documentos_esperados"] == 13
    assert eventos[0]["detalhes"]["secoes_esperadas"] == 48
    for zona in ("raw", "trusted"):
        status = eventos[-1]["por_status"]
        assert status[f"documentos_{zona}"] == {"vigente": 12, "revogada": 1}
        assert status[f"secoes_{zona}"] == {"vigente": 45, "revogada": 3}
    assert not verificar_bucket(s3, BUCKET, corpus_original=True)
    antes = s3.objetos.copy()
    assert enviar(md, novos[md])["status"] == "ignorado"
    assert s3.objetos == antes
    assert verificar_bucket(s3, BUCKET)
    del s3.objetos["trusted/chunks/status=vigente/POL-012.parquet"]
    assert not verificar_bucket(s3, BUCKET)


def test_corpus_original_detecta_perda_simetrica(artefatos_reais):
    metadados, raw, _, chunks = artefatos_reais
    removido = metadados.pop()
    del raw[removido.arquivo]
    del chunks[f"trusted/chunks/status={removido.status}/{removido.doc_id}.parquet"]
    documentos = gerar_parquet_documentos(metadados)
    assert reconciliar(metadados, raw, documentos, chunks)["resultado"] == "aprovado"
    resultado = reconciliar(metadados, raw, documentos, chunks, corpus_original=True)
    assert resultado["resultado"] == "falha"
    assert any("IDs diferentes" in d for d in resultado["divergencias"])


def test_nulo_em_texto_reprova_qualidade(artefatos_reais):
    _, _, documentos, chunks = artefatos_reais
    chave = next(iter(chunks))
    tabela = pq.read_table(pa.BufferReader(chunks[chave]))
    chunks[chave] = _parquet_bytes(tabela.set_column(2, "texto", pa.nulls(tabela.num_rows, pa.string())))
    resultados = verificar_qualidade(documentos, chunks, 12, 46)
    assert resultados[1]["resultado"] == "falha"
