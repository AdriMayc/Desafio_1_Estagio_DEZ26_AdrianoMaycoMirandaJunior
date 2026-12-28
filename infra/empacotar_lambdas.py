"""Build and validate Lambda ZIP packages without making AWS calls."""

import argparse
import ast
import os
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable

from infra.config import ARQUITETURA_LAMBDA, VERSAO_PYTHON_LAMBDA

PYTHON_VERSION = VERSAO_PYTHON_LAMBDA
PLATAFORMAS_LINUX = {
    "x86_64": "manylinux_2_28_x86_64",
    "arm64": "manylinux_2_28_aarch64",
}
LIMITE_ZIP_BYTES = 50 * 1024 * 1024
LIMITE_EXTRAIDO_BYTES = 250 * 1024 * 1024
AVISO_ZIP_BYTES = LIMITE_ZIP_BYTES * 85 // 100

_HANDLERS = {
    "ht-ingestao": "src.ingestao.handler.handler",
    "ht-processamento": "src.processamento.handler.handler",
    "ht-assistente": "src.assistente.handler.handler",
}
_DEPENDENCIAS_ASSISTENTE = (
    "cloudpickle",
    "joblib",
    "narwhals",
    "numpy",
    "pandas",
    "scikit-learn",
    "scipy",
    "threadpoolctl",
    "tzdata",
)
_ARQUIVOS_CODIGO = {
    "ht-ingestao": (
        "infra/config.py",
        "src/__init__.py",
        "src/observabilidade.py",
        "src/ingestao/__init__.py",
        "src/ingestao/handler.py",
    ),
    "ht-processamento": (
        "infra/config.py",
        "src/__init__.py",
        "src/observabilidade.py",
        "src/processamento/__init__.py",
        "src/processamento/extrair.py",
        "src/processamento/metadados.py",
        "src/processamento/handler.py",
    ),
    "ht-assistente": (
        "infra/config.py",
        "src/__init__.py",
        "src/observabilidade.py",
        "src/assistente/__init__.py",
        "src/assistente/buscar.py",
        "src/assistente/handler.py",
        "src/assistente/indexar.py",
        "src/assistente/responder.py",
        "src/processamento/__init__.py",
        "src/processamento/metadados.py",
    ),
}
_RAIZES_PERMITIDAS = {
    "ht-ingestao": {"infra", "src"},
    "ht-processamento": {"infra", "src", "pyarrow", "pyarrow.libs"},
    "ht-assistente": {
        "infra",
        "src",
        "cloudpickle",
        "joblib",
        "narwhals",
        "numpy",
        "numpy.libs",
        "pandas",
        "scipy",
        "scipy.libs",
        "sklearn",
        "scikit_learn.libs",
        "threadpoolctl.py",
        "tzdata",
    },
}
_PACOTES_FORNECIDOS_PELO_RUNTIME = {
    "boto3",
    "botocore",
    "dateutil",
    "jmespath",
    "six",
    "s3transfer",
    "urllib3",
}
_MOTIVOS_EXCLUIVEIS_DA_WHEEL = {
    "cache Python",
    "documentação/corpus Markdown",
    "testes da dependência",
}


@dataclass(frozen=True)
class ResultadoPacote:
    nome: str
    handler: str
    arquitetura: str
    caminho: Path
    quantidade_arquivos: int
    bytes_compactados: int
    bytes_descompactados: int
    dependencias: tuple[str, ...]


def _plataforma_linux(arquitetura: str) -> str:
    try:
        return PLATAFORMAS_LINUX[arquitetura]
    except KeyError as error:
        raise ValueError(
            "A arquitetura deve ser 'x86_64' ou 'arm64'."
        ) from error


def _requisito_pyarrow(raiz_projeto: Path) -> str:
    linhas = [
        linha.strip()
        for linha in (raiz_projeto / "requirements.txt")
        .read_text(encoding="utf-8")
        .splitlines()
        if linha.strip().lower().startswith("pyarrow")
    ]
    if len(linhas) != 1 or not linhas[0].startswith("pyarrow=="):
        raise RuntimeError(
            "requirements.txt deve fixar uma única versão de pyarrow "
            "usando pyarrow==<versão>."
        )
    return linhas[0]


