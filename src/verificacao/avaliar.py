"""Executa o gabarito com simulação local ou Lambda explicitamente autorizada."""

import argparse
import base64
import csv
import io
import json
import math
import time
from contextlib import redirect_stdout
from functools import partial
from pathlib import Path
from unittest.mock import Mock

from botocore.client import BaseClient

from infra.config import NOME_ASSISTENTE, PERFIL_AWS
from infra.implantar import validar_regiao
from src.assistente.buscar import configurar_indice
from src.assistente.indexar import criar_chunks, criar_documentos
from src.assistente.responder import MENSAGEM_NAO_ENCONTRADO, responder
from src.processamento.metadados import ler_metadados_csv

RAIZ = Path(__file__).resolve().parents[2]
MODOS = ("extrativo", "gerado")
CAMPOS = ["PERGUNTA", "RESPOSTA", "FONTE", "SCORE", "STATUS"]


def _simulador():
    metadados = ler_metadados_csv((RAIZ / "metadados.csv").read_bytes())
    arquivos = {p.name: p.read_bytes() for p in (RAIZ / "corpus").glob("*.md")}
    documentos, titulos = criar_documentos(metadados, arquivos)
    configurar_indice(criar_chunks(documentos))
    modelo = Mock()
    modelo.converse.return_value = {
        "output": {"message": {"role": "assistant", "content": [{"text": "SIMULAÇÃO sem inferência."}]}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": 150, "outputTokens": 8, "totalTokens": 158},
    }

    def executar(pergunta: str, modo: str) -> tuple[str, str]:
        with redirect_stdout(io.StringIO()) as logs:
            texto = responder(pergunta, modo, titulos, modelo)
        return texto, logs.getvalue()

    return executar


def _invocar(cliente: BaseClient, pergunta: str, modo: str) -> tuple[str, str]:
    resposta = cliente.invoke(
        FunctionName=NOME_ASSISTENTE, InvocationType="RequestResponse", LogType="Tail",
        Payload=json.dumps({"pergunta": pergunta, "modo": modo}).encode(),
    )
    with resposta["Payload"] as corpo:
        if resposta.get("FunctionError") or resposta["StatusCode"] != 200:
            raise RuntimeError("Falha da Lambda. Consulte o grupo de logs do assistente.")
        texto = json.loads(corpo.read())
    return texto, base64.b64decode(resposta["LogResult"]).decode("utf8", errors="replace")


def _metricas(logs: str, inferencia: bool) -> dict:
    eventos = {}
    for linha in logs.splitlines():
        if not linha.startswith("{"):
            continue
        registro = json.loads(linha)
        if registro.get("resultado") == "concluido":
            eventos[registro["evento"]] = registro["detalhes"]
    if "assistente:responder" not in eventos or ("bedrock:converse" in eventos) != inferencia:
        raise RuntimeError("Logs incompletos ou chamada ao modelo incompatível com a busca.")
    return eventos.get("bedrock:converse", {"tokens_entrada": 0, "tokens_saida": 0})


def _validar_gabarito(caso: dict[str, str], campos: dict[str, str]) -> None:
    documento = caso["doc_esperado"]
    if documento == "nao_encontrado":
        correto = (
            campos["STATUS"] == "nao_encontrado"
            and campos["FONTE"] == "nenhuma"
            and campos["RESPOSTA"] == MENSAGEM_NAO_ENCONTRADO
        )
    else:
        correto = (
            campos["STATUS"] == "encontrado"
            and campos["FONTE"].startswith(f"{documento} | ")
            and campos["FONTE"].endswith(f"Seção: {caso['secao_esperada']}")
        )
    if not correto:
        raise RuntimeError(f"Resposta divergente do gabarito em {caso['pergunta_id']}.")


def avaliar(destino: Path, entrada: float, saida: float, cliente: BaseClient | None = None) -> None:
    if not all(math.isfinite(p) and p >= 0 for p in (entrada, saida)):
        raise ValueError("Tarifas devem ser finitas e não negativas.")
    if cliente is None:
        executar = _simulador()
    else:
        executar = partial(_invocar, cliente)

    with (RAIZ / "perguntas_gabarito.csv").open(encoding="utf8", newline="") as f:
        casos = list(csv.DictReader(f))
    if [c["pergunta_id"] for c in casos] != [f"P{i:02}" for i in range(1, 11)]:
        raise ValueError("Gabarito incompleto ou fora da ordem P01 a P10.")

    destino.parent.mkdir(parents=True, exist_ok=True)
    with destino.open("x", encoding="utf8", newline="") as f:
        for i, caso in enumerate(casos):
            linha = {"execucao": "SIMULAÇÃO" if cliente is None else "AWS", **caso}
            comum = None
            linha.update(modelo="", ms_modelo="", tokens_entrada=0, tokens_saida=0)
            for modo in (MODOS if i % 2 == 0 else reversed(MODOS)):
                inicio = time.perf_counter()
                texto, logs = executar(caso["pergunta"], modo)
                linha[f"ms_{modo}"] = round((time.perf_counter() - inicio) * 1000, 3)
                linha[f"indice_reconstruido_{modo}"] = "assistente:indice" in logs
                linha[f"saida_{modo}"] = texto
                partes = [l.split(": ", 1) for l in texto.splitlines()]
                if [p[0] for p in partes] != CAMPOS or any(len(p) != 2 for p in partes):
                    raise RuntimeError("Resposta fora do formato de cinco campos.")
                campos = dict(partes)
                _validar_gabarito(caso, campos)
                linha[f"resposta_{modo}"] = campos.pop("RESPOSTA")
                if campos["PERGUNTA"] != caso["pergunta"] or (comum and comum != campos):
                    raise RuntimeError("Metadados divergentes nos dois modos.")
                comum = campos
                uso = _metricas(logs, modo == "gerado" and campos["STATUS"] == "encontrado")
                if modo == "gerado":
                    linha.update(
                        modelo=uso.get("modelo", ""),
                        ms_modelo=uso.get("latencia_ms", ""),
                        tokens_entrada=uso["tokens_entrada"],
                        tokens_saida=uso["tokens_saida"],
                    )
            linha.update({k.lower(): v for k, v in campos.items() if k != "PERGUNTA"})
            custo = (linha["tokens_entrada"] * entrada + linha["tokens_saida"] * saida) / 1e6
            linha.update(usd_milhao_entrada=entrada, usd_milhao_saida=saida,
                         custo_inferencia_usd=f"{custo:.10f}", fidelidade_humana="")
            if i == 0:
                gravador = csv.DictWriter(f, fieldnames=list(linha))
                gravador.writeheader()
            gravador.writerow(linha)
            f.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aws", action="store_true", help="Invoca a Lambda real 20 vezes.")
    parser.add_argument("--destino", type=Path, required=True)
    parser.add_argument("--entrada", type=float, help="US$ por milhão de tokens de entrada")
    parser.add_argument("--saida", type=float, help="US$ por milhão de tokens de saída")
    args = parser.parse_args()
    cliente = None
    if args.aws:
        import boto3
        from botocore.config import Config

        if args.entrada is None or args.saida is None:
            parser.error("Informe as duas tarifas vigentes para a avaliação AWS.")
        sessao = boto3.Session(profile_name=PERFIL_AWS)
        validar_regiao(sessao.region_name)
        cliente = sessao.client("lambda", config=Config(
            read_timeout=120, retries={"total_max_attempts": 1}
        ))
    avaliar(args.destino, 0.06 if args.entrada is None else args.entrada,
            0.24 if args.saida is None else args.saida, cliente)


if __name__ == "__main__":
    main()
