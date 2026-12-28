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
│   ├── observabilidade.py  Logs JSON compartilhados
│   ├── assistente/
│   │   ├── handler.py
│   │   ├── buscar.py       Busca TF-IDF original
│   │   ├── indexar.py      Preparação fiel dos chunks do notebook
│   │   └── responder.py    Modos extrativo e gerado
│   ├── processamento/
│   │   ├── handler.py
│   │   ├── extrair.py
│   │   └── metadados.py   Validação compartilhada do CSV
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

## Assistente local

O assistente recupera os chunks com a função `buscar()` do notebook original,
mantendo o TF-IDF, a ordenação e o filtro de vigência. O threshold permanece em
`0.30`; abaixo dele a resposta padrão é retornada sem invocar o Bedrock. Acima
dele, o modo `extrativo` devolve o trecho e o modo `gerado` envia somente esse
trecho e a pergunta ao Nova Lite, preservando fonte, score e status.
O handler baixa os objetos de `raw/` para `/tmp`, guarda o índice em memória e
recarrega quando os ETags dos metadados ou documentos mudam.

Os testes locais usam corpus e metadados do repositório, S3 simulado e Bedrock
mockado; não fazem chamadas à AWS:

```powershell
python -m pytest -q tests\test_assistente_responder.py
```

O teste verifica as dez perguntas do gabarito e os formatos extrativo/gerado.
Isso não substitui uma avaliação de qualidade com Nova Lite real, que depende da
autorização da turma e da implantação.

O empacotador local também gera os ZIPs para Python 3.13/Linux:

```powershell
python -m infra.empacotar_lambdas --architecture x86_64
```

O pacote local de `ht-assistente` foi validado com 59,48 MiB compactados e
195,78 MiB descompactados. Como excede 50 MiB, a implantação deverá obter o
código por S3; nenhum upload foi feito. Os ZIPs ficam em `dist/lambda/`.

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

## Estimativa preliminar local

Consulta de preços públicos em 28/12/2026 para `us-east-1`; cálculo de cenário,
não é exportação da AWS Pricing Calculator nem representa uso medido. Não
considera créditos, impostos, retries ou outros workloads da conta.

| Componente e premissa mensal | Custo aproximado |
|---|---:|
| S3 Standard: 10.761 bytes de origem e 13 gravações iniciais | US$ 0,000066 |
| Lambda x86_64: 13 eventos, ambas as funções usando o timeout máximo configurado; sem free tier | US$ 0,00732 |
| CloudWatch Logs: premissa de 10 MiB ingeridos | US$ 0,00489 |
| Athena: 4 execuções, cutoff proposto de 10 MB varridos por consulta | US$ 0,00020 |
| Glue Data Catalog: duas tabelas e partições, dentro da franquia publicada | US$ 0,00 |
| Bedrock Nova Lite: 10 respostas, cada uma com 300.000 tokens de entrada e saída limitada a 256 tokens | US$ 0,18062 |
| **Total do cenário** | **aprox. US$ 0,193/mês** |

O preço público do Nova Lite em `us-east-1` é US$ 0,06 por milhão de tokens de
entrada e US$ 0,24 por milhão de tokens de saída. Os 300.000 tokens são o limite
de contexto do modelo, não o tamanho que a aplicação enviará: a arquitetura
passa somente o trecho retornado pela busca. A saída de 256 tokens e a pergunta
de até 1.000 caracteres são limites locais propostos para custo e previsibilidade.
O modelo escolhido inicialmente é `amazon.nova-lite-v1:0`; a autorização da turma
e a disponibilidade de inferência na conta ainda precisam ser confirmadas.

O total é uma estimativa com premissas explícitas; tráfego repetido, retries e
requisições adicionais podem aumentar o gasto. O alerta de AWS Budgets não é um
limite rígido. A Pricing Calculator e os bytes realmente varridos ainda precisam
ser registrados antes da implantação. Logs do projeto ficam nos grupos
`/aws/lambda/ht-ingestao`, `/aws/lambda/ht-processamento` e
`/aws/lambda/ht-assistente`.

## Pendente para AWS

- Confirmar que Nova Lite está liberado pela turma e habilitado para inferência na conta.
- Confirmar que a ferramenta de IA utilizada é liberada pela turma.
- Incluir `ht-assistente` no provisionador, habilitar a permissão mínima do Bedrock e dar suporte à implantação do ZIP via S3.
- Implantar as funções, enviar os insumos e avaliar as dez respostas com o modelo real.
- Atualizar custo e latência com os parâmetros finais da terceira Lambda; concluir evidências AWS, reflexão e PR.