def _instalar_pyarrow_linux(
    arquitetura: str,
    destino: Path,
    raiz_projeto: Path,
) -> None:
    comando = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--target",
        str(destino),
        "--no-deps",
        "--only-binary=:all:",
        "--platform",
        _plataforma_linux(arquitetura),
        "--implementation",
        "cp",
        "--python-version",
        PYTHON_VERSION,
        "--abi",
        "cp313",
        _requisito_pyarrow(raiz_projeto),
    ]
    destino.mkdir(parents=True, exist_ok=True)
    resultado = subprocess.run(
        comando,
        check=False,
        capture_output=True,
        text=True,
    )
    if resultado.returncode:
        detalhe = resultado.stderr.strip() or resultado.stdout.strip()
        raise RuntimeError(
            f"Falha ao obter PyArrow para Linux/Python {PYTHON_VERSION}/"
            f"{arquitetura}; pip terminou com código {resultado.returncode}: "
            f"{detalhe}"
        )


def _requisitos_assistente(raiz_projeto: Path) -> tuple[str, ...]:
    linhas = [
        linha.strip()
        for linha in (raiz_projeto / "requirements.txt")
        .read_text(encoding="utf-8")
        .splitlines()
        if linha.strip() and not linha.lstrip().startswith("#")
    ]
    requisitos: list[str] = []
    for dependencia in _DEPENDENCIAS_ASSISTENTE:
        correspondencias = [
            linha
            for linha in linhas
            if linha.lower().startswith(f"{dependencia.lower()}==")
        ]
        if len(correspondencias) != 1:
            raise RuntimeError(
                f"requirements.txt deve fixar uma única versão de "
                f"{dependencia} usando {dependencia}==<versão>."
            )
        requisitos.append(correspondencias[0])
    return tuple(requisitos)


def _instalar_assistente_linux(
    arquitetura: str,
    destino: Path,
    raiz_projeto: Path,
) -> None:
    comando = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--target",
        str(destino),
        "--no-deps",
        "--only-binary=:all:",
        "--platform",
        _plataforma_linux(arquitetura),
        "--implementation",
        "cp",
        "--python-version",
        PYTHON_VERSION,
        "--abi",
        "cp313",
        *_requisitos_assistente(raiz_projeto),
    ]
    destino.mkdir(parents=True, exist_ok=True)
    resultado = subprocess.run(
        comando,
        check=False,
        capture_output=True,
        text=True,
    )
    if resultado.returncode:
        detalhe = resultado.stderr.strip() or resultado.stdout.strip()
        raise RuntimeError(
            f"Falha ao obter dependências do assistente para Linux/"
            f"Python {PYTHON_VERSION}/{arquitetura}; pip terminou com código "
            f"{resultado.returncode}: {detalhe}"
        )


def _motivo_arquivo_proibido(caminho: str) -> str | None:
    partes = PurePosixPath(caminho).parts
    partes_lower = {parte.lower() for parte in partes}
    nome = partes[-1].lower() if partes else ""
    sufixo = PurePosixPath(nome).suffix

    if PurePosixPath(caminho).is_absolute() or ".." in partes:
        return "caminho inseguro"
    if "__pycache__" in partes_lower or sufixo in {".pyc", ".pyo"}:
        return "cache Python"
    if partes_lower & {"docs", "corpus"} or sufixo == ".md":
        return "documentação/corpus Markdown"
    if partes_lower & {"test", "tests"}:
        return "testes da dependência"
    if partes_lower & {".aws", ".git", ".venv", ".lambda-build"}:
        return "arquivo de ambiente ou temporário"
    if nome == ".env" or nome.startswith(".env."):
        return "arquivo de ambiente"
    if nome == "metadados.csv":
        return "metadados do corpus"
    if sufixo in {".pem", ".key", ".p12", ".pfx", ".zip", ".whl", ".tmp"}:
        return "credencial ou arquivo temporário"
    if nome in {"credentials", "id_rsa", "id_ed25519"} or nome.startswith(
        ("id_rsa.", "id_ed25519.")
    ):
        return "credencial"
    if any(
        termo in nome
        for termo in ("credential", "secret", "private_key", "access_key")
    ):
        return "credencial"
    return None


