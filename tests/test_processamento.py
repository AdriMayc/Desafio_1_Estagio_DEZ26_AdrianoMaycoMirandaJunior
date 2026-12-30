import hashlib
import io
import json
from pathlib import Path
from unittest.mock import Mock

import boto3
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from botocore.exceptions import ClientError

from infra.config import PIPELINE_VERSION
from src.processamento.extrair import (
    COLUNAS_DOCUMENTOS,
    MetadadoDocumento,
    SecaoDocumento,
    extrair_secoes,
    gerar_parquet_chunks,
    gerar_parquet_documentos,
    ler_metadados_csv,
)
from src.processamento.handler import METADADOS_KEY, handler, processar_evento_s3

BUCKET = "ht-datalake-123456789012"
CSV_CABECALHO = ",".join(COLUNAS_DOCUMENTOS)
CSV_DOCUMENTO = (
    "POL-001,Política de teste,Pessoas e Cultura,2026-01-01,1.0,"
    "vigente,POL-001_teste.md\n"
)
DOCUMENTO = (
    "# POL-001 Política de teste\n"
    "Empresa fictícia | Status: vigente\n\n"
    "## Objetivo\n"
    "Texto do objetivo.\n\n"
    "## Procedimento\n"
    "Primeiro passo.\nSegundo passo.\n"
)


class FakePaginator:
    def __init__(self, s3):
        self.s3 = s3

    def paginate(self, **kwargs):
        yield self.s3.list_objects_v2(**kwargs)


class FakeS3:
    def __init__(self, objetos=None):
        self.objetos = dict(objetos or {})
        self.get_calls = []
        self.put_calls = []
        self.delete_calls = []

    @staticmethod
    def _etag(conteudo):
        return f'"{hashlib.md5(conteudo).hexdigest()}"'

    @staticmethod
    def _erro_ausente(operacao):
        return ClientError(
            {
                "Error": {"Code": "NoSuchKey", "Message": "Object not found"},
                "ResponseMetadata": {"HTTPStatusCode": 404},
            },
            operacao,
        )

    def get_object(self, Bucket, Key):
        self.get_calls.append(Key)
        if Key not in self.objetos:
            raise self._erro_ausente("GetObject")
        conteudo = self.objetos[Key]
        return {"Body": io.BytesIO(conteudo), "ETag": self._etag(conteudo)}

    def head_object(self, Bucket, Key):
        if Key not in self.objetos:
            raise self._erro_ausente("HeadObject")
        return {"ETag": self._etag(self.objetos[Key])}

    def put_object(self, Bucket, Key, Body, ContentType):
        self.objetos[Key] = Body
        self.put_calls.append(
            {"Bucket": Bucket, "Key": Key, "Body": Body, "ContentType": ContentType}
        )
        return {"ETag": self._etag(Body)}

    def delete_object(self, Bucket, Key):
        self.delete_calls.append(Key)
        self.objetos.pop(Key, None)
        return {}

    def get_paginator(self, operation_name):
        assert operation_name == "list_objects_v2"
        return FakePaginator(self)

    def list_objects_v2(self, Bucket, Prefix):
        keys = sorted(key for key in self.objetos if key.startswith(Prefix))
        return {"Contents": [{"Key": key, "ETag": self._etag(self.objetos[key])} for key in keys]}


def _csv_bytes(status="vigente"):
    linha = CSV_DOCUMENTO.replace(",vigente,", f",{status},")
    return f"{CSV_CABECALHO}\n{linha}".encode("utf-8")


def _s3_com_insumos(status="vigente"):
    return FakeS3(
        {
            METADADOS_KEY: _csv_bytes(status),
            "raw/corpus/POL-001_teste.md": DOCUMENTO.encode("utf-8"),
        }
    )


def test_insumos_reais_confirmam_formato_e_contagem_esperados():
    raiz = Path(__file__).resolve().parents[1]
    metadados = ler_metadados_csv((raiz / "metadados.csv").read_bytes())

    assert len(metadados) == 12
    assert {item.status for item in metadados} == {"vigente", "revogada"}
    assert next(item for item in metadados if item.doc_id == "POL-004").status == "revogada"

    total_secoes = 0
    for metadado in metadados:
        documento = (raiz / "corpus" / metadado.arquivo).read_bytes()
        secoes = extrair_secoes(documento, metadado.doc_id, metadado.status)
        total_secoes += len(secoes)
    assert total_secoes == 46


