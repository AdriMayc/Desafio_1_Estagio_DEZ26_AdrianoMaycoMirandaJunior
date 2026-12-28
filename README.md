# Assistente de Políticas - Horizonte Tech

## Objetivo

Projeto individual do desafio de engenharia de dados para levar o corpus sintético
"Jornada do Colaborador" para uma arquitetura serverless na AWS. O assistente
deve recuperar informações apenas de documentos vigentes e citar a fonte.

## Diretrizes

A implementação deve seguir, nesta ordem:

1. [Guias do projeto](docs/PROJECT_GUIDELINES.md)
2. [Arquitetura](docs/ARCHITECTURE.md)
3. [Governança AWS](docs/AWS_GOVERNANCE.md)
4. [Padrões de desenvolvimento](docs/DEVELOPMENT_STANDARDS.md)

## Estrutura

```text
.
├── corpus/                 Insumos locais fornecidos
├── docs/                   Diretrizes obrigatórias
├── infra/
│   ├── config.py           Configuração central
│   ├── implantar.py        Provisionamento dos recursos
│   ├── remover.py          Remoção segura dos recursos
│   └── politicas/          Políticas IAM em JSON
├── src/
│   ├── ingestao/handler.py
│   ├── assistente/
│   │   ├── handler.py
│   │   ├── buscar.py       Código original a integrar sem alteração
│   │   └── responder.py
│   ├── processamento/
│   │   ├── handler.py
│   │   └── extrair.py
│   └── verificacao/
│       ├── qualidade.py
│       └── reconciliar.py
├── sql/                    DDL e consultas Athena
├── tests/                  Testes pytest
├── metadados.csv           Catálogo dos insumos
└── perguntas_gabarito.csv  Casos de avaliação
```

## Insumos

- 12 documentos do corpus, incluindo 11 políticas e 1 FAQ.
- 46 seções identificadas por `##`.
- `POL-004` está revogada e não deve participar do ranqueamento.
- `P10` não possui resposta no corpus e deve retornar `nao_encontrado`.

## Pendente

- Integrar o código original de `buscar()` e confirmar seu threshold.
- Confirmar o modelo Bedrock liberado.
- Confirmar que a ferramenta de IA utilizada é liberada pela turma.
- Criar os recursos AWS e executar a carga.

