import pytest

from infra.iam import carregar_documentos_iam

CONTA_ID = "123456789012"
NOME_BUCKET = f"ht-datalake-{CONTA_ID}"


@pytest.fixture
def documentos_iam():
    return carregar_documentos_iam(CONTA_ID)


def _acoes(statement):
    action = statement["Action"]
    return action if isinstance(action, list) else [action]


def test_carrega_templates_sem_marcadores_ou_recursos_amplos(documentos_iam):
    assert set(documentos_iam) == {
        "trust_lambda",
        "ht-ingestao-role",
        "ht-processamento-role",
        "ht-assistente-role",
    }

    for documento in documentos_iam.values():
        for statement in documento["Statement"]:
            assert all(
                action != "*" and not action.endswith(":*")
                for action in _acoes(statement)
            )

            resource = statement.get("Resource", [])
            resources = resource if isinstance(resource, list) else [resource]
            assert "*" not in resources

            texto = str(statement)
            assert "${" not in texto


def test_trust_policy_permite_somente_lambda(documentos_iam):
    trust = documentos_iam["trust_lambda"]

    assert trust["Statement"] == [
        {
            "Effect": "Allow",
            "Principal": {"Service": "lambda.amazonaws.com"},
            "Action": "sts:AssumeRole",
        }
    ]


def test_ingestao_nao_recebe_permissoes_s3(documentos_iam):
    ingestao = documentos_iam["ht-ingestao-role"]
    actions = [
        action for statement in ingestao["Statement"] for action in _acoes(statement)
    ]

    assert not any(action.startswith("s3:") for action in actions)
    assert "lambda:InvokeFunction" in actions


def test_processamento_fica_limitado_aos_prefixos_necessarios(documentos_iam):
    processamento = documentos_iam["ht-processamento-role"]
    bucket_arn = f"arn:aws:s3:::{NOME_BUCKET}"
    s3_statements = [
        statement
        for statement in processamento["Statement"]
        if any(action.startswith("s3:") for action in _acoes(statement))
    ]

    for statement in s3_statements:
        resource = statement["Resource"]
        resources = resource if isinstance(resource, list) else [resource]
        assert all(
            item == bucket_arn or item.startswith(f"{bucket_arn}/")
            for item in resources
        )

    delete_statement = next(
        statement
        for statement in s3_statements
        if statement["Action"] == "s3:DeleteObject"
    )
    assert set(delete_statement["Resource"]) == {
        f"{bucket_arn}/trusted/chunks/status={status}/*.parquet"
        for status in ("vigente", "revogada")
    }
    escrita = next(st for st in s3_statements if st["Action"] == "s3:PutObject")
    assert set(escrita["Resource"]) == {
        *delete_statement["Resource"],
        f"{bucket_arn}/trusted/documentos/documentos.parquet",
        f"{bucket_arn}/trusted/_controle/*.json",
    }

    list_statement = next(
        statement
        for statement in s3_statements
        if statement["Action"] == "s3:ListBucket"
    )
    assert list_statement["Resource"] == bucket_arn
    assert set(list_statement["Condition"]["StringLike"]["s3:prefix"]) == {
        "raw/metadados.csv", "raw/corpus/",
        "trusted/_controle/*.json", "trusted/chunks/status=",
    }


def test_assistente_le_somente_corpus_e_metadados_e_nao_chama_bedrock(
    documentos_iam,
):
    assistente = documentos_iam["ht-assistente-role"]
    get_statement = next(
        statement
        for statement in assistente["Statement"]
        if statement["Action"] == "s3:GetObject"
    )

    assert set(get_statement["Resource"]) == {
        f"{NOME_BUCKET_ARN}/raw/corpus/*.md",
        f"{NOME_BUCKET_ARN}/raw/metadados.csv",
    }
    assert not any(
        action == "bedrock:InvokeModel"
        for statement in assistente["Statement"]
        for action in _acoes(statement)
    )

    list_statement = next(
        statement
        for statement in assistente["Statement"]
        if statement["Action"] == "s3:ListBucket"
    )
    assert list_statement["Resource"] == NOME_BUCKET_ARN
    assert set(list_statement["Condition"]["StringLike"]["s3:prefix"]) == {
        "raw/corpus/",
    }


NOME_BUCKET_ARN = f"arn:aws:s3:::{NOME_BUCKET}"


def test_id_conta_invalido_nao_carrega_politicas():
    with pytest.raises(ValueError, match="12 dígitos"):
        carregar_documentos_iam("not-an-account")

def test_bedrock_somente_para_modelo_regional_explicito():
    docs = carregar_documentos_iam(CONTA_ID, "amazon.nova-lite-v1:0")
    assert [(nome, st["Resource"]) for nome, doc in docs.items()
            for st in doc["Statement"] if "bedrock:InvokeModel" in _acoes(st)] == [
        ("ht-assistente-role", "arn:aws:bedrock:us-east-1::foundation-model/amazon.nova-lite-v1:0")
    ]
    for modelo in ("*", "amazon.*", "arn:aws:bedrock:::*", ""):
        with pytest.raises(ValueError):
            carregar_documentos_iam(CONTA_ID, modelo)