def _adicionar_codigo(
    arquivos: dict[str, bytes],
    nome_pacote: str,
    raiz_projeto: Path,
) -> None:
    for nome in _ARQUIVOS_CODIGO[nome_pacote]:
        caminho = raiz_projeto.joinpath(*PurePosixPath(nome).parts)
        if not caminho.is_file():
            raise FileNotFoundError(f"Arquivo de código necessário ausente: {caminho}")
        arquivos[nome] = caminho.read_bytes()


def _adicionar_pyarrow(
    arquivos: dict[str, bytes],
    diretorio_pyarrow: Path,
) -> int:
    excluidos = 0
    for caminho in sorted(diretorio_pyarrow.rglob("*")):
        if not caminho.is_file():
            continue
        if caminho.is_symlink():
            raise RuntimeError(f"PyArrow contém link simbólico inesperado: {caminho}")

        nome = caminho.relative_to(diretorio_pyarrow).as_posix()
        motivo = _motivo_arquivo_proibido(nome)
        if motivo is not None:
            if motivo in _MOTIVOS_EXCLUIVEIS_DA_WHEEL:
                excluidos += 1
                continue
            raise RuntimeError(f"PyArrow contém arquivo proibido ({motivo}): {nome}")

        raiz = PurePosixPath(nome).parts[0]
        if not (
            raiz == "pyarrow"
            or raiz == "pyarrow.libs"
            or (raiz.startswith("pyarrow-") and raiz.endswith(".dist-info"))
        ):
            raise RuntimeError(
                f"PyArrow instalou arquivo fora dos diretórios esperados: {nome}"
            )
        if nome in arquivos:
            raise RuntimeError(f"Arquivo duplicado no pacote: {nome}")
        arquivos[nome] = caminho.read_bytes()
    return excluidos


def _raiz_assistente_permitida(raiz: str) -> bool:
    if raiz in _RAIZES_PERMITIDAS["ht-assistente"]:
        return True
    if not raiz.endswith(".dist-info"):
        return False
    nome_distribuicao = raiz[: -len(".dist-info")].rsplit("-", 1)[0]
    return nome_distribuicao.replace("_", "-").lower() in _DEPENDENCIAS_ASSISTENTE


def _adicionar_assistente(
    arquivos: dict[str, bytes],
    diretorio_dependencias: Path,
) -> int:
    excluidos = 0
    for caminho in sorted(diretorio_dependencias.rglob("*")):
        if caminho.is_symlink():
            raise RuntimeError(
                f"Dependências do assistente contêm link simbólico inesperado: {caminho}"
            )
        if not caminho.is_file():
            continue

        nome = caminho.relative_to(diretorio_dependencias).as_posix()
        if PurePosixPath(nome).parts[0] == "bin":
            excluidos += 1
            continue
        motivo = _motivo_arquivo_proibido(nome)
        if motivo is not None:
            if motivo in _MOTIVOS_EXCLUIVEIS_DA_WHEEL:
                excluidos += 1
                continue
            raise RuntimeError(
                f"Dependência do assistente contém arquivo proibido ({motivo}): {nome}"
            )

        raiz = PurePosixPath(nome).parts[0]
        if not _raiz_assistente_permitida(raiz):
            raise RuntimeError(
                f"Dependência do assistente instalou arquivo inesperado: {nome}"
            )
        if nome in arquivos:
            raise RuntimeError(f"Arquivo duplicado no pacote: {nome}")
        arquivos[nome] = caminho.read_bytes()
    return excluidos


def _modulo_existe(nome: str, nomes: set[str]) -> bool:
    caminho = nome.replace(".", "/")
    return f"{caminho}.py" in nomes or f"{caminho}/__init__.py" in nomes


def _validar_imports_locais(arquivos: dict[str, bytes]) -> None:
    nomes = set(arquivos)
    for caminho, conteudo in arquivos.items():
        if not caminho.startswith(("src/", "infra/")) or not caminho.endswith(".py"):
            continue
        arvore = ast.parse(conteudo.decode("utf-8"), filename=caminho)
        for no in ast.walk(arvore):
            if isinstance(no, ast.Import):
                modulos = [alias.name for alias in no.names]
            elif isinstance(no, ast.ImportFrom) and no.module and no.level == 0:
                modulos = [no.module]
            else:
                continue

            for modulo in modulos:
                if modulo.split(".", 1)[0] in {"src", "infra"}:
                    if not _modulo_existe(modulo, nomes):
                        raise RuntimeError(
                            f"Import local {modulo!r} em {caminho} "
                            "não está incluído na raiz do ZIP."
                        )


