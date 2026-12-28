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
│   ├── implantar_iam.py    Papéis IAM das Lambdas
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

## Estimativa preliminar do bucket S3

O bucket vazio não tem cobrança fixa; o S3 cobra pelo uso e não exige cobrança
mínima. Os 12 documentos e `metadados.csv` que serão enviados para `raw/` somam
10.761 bytes em 13 objetos. Como referência para S3 Standard em `us-east-1`,
usando US$ 0,023 por GiB-mês e US$ 0,005 por 1.000 gravações:

- Armazenamento desses insumos: aproximadamente US$ 0,00000023 por mês.
- Uma carga inicial de 13 objetos: aproximadamente US$ 0,000065 em gravações.

O bucket único foi criado e verificado em `us-east-1`. Está vazio; os prefixos
S3 são lógicos e aparecerão conforme os objetos forem enviados. Nenhum arquivo
do corpus foi enviado nesta etapa.

Esta conta não inclui os Parquets em `trusted/`, leituras/listagens, resultados
Athena, transferência de dados ou outros serviços; será recalculada antes da
implantação usando a [página de preços do S3](https://aws.amazon.com/s3/pricing/)
e a [AWS Pricing Calculator](https://calculator.aws/). Os resultados Athena serão
elegíveis para expiração a partir de 14 dias; os insumos e Parquets não recebem
essa regra.

## Pendente

- Integrar o código original de `buscar()` e confirmar seu threshold.
- Confirmar o modelo Bedrock liberado.
- Confirmar que a ferramenta de IA utilizada é liberada pela turma.
- Criar os recursos AWS e executar a carga.

