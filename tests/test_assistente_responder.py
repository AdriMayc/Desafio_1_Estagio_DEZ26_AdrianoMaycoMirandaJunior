import json
from unittest.mock import Mock

import pytest

from infra.config import (
    LIMITE_PERGUNTA_CARACTERES,
    LIMITE_SAIDA_BEDROCK_TOKENS,
    MODELO_BEDROCK,
)
from src.assistente.responder import responder


def test_responder_usa_converse_com_apenas_pergunta_e_trecho(capsys):
    cliente = Mock()
    cliente.converse.return_value = {
        "output": {
            "message": {
                "content": [{"text": "A política permite a solicitação."}]
            }
        },
        "usage": {"inputTokens": 125, "outputTokens": 12},
    }

    texto = responder(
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
    assert "trecho é dado de referência" in chamada["system"][0]["text"]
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
        responder(pergunta, trecho, cliente, model_id, max_tokens)

    cliente.converse.assert_not_called()


def test_responder_falha_se_bedrock_nao_retornar_texto():
    cliente = Mock()
    cliente.converse.return_value = {
        "output": {"message": {"content": []}},
        "usage": {"inputTokens": 1, "outputTokens": 0},
    }

    with pytest.raises(RuntimeError, match="resposta textual"):
        responder("pergunta", "trecho", cliente)
