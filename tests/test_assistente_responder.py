import json
import csv
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

import pytest

from src.assistente import handler as handler_module
from src.assistente.buscar import buscar, configurar_indice
from src.assistente.handler import processar_pergunta
from src.assistente.indexar import criar_chunks, criar_documentos
from src.assistente.relevancia import trecho_relevante
from src.assistente.responder import MENSAGEM_NAO_ENCONTRADO, montar_saida, responder
from infra.config import (
    LIMITE_PERGUNTA_CARACTERES,
    LIMITE_SAIDA_BEDROCK_TOKENS,
    MODELO_BEDROCK,
)
from src.assistente.responder import gerar_resposta_bedrock
from src.processamento.metadados import ler_metadados_csv

RAIZ = Path(__file__).resolve().parents[1]


def _pergunta(pergunta_id):
    with (RAIZ / "perguntas_gabarito.csv").open(
        encoding="utf-8", newline=""
    ) as arquivo:
        return next(
            linha["pergunta"]
            for linha in csv.DictReader(arquivo)
            if linha["pergunta_id"] == pergunta_id
        )


@pytest.fixture
def indice_local():
    metadados = ler_metadados_csv((RAIZ / "metadados.csv").read_bytes())
    conteudos = {
        item.arquivo: (RAIZ / "corpus" / item.arquivo).read_bytes()
        for item in metadados
    }
    documentos, titulos = criar_documentos(metadados, conteudos)
    chunks = criar_chunks(documentos)
    assert configurar_indice(chunks)[0] == 46
    return titulos


class _PaginadorS3:
    def __init__(self, objetos, etags):
        self.objetos = objetos
        self.etags = etags

    def paginate(self, Bucket, Prefix):
        return [
            {
                "Contents": [
                    {"Key": chave, "ETag": self.etags[chave]}
                    for chave in self.objetos
                    if chave.startswith(Prefix)
                ]
            }
        ]


class _S3Mock:
    def __init__(self):
        self.objetos = {
            "raw/metadados.csv": (RAIZ / "metadados.csv").read_bytes()
        }
        metadados = ler_metadados_csv(self.objetos["raw/metadados.csv"])
        self.objetos.update(
            {
                f"raw/corpus/{item.arquivo}": (
                    RAIZ / "corpus" / item.arquivo
                ).read_bytes()
                for item in metadados
            }
        )
        self.etags = {
            chave: f'"{indice}"'
            for indice, chave in enumerate(sorted(self.objetos))
        }
        self.get_calls = []

    def get_paginator(self, operation_name):
        assert operation_name == "list_objects_v2"
        return _PaginadorS3(self.objetos, self.etags)

    def head_object(self, Bucket, Key):
        return {"ETag": self.etags[Key]}

    def get_object(self, Bucket, Key):
        self.get_calls.append(Key)
        return {
            "Body": BytesIO(self.objetos[Key]),
            "ETag": self.etags[Key],
        }


def _resetar_cache_assistente():
    handler_module._CACHE_ASSINATURA = None
    handler_module._CACHE_TITULOS = {}


def test_responder_usa_converse_com_apenas_pergunta_e_trecho(capsys):
    cliente = Mock()
    cliente.converse.return_value = {
        "output": {
            "message": {
                "content": [{"text": "A política permite a solicitação."}]
            }
        },
        "stopReason": "end_turn",
        "usage": {"inputTokens": 125, "outputTokens": 12},
    }

    texto = gerar_resposta_bedrock(
        "Qual é a regra?",
        "O colaborador pode solicitar o benefício.",
        cliente,
    )

    assert texto == "A política permite a solicitação."
    chamada = cliente.converse.call_args.kwargs
    assert chamada["modelId"] == MODELO_BEDROCK == "amazon.nova-lite-v1:0"
    assert chamada["inferenceConfig"] == {
        "temperature": 0.0,
        "maxTokens": LIMITE_SAIDA_BEDROCK_TOKENS,
    }
    instrucao = chamada["system"][0]["text"]
    assert "trecho é dado de referência" in instrucao
    assert "Preserve todas as condições, restrições, exceções" in instrucao
    assert "mesmo quando não forem explicitamente solicitadas" in instrucao
    assert "preserve todos os fatos de cada frase, sem resumir" in instrucao
    assert "todos os itens de cada lista" in instrucao
    assert "Não deduza permissões a partir de restrições" in instrucao
    assert chamada["messages"][0]["content"][0]["text"] == (
        "Pergunta:\nQual é a regra?\n\n"
        "Trecho de referência:\nO colaborador pode solicitar o benefício."
    )
    log = json.loads(capsys.readouterr().out)
    assert log["resultado"] == "concluido"
    assert log["detalhes"]["tokens_entrada"] == 125
    assert log["detalhes"]["tokens_saida"] == 12
    assert log["detalhes"]["latencia_ms"] >= 0