def _validar_estrutura(
    arquivos: dict[str, bytes],
    nome_pacote: str,
    arquitetura: str,
) -> None:
    nomes = set(arquivos)
    obrigatorios = set(_ARQUIVOS_CODIGO[nome_pacote])
    modulo_handler, funcao_handler = _HANDLERS[nome_pacote].rsplit(".", 1)
    arquivo_handler = modulo_handler.replace(".", "/") + ".py"
    obrigatorios.add(arquivo_handler)
    ausentes = obrigatorios - nomes
    if ausentes:
        raise RuntimeError(
            f"Arquivos necessários ausentes no ZIP de {nome_pacote}: "
            f"{', '.join(sorted(ausentes))}."
        )

    arvore_handler = ast.parse(
        arquivos[arquivo_handler].decode("utf-8"),
        filename=arquivo_handler,
    )
    if not any(
        isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef))
        and no.name == funcao_handler
        for no in arvore_handler.body
    ):
        raise RuntimeError(f"Handler ausente: {_HANDLERS[nome_pacote]}.")

    raizes = {PurePosixPath(nome).parts[0] for nome in nomes}
    inesperadas = {
        raiz
        for raiz in raizes
        if raiz not in _RAIZES_PERMITIDAS[nome_pacote]
        and not (
            nome_pacote == "ht-processamento"
            and raiz.startswith("pyarrow-")
            and raiz.endswith(".dist-info")
        )
        and not (
            nome_pacote == "ht-assistente"
            and raiz.endswith(".dist-info")
            and _raiz_assistente_permitida(raiz)
        )
    }
    if inesperadas:
        raise RuntimeError(
            f"Pastas inesperadas na raiz do ZIP: {', '.join(sorted(inesperadas))}."
        )

    arquivos_codigo_permitidos = set(_ARQUIVOS_CODIGO[nome_pacote])
    for nome in nomes:
        motivo = _motivo_arquivo_proibido(nome)
        if motivo:
            raise RuntimeError(f"Arquivo proibido no ZIP ({motivo}): {nome}")
        partes = PurePosixPath(nome).parts
        raiz = partes[0].lower()
        if raiz in {"src", "infra"} and nome not in arquivos_codigo_permitidos:
            raise RuntimeError(f"Arquivo de projeto inesperado no ZIP: {nome}")
        nome_pacote_normalizado = raiz.replace("_", "-")
        if any(
            nome_pacote_normalizado == dependencia
            or nome_pacote_normalizado.startswith(f"{dependencia}-")
            for dependencia in _PACOTES_FORNECIDOS_PELO_RUNTIME
        ):
            raise RuntimeError(
                f"{raiz} é fornecido pelo runtime Lambda e não deve ser empacotado."
            )

    tem_pyarrow = any(
        nome.startswith(("pyarrow/", "pyarrow.libs/", "pyarrow-"))
        for nome in nomes
    )
    if nome_pacote == "ht-ingestao" and tem_pyarrow:
        raise RuntimeError("PyArrow não deve ser incluído no ZIP de ingestão.")
    if nome_pacote == "ht-processamento":
        if not any(nome.startswith("pyarrow/") for nome in nomes):
            raise RuntimeError("PyArrow não foi incluído no ZIP de processamento.")
        sufixo = {
            "x86_64": "x86_64-linux-gnu.so",
            "arm64": "aarch64-linux-gnu.so",
        }[arquitetura]
        extensao_alvo = any(
            nome.lower().endswith(sufixo) and "cpython-313" in nome.lower()
            for nome in nomes
        )
        if not extensao_alvo:
            raise RuntimeError(
                "O ZIP não contém extensão PyArrow Linux CPython 3.13 "
                f"compatível com {arquitetura}."
            )
    if nome_pacote == "ht-assistente":
        raizes_dependencias = {
            PurePosixPath(nome).parts[0] for nome in nomes
        }
        dependencias_ausentes = {
            "cloudpickle",
            "joblib",
            "narwhals",
            "numpy",
            "numpy.libs",
            "pandas",
            "scipy",
            "scipy.libs",
            "sklearn",
            "scikit_learn.libs",
            "threadpoolctl.py",
            "tzdata",
        } - raizes_dependencias
        if dependencias_ausentes:
            raise RuntimeError(
                "Dependências ausentes no ZIP do assistente: "
                f"{', '.join(sorted(dependencias_ausentes))}."
            )

        sufixo = {
            "x86_64": "x86_64-linux-gnu.so",
            "arm64": "aarch64-linux-gnu.so",
        }[arquitetura]
        for raiz in ("numpy/", "scipy/", "sklearn/"):
            extensao_alvo = any(
                nome.startswith(raiz)
                and "cpython-313" in nome.lower()
                and nome.lower().endswith(sufixo)
                for nome in nomes
            )
            if not extensao_alvo:
                raise RuntimeError(
                    f"O ZIP do assistente não contém extensão Linux CPython 3.13 "
                    f"compatível para {raiz.rstrip('/')} ({arquitetura})."
                )
    _validar_imports_locais(arquivos)


