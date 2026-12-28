import pytest

from infra.config import nome_bucket


def test_nome_bucket_inclui_id_da_conta():
    assert nome_bucket("123456789012") == "ht-datalake-123456789012"


@pytest.mark.parametrize("conta_id", ["", "123", "12345678901x", "1234567890123"])
def test_nome_bucket_rejeita_id_invalido(conta_id):
    with pytest.raises(ValueError, match="12 dígitos"):
        nome_bucket(conta_id)
