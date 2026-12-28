import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from infra.empacotar_lambdas import (
    AVISO_ZIP_BYTES,
    LIMITE_EXTRAIDO_BYTES,
    LIMITE_ZIP_BYTES,
    _adicionar_codigo,
    _classificar_tamanho_zip,
    _instalar_pyarrow_linux,
    _instalar_assistente_linux,
    _motivo_arquivo_proibido,
    _plataforma_linux,
    _requisitos_assistente,
    _validar_estrutura,
    _validar_limite_extraido,
    empacotar_lambdas,
    main,
)

RAIZ_PROJETO = Path(__file__).resolve().parents[1]


def _instalar_pyarrow_falso(arquitetura, destino, raiz_projeto):
    del raiz_projeto
    sufixo = {
        "x86_64": "x86_64",
        "arm64": "aarch64",
    }[arquitetura]
    arquivos = {
        "pyarrow/__init__.py": b"__version__ = '23.0.0'\n",
        f"pyarrow/_core.cpython-313-{sufixo}-linux-gnu.so": b"linux-wheel",
        "pyarrow.libs/libarrow.so.2300": b"shared-library",
        "pyarrow-23.0.0.dist-info/METADATA": b"Name: pyarrow\nVersion: 23.0.0\n",
        "pyarrow/tests/test_fake.py": b"not packaged",
        "pyarrow/docs/guide.md": b"not packaged",
    }
    for nome, conteudo in arquivos.items():
        caminho = destino / nome
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_bytes(conteudo)


def _instalar_assistente_falso(arquitetura, destino, raiz_projeto):
    del raiz_projeto
    sufixo = {
        "x86_64": "x86_64",
        "arm64": "aarch64",
    }[arquitetura]
    ext = f"cpython-313-{sufixo}-linux-gnu.so"
    arquivos = {
        "cloudpickle/__init__.py": b"",
        "cloudpickle-3.1.3.dist-info/METADATA": b"Name: cloudpickle\nVersion: 3.1.3\n",
        "joblib/__init__.py": b"",
        "joblib-1.6.0.dist-info/METADATA": b"Name: joblib\nVersion: 1.6.0\n",
        "narwhals/__init__.py": b"",
        "narwhals-2.31.0.dist-info/METADATA": b"Name: narwhals\nVersion: 2.31.0\n",
        "numpy/__init__.py": b"",
        f"numpy/_core/_multiarray_umath.{ext}": b"numpy-extension",
        "numpy.libs/libopenblas.so": b"numpy-library",
        "numpy-2.6.0.dist-info/METADATA": b"Name: numpy\nVersion: 2.6.0\n",
        "pandas/__init__.py": b"",
        "pandas-3.1.2.dist-info/METADATA": b"Name: pandas\nVersion: 3.1.2\n",
        "scipy/__init__.py": b"",
        f"scipy/special/_ufuncs.{ext}": b"scipy-extension",
        "scipy.libs/libscipy.so": b"scipy-library",
        "scipy-1.18.1.dist-info/METADATA": b"Name: scipy\nVersion: 1.18.1\n",
        "sklearn/__init__.py": b"",
        f"sklearn/utils/_isfinite.{ext}": b"sklearn-extension",
        "scikit_learn-1.10.0.dist-info/METADATA": (
            b"Name: scikit-learn\nVersion: 1.10.0\n"
        ),
        "scikit_learn.libs/libgomp.so.1": b"sklearn-library",
        "threadpoolctl.py": b"",
        "threadpoolctl-3.8.0.dist-info/METADATA": (
            b"Name: threadpoolctl\nVersion: 3.8.0\n"
        ),
        "tzdata/__init__.py": b"",
        "tzdata-2026.6.dist-info/METADATA": b"Name: tzdata\nVersion: 2026.6\n",
    }
    for nome, conteudo in arquivos.items():
        caminho = destino / nome
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_bytes(conteudo)