def _classificar_tamanho_zip(bytes_compactados: int) -> str:
    if bytes_compactados > LIMITE_ZIP_BYTES:
        return (
            "ACIMA de 50 MiB; implantação deverá usar pacote armazenado no S3 "
            "(nenhum upload foi feito)."
        )
    if bytes_compactados >= AVISO_ZIP_BYTES:
        return (
            "PRÓXIMO do limite de 50 MiB; considere implantação via S3."
        )
    return "Abaixo do limite de upload direto de 50 MiB."


def _criar_zip(caminho: Path, arquivos: dict[str, bytes]) -> None:
    with zipfile.ZipFile(
        caminho,
        mode="w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=9,
    ) as pacote:
        for nome, conteudo in sorted(arquivos.items()):
            info = zipfile.ZipInfo(nome, date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            pacote.writestr(
                info,
                conteudo,
                compress_type=zipfile.ZIP_DEFLATED,
                compresslevel=9,
            )


def _validar_zip(
    caminho_zip: Path,
    nome_pacote: str,
    arquitetura: str,
    caminho_relatorio: Path,
    dependencias: tuple[str, ...],
) -> ResultadoPacote:
    with zipfile.ZipFile(caminho_zip, mode="r") as pacote:
        corrompido = pacote.testzip()
        if corrompido is not None:
            raise RuntimeError(f"Arquivo corrompido no ZIP: {corrompido}")
        infos = [info for info in pacote.infolist() if not info.is_dir()]
        arquivos = {info.filename: pacote.read(info.filename) for info in infos}

    _validar_estrutura(arquivos, nome_pacote, arquitetura)
    bytes_descompactados = sum(info.file_size for info in infos)
    _validar_limite_extraido(bytes_descompactados, nome_pacote)
    return ResultadoPacote(
        nome=nome_pacote,
        handler=_HANDLERS[nome_pacote],
        arquitetura=arquitetura,
        caminho=caminho_relatorio,
        quantidade_arquivos=len(infos),
        bytes_compactados=caminho_zip.stat().st_size,
        bytes_descompactados=bytes_descompactados,
        dependencias=dependencias,
    )


def _validar_limite_extraido(bytes_descompactados: int, nome_pacote: str) -> None:
    if bytes_descompactados > LIMITE_EXTRAIDO_BYTES:
        raise RuntimeError(
            f"O ZIP de {nome_pacote} descompacta para {bytes_descompactados} bytes; "
            f"o limite é {LIMITE_EXTRAIDO_BYTES} bytes."
        )


InstaladorPyArrow = Callable[[str, Path, Path], None]
InstaladorAssistente = Callable[[str, Path, Path], None]


def empacotar_lambdas(
    arquitetura: str = ARQUITETURA_LAMBDA,
    *,
    raiz_projeto: Path | None = None,
    diretorio_saida: Path | None = None,
    diretorio_temporario: Path | None = None,
    instalador_pyarrow: InstaladorPyArrow | None = None,
    instalador_assistente: InstaladorAssistente | None = None,
) -> list[ResultadoPacote]:
    _plataforma_linux(arquitetura)
    raiz = raiz_projeto or Path(__file__).resolve().parents[1]
    saida = diretorio_saida or raiz / "dist" / "lambda"
    temporario = diretorio_temporario or raiz / ".lambda-build"
    instalador_arrow = instalador_pyarrow or _instalar_pyarrow_linux
    instalador_ml = instalador_assistente or _instalar_assistente_linux
    temporario.mkdir(parents=True, exist_ok=True)
    saida.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(
        prefix="empacotar-lambda-",
        dir=temporario,
    ) as staging_dir:
        staging = Path(staging_dir)
        pacotes_staging: list[tuple[Path, Path, ResultadoPacote]] = []
        for nome_pacote in ("ht-ingestao", "ht-processamento", "ht-assistente"):
            arquivos: dict[str, bytes] = {}
            _adicionar_codigo(arquivos, nome_pacote, raiz)
            dependencias: tuple[str, ...] = ()
            excluidos_wheel = 0
            if nome_pacote == "ht-processamento":
                diretorio_pyarrow = staging / "dependencias-pyarrow"
                instalador_arrow(arquitetura, diretorio_pyarrow, raiz)
                excluidos_wheel = _adicionar_pyarrow(arquivos, diretorio_pyarrow)
                dependencias = (_requisito_pyarrow(raiz),)
            elif nome_pacote == "ht-assistente":
                diretorio_dependencias = staging / "dependencias-assistente"
                instalador_ml(arquitetura, diretorio_dependencias, raiz)
                excluidos_wheel = _adicionar_assistente(
                    arquivos, diretorio_dependencias
                )
                dependencias = _requisitos_assistente(raiz)

            _validar_estrutura(arquivos, nome_pacote, arquitetura)
            caminho_staging = staging / f"{nome_pacote}.zip"
            caminho_saida = saida / f"{nome_pacote}-{arquitetura}.zip"
            _criar_zip(caminho_staging, arquivos)
            resultado = _validar_zip(
                caminho_staging,
                nome_pacote,
                arquitetura,
                caminho_saida,
                dependencias,
            )
            pacotes_staging.append((caminho_staging, caminho_saida, resultado))
            if excluidos_wheel:
                print(
                    f"{nome_pacote}: excluídos {excluidos_wheel} arquivos "
                    "de testes/documentação/cache das wheels."
                )

        resultados: list[ResultadoPacote] = []
        for caminho_staging, caminho_saida, resultado in pacotes_staging:
            os.replace(caminho_staging, caminho_saida)
            resultados.append(resultado)
    return resultados


def _mib(tamanho: int) -> str:
    return f"{tamanho / (1024 * 1024):.2f} MiB"


def _imprimir_resultado(resultado: ResultadoPacote) -> None:
    dependencias = ", ".join(resultado.dependencias) or "nenhuma"
    print(f"\nPacote: {resultado.nome}")
    print(f"  Caminho: {resultado.caminho}")
    print(
        f"  Runtime/alvo: AWS Lambda Python {PYTHON_VERSION}, "
        f"Linux {resultado.arquitetura}"
    )
    print(f"  Handler: {resultado.handler}")
    print(f"  Arquivos: {resultado.quantidade_arquivos}")
    print(
        f"  Compactado: {resultado.bytes_compactados} bytes "
        f"({_mib(resultado.bytes_compactados)})"
    )
    print(
        f"  Descompactado: {resultado.bytes_descompactados} bytes "
        f"({_mib(resultado.bytes_descompactados)})"
    )
    print(f"  Dependências empacotadas: {dependencias}")
    print("  boto3/botocore: fornecidos pelo runtime; não empacotados.")
    print(f"  Checagens: aprovadas. {_classificar_tamanho_zip(resultado.bytes_compactados)}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Gera ZIPs para Python 3.13/Linux sem acessar a AWS."
    )
    parser.add_argument(
        "--architecture",
        choices=sorted(PLATAFORMAS_LINUX),
        default=ARQUITETURA_LAMBDA,
        help="Arquitetura Lambda alvo (padrão: x86_64).",
    )
    args = parser.parse_args(argv)
    for resultado in empacotar_lambdas(args.architecture):
        _imprimir_resultado(resultado)


if __name__ == "__main__":
    main()