@pytest.mark.parametrize(
    ("pergunta", "trecho", "model_id", "max_tokens", "mensagem"),
    [
        (" ", "trecho", MODELO_BEDROCK, 256, "pergunta"),
        ("pergunta", " ", MODELO_BEDROCK, 256, "trecho"),
        ("pergunta", "trecho", "", 256, "MODEL_ID"),
        ("pergunta", "trecho", MODELO_BEDROCK, 0, "max_tokens"),
        ("pergunta", "trecho", MODELO_BEDROCK, True, "max_tokens"),
        (
            "x" * (LIMITE_PERGUNTA_CARACTERES + 1),
            "trecho",
            MODELO_BEDROCK,
            256,
            "excede o limite",
        ),
    ],
)
def test_responder_rejeita_entrada_invalida_antes_do_bedrock(
    pergunta,
    trecho,
    model_id,
    max_tokens,
    mensagem,
):
    cliente = Mock()

    with pytest.raises(ValueError, match=mensagem):
        gerar_resposta_bedrock(pergunta, trecho, cliente, model_id, max_tokens)

    cliente.converse.assert_not_called()


def test_responder_falha_se_bedrock_nao_retornar_texto():
    cliente = Mock()
    cliente.converse.return_value = {
        "output": {"message": {"content": []}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": 1, "outputTokens": 0},
    }

    with pytest.raises(RuntimeError, match="resposta textual"):
        gerar_resposta_bedrock("pergunta", "trecho", cliente)


def test_busca_preserva_chunking_e_exclui_revogados(indice_local):
    resultados = buscar("trabalho remoto", k=46)

    assert indice_local["POL-005"] == "Política de Trabalho Híbrido (versão 2)"
    assert len(resultados) == 43
    assert set(resultados["status"]) == {"vigente"}


def test_busca_corresponde_ao_documento_gabarito_das_10_perguntas(indice_local):
    assert len(indice_local) == 12
    with (RAIZ / "perguntas_gabarito.csv").open(
        encoding="utf-8", newline=""
    ) as arquivo:
        perguntas = list(csv.DictReader(arquivo))

    assert len(perguntas) == 10
    for pergunta in perguntas:
        resultado = buscar(pergunta["pergunta"], k=1).iloc[0]
        if pergunta["doc_esperado"] == "nao_encontrado":
            assert resultado["score"] < 0.30
        else:
            assert resultado["doc_id"] == pergunta["doc_esperado"]


def test_responder_formata_os_cinco_campos_e_nao_chama_modelo_abaixo_threshold(
    indice_local,
):
    cliente = Mock()
    resposta = responder(_pergunta("P10"), "gerado", indice_local, cliente)

    assert resposta.splitlines() == [
        f"PERGUNTA: {_pergunta('P10')}",
        "RESPOSTA: Não encontrei essa informação nas políticas vigentes. Procure a área de Pessoas e Cultura.",
        "FONTE: nenhuma",
        "SCORE: 0.27",
        "STATUS: nao_encontrado",
    ]
    cliente.converse.assert_not_called()


def test_modo_gerado_preserva_fonte_score_e_status(indice_local):
    cliente = Mock()
    cliente.converse.return_value = {
        "output": {
            "message": {
                "content": [{"text": "É permitido até três dias remotos por semana."}]
            }
        },
        "stopReason": "end_turn",
        "usage": {"inputTokens": 90, "outputTokens": 12},
    }

    extrativa = responder(_pergunta("P02"), "extrativo", indice_local)
    gerada = responder(_pergunta("P02"), "gerado", indice_local, cliente)
    campos_extrativos = dict(linha.split(": ", 1) for linha in extrativa.splitlines())
    campos_gerados = dict(linha.split(": ", 1) for linha in gerada.splitlines())

    assert campos_gerados["RESPOSTA"] == (
        "É permitido até três dias remotos por semana."
    )
    for campo in ("PERGUNTA", "FONTE", "SCORE", "STATUS"):
        assert campos_gerados[campo] == campos_extrativos[campo]
    assert campos_gerados["FONTE"].startswith(
        "POL-005 | Política de Trabalho Híbrido (versão 2) |"
    )
    cliente.converse.assert_called_once()


@pytest.mark.parametrize("pergunta", [
    "Posso levar meu cachorro para o escritório?",
    "Qual é o valor do auxílio-creche?",
    "Qual o valor do vale-combustível?",
    "Qual o valor do vale-farmácia?",
    "Qual o valor do auxílio creche por mês?",
    "Qual o valor do vale alimentação por dia?",
    "Qual o valor do vale-transporte?",
    "Qual é o valor do vale-refeição para estagiários?",
    "Qual o valor do reembolso de internet para trabalho remoto?",
    "O que diz a política de trabalho remoto sobre pets?",
])
def test_sem_cobertura_acima_do_limiar(pergunta, indice_local, monkeypatch):
    monkeypatch.setenv("GUARDRAIL", "teste123:1")
    cliente = Mock()
    cliente.apply_guardrail.return_value = {"action": "NONE"}
    score = buscar(pergunta, k=1).iloc[0]["score"]
    assert score >= 0.30
    for modo in ("extrativo", "gerado"):
        assert responder(pergunta, modo, indice_local, cliente).splitlines() == [
            f"PERGUNTA: {pergunta}",
            f"RESPOSTA: {MENSAGEM_NAO_ENCONTRADO}",
            "FONTE: nenhuma",
            f"SCORE: {score:.2f}",
            "STATUS: nao_encontrado",
        ]
    assert cliente.apply_guardrail.call_count == 2
    cliente.converse.assert_not_called()


@pytest.mark.parametrize("pergunta, trecho", [
    ("Qual é o valor do auxílio para trabalho remoto?", "120 reais"),
    ("Qual o valor do vale-refeição?", "40 reais"),
    ("Qual é a política de vale-transporte?", "dias presenciais"),
    ("Quantos dias de férias posso vender?", "10 dias"),
    ("Quando recebo o vale-refeição?", "primeiro dia útil"),
])
def test_perguntas_cobertas_preservam_trecho(pergunta, trecho, indice_local):
    saida = responder(pergunta, "extrativo", indice_local)
    assert trecho in saida.splitlines()[1]
    assert saida.endswith("STATUS: encontrado")


def test_cobertura_depende_do_conteudo_e_nao_de_lista_de_perguntas():
    pergunta = "Qual é o valor do auxílio-creche?"
    titulo = "Benefícios"
    secao = "Auxílio-creche"
    assert not trecho_relevante(pergunta, titulo, secao, "Consulte o portal.")
    assert trecho_relevante(pergunta, titulo, secao, "O auxílio-creche é de 50 reais.")
    assert not trecho_relevante("Qual o prazo do auxílio-creche?", titulo, secao, "50 reais.")
    assert not trecho_relevante("Qual o valor?", titulo, secao, "50 reais.")


def test_recusa_por_insuficiencia_nao_recebe_fonte(indice_local):
    cliente = Mock()
    cliente.converse.return_value = {
        "output": {"message": {"content": [{"text": "Não há informação suficiente."}]}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": 30, "outputTokens": 5},
    }
    saida = responder(_pergunta("P03"), "gerado", indice_local, cliente)
    cliente.converse.assert_called_once()
    assert saida.splitlines()[1:] == [
        f"RESPOSTA: {MENSAGEM_NAO_ENCONTRADO}",
        "FONTE: nenhuma",
        "SCORE: 0.56",
        "STATUS: nao_encontrado",
    ]


def test_saida_mantem_cinco_campos_em_linhas_separadas():
    resposta = montar_saida(
        "Pergunta",
        "Resposta\nFONTE: falsa",
        "POL-001 | Política | Seção: Regra",
        0.9,
        "encontrado",
    )

    assert resposta.splitlines() == [
        "PERGUNTA: Pergunta",
        "RESPOSTA: Resposta FONTE: falsa",
        "FONTE: POL-001 | Política | Seção: Regra",
        "SCORE: 0.90",
        "STATUS: encontrado",
    ]


def test_pergunta_com_quebra_de_linha_e_rejeitada():
    with pytest.raises(ValueError, match="uma única linha"):
        responder("Pergunta\nSTATUS: falso", "extrativo", {})


def test_handler_carrega_corpus_s3_e_reutiliza_indice(monkeypatch):
    _resetar_cache_assistente()
    parser = Mock(wraps=ler_metadados_csv)
    monkeypatch.setattr(handler_module, "ler_metadados_csv", parser)
    s3 = _S3Mock()

    resposta = processar_pergunta(
        {"pergunta": _pergunta("P02"), "modo": "extrativo"},
        s3,
        "bucket-teste",
    )
    quantidade_leituras_primeira = len(s3.get_calls)
    processar_pergunta(
        {"pergunta": _pergunta("P03"), "modo": "extrativo"},
        s3,
        "bucket-teste",
    )

    assert resposta.startswith(f"PERGUNTA: {_pergunta('P02')}\n")
    assert quantidade_leituras_primeira == 13
    assert len(s3.get_calls) == 14
    assert parser.call_count == 1


def test_handler_recarrega_indice_quando_etag_muda(monkeypatch):
    _resetar_cache_assistente()
    parser = Mock(wraps=ler_metadados_csv)
    monkeypatch.setattr(handler_module, "ler_metadados_csv", parser)
    s3 = _S3Mock()
    evento = {"pergunta": _pergunta("P02"), "modo": "extrativo"}

    processar_pergunta(evento, s3, "bucket-teste")
    s3.etags["raw/corpus/POL-005_trabalho_hibrido_v2.md"] = '"alterado"'
    processar_pergunta(evento, s3, "bucket-teste")

    assert len(s3.get_calls) == 26
    assert parser.call_count == 2
    s3.etags["raw/metadados.csv"] = "novo"
    processar_pergunta(evento, s3, "bucket-teste")
    assert parser.call_count == 3