@pytest.mark.parametrize(
    ("arquitetura", "plataforma"),
    [
        ("x86_64", "manylinux_2_28_x86_64"),
        ("arm64", "manylinux_2_28_aarch64"),
    ],
)
def test_plataforma_linux_e_explicita_por_arquitetura(arquitetura, plataforma):
    assert _plataforma_linux(arquitetura) == plataforma


def test_arquitetura_desconhecida_e_rejeitada():
    with pytest.raises(ValueError, match="x86_64.*arm64"):
        _plataforma_linux("win_amd64")


def test_cli_adota_x86_64_quando_arquitetura_nao_e_informada(monkeypatch):
    chamadas = []
    monkeypatch.setattr(
        "infra.empacotar_lambdas.empacotar_lambdas",
        lambda arquitetura: chamadas.append(arquitetura) or [],
    )

    main([])

    assert chamadas == ["x86_64"]


@pytest.mark.parametrize("arquitetura", ["x86_64", "arm64"])
def test_empacota_tres_lambdas_sem_corpus_e_com_dependencias_minimas(
    tmp_path,
    arquitetura,
):
    saida = tmp_path / "dist" / "lambda"
    staging = tmp_path / ".lambda-build"

    resultados = empacotar_lambdas(
        arquitetura,
        raiz_projeto=RAIZ_PROJETO,
        diretorio_saida=saida,
        diretorio_temporario=staging,
        instalador_pyarrow=_instalar_pyarrow_falso,
        instalador_assistente=_instalar_assistente_falso,
    )

    assert [resultado.nome for resultado in resultados] == [
        "ht-ingestao",
        "ht-processamento",
        "ht-assistente",
    ]
    assert all(resultado.arquitetura == arquitetura for resultado in resultados)

    por_nome = {resultado.nome: resultado for resultado in resultados}
    ingestao = por_nome["ht-ingestao"]
    processamento = por_nome["ht-processamento"]
    assistente = por_nome["ht-assistente"]
    assert ingestao.caminho == saida / f"ht-ingestao-{arquitetura}.zip"
    assert processamento.caminho == saida / f"ht-processamento-{arquitetura}.zip"
    assert assistente.caminho == saida / f"ht-assistente-{arquitetura}.zip"
    assert ingestao.dependencias == ()
    assert processamento.dependencias == ("pyarrow==23.0.0",)
    assert assistente.dependencias == _requisitos_assistente(RAIZ_PROJETO)

    for resultado in resultados:
        assert resultado.caminho.is_file()
        assert resultado.bytes_compactados == resultado.caminho.stat().st_size
        with zipfile.ZipFile(resultado.caminho) as pacote:
            assert pacote.testzip() is None
            nomes = pacote.namelist()
            assert all(not nome.startswith("Desafio_") for nome in nomes)
            assert all(
                not nome.lower().endswith((".md", ".pyc", ".zip", ".whl"))
                for nome in nomes
            )
            assert all(
                parte not in {"tests", "docs", "corpus", "__pycache__"}
                for nome in nomes
                for parte in Path(nome).parts
            )
            assert "metadados.csv" not in nomes
            assert not any(
                nome.split("/", 1)[0].split("-", 1)[0]
                in {"boto3", "botocore", "s3transfer", "jmespath"}
                for nome in nomes
            )
            assert resultado.quantidade_arquivos == len(
                [info for info in pacote.infolist() if not info.is_dir()]
            )
            assert resultado.bytes_descompactados == sum(
                info.file_size
                for info in pacote.infolist()
                if not info.is_dir()
            )

    with zipfile.ZipFile(ingestao.caminho) as pacote_ingestao:
        nomes_ingestao = pacote_ingestao.namelist()
        assert "src/ingestao/handler.py" in nomes_ingestao
        assert "src/observabilidade.py" in nomes_ingestao
        assert "infra/config.py" in nomes_ingestao
        assert not any(nome.startswith("pyarrow/") for nome in nomes_ingestao)

    with zipfile.ZipFile(processamento.caminho) as pacote_processamento:
        nomes_processamento = pacote_processamento.namelist()
        assert "src/processamento/handler.py" in nomes_processamento
        assert "src/processamento/extrair.py" in nomes_processamento
        assert "src/processamento/metadados.py" in nomes_processamento
        assert "src/observabilidade.py" in nomes_processamento
        assert "infra/config.py" in nomes_processamento
        assert "pyarrow/__init__.py" in nomes_processamento

    with zipfile.ZipFile(assistente.caminho) as pacote_assistente:
        nomes_assistente = pacote_assistente.namelist()
        assert "src/assistente/handler.py" in nomes_assistente
        assert "src/assistente/buscar.py" in nomes_assistente
        assert "src/processamento/metadados.py" in nomes_assistente
        assert "numpy/__init__.py" in nomes_assistente
        assert "pandas/__init__.py" in nomes_assistente
        assert "scipy/__init__.py" in nomes_assistente
        assert "sklearn/__init__.py" in nomes_assistente
        assert "threadpoolctl.py" in nomes_assistente
        assert not any(nome.startswith(("boto3/", "botocore/")) for nome in nomes_assistente)


