"""Registro de eventos JSON padronizados das Lambdas."""

import json
from collections.abc import Mapping
from typing import Any


def registrar_evento(
    componente: str,
    resultado: str,
    evento: str,
    detalhes: Mapping[str, Any],
) -> None:
    print(
        json.dumps(
            {
                "evento": evento,
                "componente": componente,
                "resultado": resultado,
                "detalhes": dict(detalhes),
            },
            ensure_ascii=False,
        )
    )
