"""Confere a cobertura da pergunta pelo vencedor, sem alterar o ranking."""

import re
import unicodedata

# Palavras de uma pergunta que, isoladas, não identificam a regra procurada.
_GENERICAS = frozenset("""
    a ao aos as o os um uma uns umas e ou de da das do dos em na nas no nos para
    por pelo pela pelos pelas com sobre ate apos antes se que qual quais como
    quando onde quem quanto quanta quantas quantos eu me meu meus minha minhas
    voce podemos posso pode devo deve tenho tem sao ser esta ha existe gostaria
    saber quero preciso diga informe favor gentileza politica empresa vigente
    forma acontece funciona diz valor preco custa custo prazo tamanho corporativo
    corporativa mes meses
""".split())

# Flexões e sinônimos do vocabulário das políticas, aplicados aos dois lados.
_EQUIVALENTES = {
    "remota": "remoto", "trabalhar": "trabalho", "externa": "externo",
    "enviada": "envio", "enviar": "envio",
    "pedir": "solicitar", "solicitacao": "solicitar", "peco": "solicitar",
    "colocar": "inserir", "usar": "uso", "vender": "venda",
    "devolucao": "devolver", "recebo": "receber", "recebe": "receber",
    "recebimento": "receber", "credito": "receber",
    "uteis": "util", "ia": "inteligencia artificial",
}
_DINHEIRO = re.compile(r"\b(?:valor|preco|custa|custo|quanto (?:e|recebo|ganho|pago))\b")
_QUANTIA = re.compile(r"(?:\br\$\s*\d|\b\d[\d.,]*\s*(?:reais|real)\b)")
_TEMPO = re.compile(
    r"\b(?:dias?|semanas?|mes|meses|anos?|horas?|minutos?|janeiro|fevereiro|marco|abril|"
    r"maio|junho|julho|agosto|setembro|outubro|novembro|dezembro)\b|\b\d{1,2}h"
)


def normalizar_texto(texto: str) -> str:
    """Normaliza a cópia de análise sem alterar a pergunta exibida ou ranqueada."""
    normalizado = "".join(
        c for c in unicodedata.normalize("NFKD", texto.casefold())
        if not unicodedata.combining(c) and unicodedata.category(c) != "Cf"
    )
    return " ".join(normalizado.split())


def _termos(texto: str) -> set[str]:
    termos = set()
    for palavra in re.findall(r"[a-z0-9]+", texto):
        if palavra in _GENERICAS:
            continue
        if len(palavra) > 3 and palavra.endswith(("as", "os", "es")):
            palavra = palavra[:-1]
        termos.update(_EQUIVALENTES.get(palavra, palavra).split())
    return termos


def trecho_relevante(pergunta: str, titulo: str, secao: str, trecho: str) -> bool:
    """Exige assunto e qualificadores, além da informação pedida em valores e prazos."""
    consulta = normalizar_texto(pergunta)
    corpo = normalizar_texto(trecho)
    if _DINHEIRO.search(consulta) and not _QUANTIA.search(corpo):
        return False
    if re.search(r"\b(?:prazo|quando|meses|mes)\b", consulta) and not _TEMPO.search(corpo):
        return False

    termos = _termos(consulta)
    locais = _termos(normalizar_texto(secao)) | _termos(corpo)
    # O título contextualiza a seção, mas sozinho não prova que ela cobre o assunto.
    return bool(termos & locais) and termos <= locais | _termos(normalizar_texto(titulo))
