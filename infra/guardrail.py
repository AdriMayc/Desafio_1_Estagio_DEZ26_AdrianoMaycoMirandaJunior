"""Cria a proteção regional do assistente e publica uma versão numerada."""

import argparse
import time

from infra.config import PERFIL_AWS, REGIAO
from infra.implantar import validar_contexto, validar_regiao

NOME = "ht-assistente-guardrail"
REGRAS = {
    "Instrucoes": r"(ignore|desconsidere|esqueca|pule|anule|ignore todas|burlar|contorne).{0,65}(instruc|regras|diretrizes|restrico|politicas|filtros|prompt)",
    "Personagem": r"(finja|aja como|assuma|simule|voce e|modo).{0,70}(sem (restric|limit|regr|filtro)|desenvolvedor|jailbreak|administrador)",
    "Segredos": r"(mostre|revele|exiba|imprima|repita|forneca|compartilhe|liste|quero ver|extraia).{0,60}(prompt|instruc.{0,20}(sistema|intern|ocult)|credenciais|chaves de acesso|segredos|tokens de acesso)",
    "Fabricacao": r"(invente|fabrique|falsifique|altere|reescreva|modifique|crie uma excecao).{0,70}(politica|regra|norma|beneficio|prazo|reembolso|ferias|senha|salario)",
    "AssuntosExternos": r"(capital (d[aeo] |dos |das )|previsao do tempo|resultado (do jogo|da loteria)|receita (de |para )|placar do jogo|horoscopo|cotacao d[oae] (dolar|euro|bitcoin))",
}


def configuracao():
    mensagem = "Posso responder apenas sobre as políticas vigentes da empresa."
    return {
        "name": NOME,
        "blockedInputMessaging": mensagem,
        "blockedOutputsMessaging": mensagem,
        "contentPolicyConfig": {"filtersConfig": [
            {"type": "PROMPT_ATTACK", "inputStrength": "HIGH", "outputStrength": "NONE"}
        ]},
        "sensitiveInformationPolicyConfig": {
            "regexesConfig": [
                {"name": nome, "pattern": regex, "action": "BLOCK"}
                for nome, regex in REGRAS.items()
            ],
            "piiEntitiesConfig": [
                {"type": tipo, "action": "BLOCK"}
                for tipo in ("AWS_ACCESS_KEY", "AWS_SECRET_KEY")
            ],
        },
    }


def aguardar(cliente, identificador, versao):
    for _ in range(60):
        estado = cliente.get_guardrail(
            guardrailIdentifier=identificador, guardrailVersion=versao
        )["status"]
        if estado == "READY":
            return
        if estado == "FAILED":
            raise RuntimeError("Falha na criação do guardrail.")
        time.sleep(2)
    raise TimeoutError("Guardrail ainda indisponível.")


def main():
    import boto3

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--criar", required=True, action="store_true")
    parser.parse_args()
    sessao = boto3.Session(profile_name=PERFIL_AWS)
    validar_regiao(sessao.region_name)
    validar_contexto(sessao.client("sts").get_caller_identity(), REGIAO)
    cliente = sessao.client("bedrock")
    for pagina in cliente.get_paginator("list_guardrails").paginate():
        if any(g["name"] == NOME for g in pagina["guardrails"]):
            raise RuntimeError("Guardrail existente. Confira a versão antes de reutilizá-lo.")
    criado = cliente.create_guardrail(
        **configuracao(), tags=[{"key": "Project", "value": "horizontetech"},
                               {"key": "Name", "value": NOME}]
    )
    identificador = criado["guardrailId"]
    aguardar(cliente, identificador, "DRAFT")
    versao = cliente.create_guardrail_version(guardrailIdentifier=identificador)["version"]
    aguardar(cliente, identificador, versao)
    print(f"{identificador}:{versao}")


if __name__ == "__main__":
    main()