def test_pipeline_processa_corpus_real_com_12_documentos_e_46_secoes():
    raiz = Path(__file__).resolve().parents[1]
    metadados_csv = (raiz / "metadados.csv").read_bytes()
    metadados = ler_metadados_csv(metadados_csv)
    objetos = {METADADOS_KEY: metadados_csv}
    for metadado in metadados:
        objetos[f"raw/corpus/{metadado.arquivo}"] = (
            raiz / "corpus" / metadado.arquivo
        ).read_bytes()
    s3 = FakeS3(objetos)

    resultado = processar_evento_s3(
        {"bucket": BUCKET, "key": METADADOS_KEY},
        s3,
        BUCKET,
    )

    assert resultado == {
        "status": "concluido",
        "documentos": 12,
        "processado": 12,
        "ignorado": 0,
        "aguardando": 0,
    }
    tabela_documentos = pq.read_table(
        pa.BufferReader(s3.objetos["trusted/documentos/documentos.parquet"])
    )
    assert tabela_documentos.num_rows == 12

    total_chunks = 0
    for metadado in metadados:
        chave = (
            f"trusted/chunks/status={metadado.status}/{metadado.doc_id}.parquet"
        )
        tabela = pq.read_table(pa.BufferReader(s3.objetos[chave]))
        total_chunks += tabela.num_rows
    assert total_chunks == 46
    assert "trusted/chunks/status=revogada/POL-004.parquet" in s3.objetos


def test_ler_metadados_valida_colunas_status_e_vigencia():
    metadados = ler_metadados_csv(_csv_bytes())

    assert len(metadados) == 1
    assert metadados[0].vigencia_inicio.isoformat() == "2026-01-01"
    assert metadados[0].status == "vigente"

    with pytest.raises(ValueError, match="sete colunas"):
        ler_metadados_csv(b"doc_id,titulo\nPOL-001,Teste\n")

    with pytest.raises(ValueError, match="Status não reconhecido"):
        ler_metadados_csv(_csv_bytes("rascunho"))


def test_extrair_secoes_preserva_texto_e_nao_divide_subtitulos():
    secoes = extrair_secoes(DOCUMENTO.encode("utf-8"), "POL-001", "vigente")

    assert [(secao.secao, secao.texto) for secao in secoes] == [
        ("Objetivo", "Texto do objetivo."),
        ("Procedimento", "Primeiro passo.\nSegundo passo."),
    ]


def test_extrair_secoes_rejeita_secoes_vazias_ou_documentos_sem_secoes():
    with pytest.raises(ValueError, match="está vazia"):
        extrair_secoes(
            "# Documento\n## Vazio\n## Próxima\nTexto".encode("utf-8"),
            "POL-001",
            "vigente",
        )

    with pytest.raises(ValueError, match="não contém seções"):
        extrair_secoes(
            "# Documento\nSem títulos de seção.".encode("utf-8"),
            "POL-001",
            "vigente",
        )


def test_extrair_secoes_rejeita_titulos_duplicados():
    documento = "# Documento\n## Regra\nPrimeiro texto.\n## Regra\nSegundo texto."

    with pytest.raises(ValueError, match="está duplicada"):
        extrair_secoes(documento.encode("utf-8"), "POL-001", "vigente")


def test_parquets_usam_schemas_e_particao_status_esperados():
    metadados = ler_metadados_csv(_csv_bytes())
    documentos = pq.read_table(pa.BufferReader(gerar_parquet_documentos(metadados)))
    secoes = extrair_secoes(DOCUMENTO.encode("utf-8"), "POL-001", "vigente")
    chunks = pq.read_table(
        pa.BufferReader(gerar_parquet_chunks(secoes))
    )

    assert documentos.schema.names == list(COLUNAS_DOCUMENTOS)
    assert documentos.schema.field("vigencia_inicio").type == pa.date32()
    assert chunks.schema.names == ["doc_id", "secao", "texto"]
    assert chunks.num_rows == 2
    assert "status" not in chunks.schema.names


def test_evento_metadados_grava_documentos_chunks_e_controle_por_documento():
    s3 = _s3_com_insumos()

    resultado = processar_evento_s3(
        {"bucket": BUCKET, "key": METADADOS_KEY},
        s3,
        BUCKET,
    )

    assert resultado == {
        "status": "concluido",
        "documentos": 1,
        "processado": 1,
        "ignorado": 0,
        "aguardando": 0,
    }
    assert "trusted/documentos/documentos.parquet" in s3.objetos
    chave_chunks = "trusted/chunks/status=vigente/POL-001.parquet"
    assert chave_chunks in s3.objetos
    assert json.loads(
        s3.objetos["trusted/_controle/POL-001.json"].decode("utf-8")
    ) == {
        "etag": s3._etag(DOCUMENTO.encode("utf-8")),
        "status": "vigente",
        "pipeline_version": PIPELINE_VERSION,
        "etag_parquet": s3._etag(s3.objetos[chave_chunks]),
    }
    assert "trusted/_controle/metadados.json" not in s3.objetos
    tabela_chunks = pq.read_table(pa.BufferReader(s3.objetos[chave_chunks]))
    assert tabela_chunks.num_rows == 2
    assert tabela_chunks.column("doc_id").to_pylist() == ["POL-001", "POL-001"]