def test_instalador_restringe_wheel_a_linux_python313_e_arquitetura(
    monkeypatch,
    tmp_path,
):
    chamadas = []

    def fake_run(comando, **kwargs):
        chamadas.append(comando)
        assert kwargs["check"] is False
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    _instalar_pyarrow_linux("arm64", tmp_path / "target", RAIZ_PROJETO)

    comando = chamadas[0]
    assert "--only-binary=:all:" in comando
    assert "--no-deps" in comando
    assert "--platform" in comando
    assert comando[comando.index("--platform") + 1] == "manylinux_2_28_aarch64"
    assert comando[comando.index("--python-version") + 1] == "3.13"
    assert comando[comando.index("--abi") + 1] == "cp313"


def test_instalador_assistente_restringe_wheels_a_linux_python313(
    monkeypatch,
    tmp_path,
):
    chamadas = []

    def fake_run(comando, **kwargs):
        chamadas.append(comando)
        assert kwargs["check"] is False
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    _instalar_assistente_linux("x86_64", tmp_path / "target", RAIZ_PROJETO)

    comando = chamadas[0]
    assert "--only-binary=:all:" in comando
    assert "--no-deps" in comando
    assert comando[comando.index("--platform") + 1] == "manylinux_2_28_x86_64"
    assert comando[comando.index("--python-version") + 1] == "3.13"
    assert comando[comando.index("--abi") + 1] == "cp313"
    assert set(_requisitos_assistente(RAIZ_PROJETO)).issubset(set(comando))


def test_validador_rejeita_arquivo_de_corpus_ou_credencial():
    assert _motivo_arquivo_proibido("raw/corpus/POL-001.md")
    assert _motivo_arquivo_proibido("infra/.env")
    assert _motivo_arquivo_proibido("secrets/access.pem")
    assert _motivo_arquivo_proibido("tests/test_pipeline.py")


def test_estrutura_rejeita_arquivo_proibido_no_zip():
    arquivos = {}
    _adicionar_codigo(arquivos, "ht-ingestao", RAIZ_PROJETO)
    arquivos["infra/.env"] = b"not-a-real-secret"

    with pytest.raises(RuntimeError, match="Arquivo proibido"):
        _validar_estrutura(arquivos, "ht-ingestao", "x86_64")


def test_valida_limite_descompactado_e_rejeita_excesso():
    _validar_limite_extraido(LIMITE_EXTRAIDO_BYTES, "ht-processamento")

    with pytest.raises(RuntimeError, match=str(LIMITE_EXTRAIDO_BYTES)):
        _validar_limite_extraido(LIMITE_EXTRAIDO_BYTES + 1, "ht-processamento")


def test_classifica_zip_proximo_ou_acima_do_limite_direto():
    assert "PRÓXIMO" in _classificar_tamanho_zip(AVISO_ZIP_BYTES)
    assert "Abaixo" in _classificar_tamanho_zip(AVISO_ZIP_BYTES - 1)
    assert "S3" in _classificar_tamanho_zip(LIMITE_ZIP_BYTES + 1)
