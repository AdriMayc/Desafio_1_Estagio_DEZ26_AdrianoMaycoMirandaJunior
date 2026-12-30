import re

REGIAO = "us-east-1"
PERFIL_AWS = "ht-desafio"
BUCKET_PREFIXO = "ht-datalake"
VERSAO_PYTHON_LAMBDA = "3.13"
RUNTIME_LAMBDA = f"python{VERSAO_PYTHON_LAMBDA}"
ARQUITETURA_LAMBDA = "x86_64"
MEMORIA_INGESTAO_MB = 128
TIMEOUT_INGESTAO_SEGUNDOS = 30
MEMORIA_PROCESSAMENTO_MB = 512
TIMEOUT_PROCESSAMENTO_SEGUNDOS = 60
MEMORIA_ASSISTENTE_MB = 512
TIMEOUT_ASSISTENTE_SEGUNDOS = 60
MODELO_BEDROCK = "amazon.nova-lite-v1:0"
THRESHOLD = 0.30
LIMITE_PERGUNTA_CARACTERES = 1000
LIMITE_SAIDA_BEDROCK_TOKENS = 256
METADADOS_KEY = "raw/metadados.csv"
CORPUS_PREFIX = "raw/corpus/"
ATHENA_RESULTS_PREFIX = "refined/athena-results/"
ATHENA_RESULTS_RETENTION_DAYS = 14
PIPELINE_VERSION = "1"
BANCO_GLUE = "ht_datalake"
WORKGROUP_ATHENA = "ht-wg"

NOME_INGESTAO = "ht-ingestao"
NOME_PROCESSAMENTO = "ht-processamento"
NOME_ASSISTENTE = "ht-assistente"


def nome_bucket(conta_id: str) -> str:
    if re.fullmatch(r"[0-9]{12}", conta_id) is None:
        raise ValueError("O ID da conta AWS deve conter exatamente 12 dígitos.")
    return f"{BUCKET_PREFIXO}-{conta_id}"