def test_reenvio_com_mesma_assinatura_e_ignorado_sem_ler_documento(capsys):
    s3 = _s3_com_insumos()
    evento_metadados = {"bucket": BUCKET, "key": METADADOS_KEY}
    evento_documento = {
        "bucket": BUCKET,
        "key": "raw/corpus/POL-001_teste.md",
    }
    processar_evento_s3(evento_metadados, s3, BUCKET)
    leituras_antes = s3.get_calls.count(evento_documento["key"])

    resultado = processar_evento_s3(evento_documento, s3, BUCKET)

    assert resultado == {"status": "ignorado", "doc_id": "POL-001"}
    assert s3.get_calls.count(evento_documento["key"]) == leituras_antes
    assert "ignorado" in capsys.readouterr().out


def test_mudanca_de_status_migra_particao_e_apaga_arquivo_antigo():
    s3 = _s3_com_insumos()
    evento_metadados = {"bucket": BUCKET, "key": METADADOS_KEY}
    processar_evento_s3(evento_metadados, s3, BUCKET)
    s3.objetos[METADADOS_KEY] = _csv_bytes("revogada")

    processar_evento_s3(evento_metadados, s3, BUCKET)

    assert "trusted/chunks/status=vigente/POL-001.parquet" not in s3.objetos
    assert "trusted/chunks/status=revogada/POL-001.parquet" in s3.objetos
    assert s3.delete_calls == ["trusted/chunks/status=vigente/POL-001.parquet"]
    assert json.loads(
        s3.objetos["trusted/_controle/POL-001.json"].decode("utf-8")
    )["status"] == "revogada"


def test_documento_antes_dos_metadados_fica_aguardando(capsys):
    s3 = FakeS3({"raw/corpus/POL-001_teste.md": DOCUMENTO.encode("utf-8")})

    resultado = processar_evento_s3(
        {"bucket": BUCKET, "key": "raw/corpus/POL-001_teste.md"},
        s3,
        BUCKET,
    )

    assert resultado == {"status": "aguardando_metadados"}
    assert s3.get_calls == []
    assert s3.put_calls == []
    assert "aguardando_metadados" in capsys.readouterr().out


def test_handler_usa_bucket_configurado_e_cliente_s3(monkeypatch):
    s3 = FakeS3({"raw/corpus/POL-001_teste.md": DOCUMENTO.encode("utf-8")})
    monkeypatch.setenv("BUCKET", BUCKET)
    monkeypatch.setattr(
        boto3,
        "client",
        lambda nome_servico: s3 if nome_servico == "s3" else None,
    )

    resultado = handler(
        {"bucket": BUCKET, "key": "raw/corpus/POL-001_teste.md"},
        None,
    )

    assert resultado == {"status": "aguardando_metadados"}


def test_handler_exige_bucket_antes_de_criar_cliente_s3(monkeypatch):
    monkeypatch.delenv("BUCKET", raising=False)
    cliente_aws = Mock()
    monkeypatch.setattr(boto3, "client", cliente_aws)

    with pytest.raises(RuntimeError, match="BUCKET"):
        handler({"bucket": BUCKET, "key": METADADOS_KEY}, None)
    cliente_aws.assert_not_called()


@pytest.mark.parametrize(
    ("evento", "bucket_esperado", "erro"),
    [
        ({"bucket": "outro-bucket", "key": METADADOS_KEY}, BUCKET, "não corresponde"),
        ({"bucket": BUCKET, "key": "raw/outro.csv"}, BUCKET, "chave deve ser"),
        ({"bucket": BUCKET}, BUCKET, "chave S3"),
    ],
)
def test_processamento_rejeita_eventos_fora_do_escopo(
    evento,
    bucket_esperado,
    erro,
):
    s3 = FakeS3()

    with pytest.raises(ValueError, match=erro):
        processar_evento_s3(evento, s3, bucket_esperado)

    assert s3.get_calls == []
    assert s3.put_calls == []


def test_parquet_chunks_exige_um_doc_id_e_um_status():
    secoes = [
        SecaoDocumento("POL-001", "A", "Texto A", "vigente"),
        SecaoDocumento("POL-002", "B", "Texto B", "vigente"),
    ]

    with pytest.raises(ValueError, match="único doc_id"):
        gerar_parquet_chunks(secoes)

    metadados = [
        MetadadoDocumento(
            "POL-001",
            "Teste",
            "Área",
            ler_metadados_csv(_csv_bytes())[0].vigencia_inicio,
            "1.0",
            "vigente",
            "POL-001_teste.md",
        )
    ]
    assert pq.read_table(
        pa.BufferReader(gerar_parquet_documentos(metadados))
    ).num_rows == 1


def test_csv_primeiro_eventos_duplicados_conteudo_versao_e_destino(monkeypatch):
    s3 = _s3_com_insumos()
    chave = "raw/corpus/POL-001_teste.md"
    destino = "trusted/chunks/status=vigente/POL-001.parquet"
    documento = s3.objetos.pop(chave)
    csv = {"bucket": BUCKET, "key": METADADOS_KEY}
    assert processar_evento_s3(csv, s3, BUCKET)["aguardando"] == 1

    def enviar():
        return processar_evento_s3({"bucket": BUCKET, "key": chave}, s3, BUCKET)["status"]

    s3.objetos[chave] = documento
    assert enviar() == "processado"
    antes = s3.objetos[destino]
    assert enviar() == "ignorado"
    s3.objetos[chave] += b"Outra linha."
    assert enviar() == "processado"
    assert s3.objetos[destino] != antes
    depois = s3.objetos[destino]
    s3.objetos[destino] = antes
    assert enviar() == "processado"
    assert s3.objetos[destino] == depois
    monkeypatch.setattr("src.processamento.handler.PIPELINE_VERSION", "nova")
    assert enviar() == "processado"
    assert enviar() == "ignorado"
    assert all(c["Key"].startswith("trusted/") for c in s3.put_calls)


def test_falha_na_migracao_de_particao_nao_confirma_controle(monkeypatch):
    s3 = _s3_com_insumos()
    evento = {"bucket": BUCKET, "key": METADADOS_KEY}
    processar_evento_s3(evento, s3, BUCKET)
    controle = "trusted/_controle/POL-001.json"
    anterior = s3.objetos[controle]
    s3.objetos[METADADOS_KEY] = _csv_bytes("revogada")
    with monkeypatch.context() as m:
        m.setattr(s3, "delete_object", Mock(side_effect=RuntimeError("falha simulada")))
        with pytest.raises(RuntimeError, match="falha simulada"):
            processar_evento_s3(evento, s3, BUCKET)
    assert s3.objetos[controle] == anterior
    assert processar_evento_s3(evento, s3, BUCKET)["processado"] == 1
    assert "trusted/chunks/status=vigente/POL-001.parquet" not in s3.objetos
    assert json.loads(s3.objetos[controle])["status"] == "revogada"


def test_mudanca_concorrente_csv_interrompe_e_evento_atrasado_le_estado_atual(monkeypatch):
    s3 = _s3_com_insumos()
    evento = {"bucket": BUCKET, "key": "raw/corpus/POL-001_teste.md"}
    gravar = s3.put_object

    def trocar_status(**kwargs):
        s3.objetos[METADADOS_KEY] = _csv_bytes("revogada")
        return gravar(**kwargs)

    monkeypatch.setattr(s3, "put_object", trocar_status)
    with pytest.raises(RuntimeError, match="mudou durante"):
        processar_evento_s3(evento, s3, BUCKET)
    assert "trusted/_controle/POL-001.json" not in s3.objetos
    assert processar_evento_s3(evento, s3, BUCKET)["status"] == "processado"
    assert "trusted/chunks/status=revogada/POL-001.parquet" in s3.objetos
    assert "trusted/chunks/status=vigente/POL-001.parquet" not in s3.objetos


def test_acesso_negado_nao_e_interpretado_como_metadados_ausentes(monkeypatch):
    s3 = _s3_com_insumos()
    erro = ClientError({"Error": {"Code": "AccessDenied"}}, "GetObject")
    monkeypatch.setattr(s3, "get_object", Mock(side_effect=erro))
    with pytest.raises(ClientError):
        processar_evento_s3({"bucket": BUCKET, "key": "raw/corpus/POL-001_teste.md"}, s3, BUCKET)
    assert not s3.put_calls
