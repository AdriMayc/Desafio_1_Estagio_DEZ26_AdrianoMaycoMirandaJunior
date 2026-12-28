# DEVELOPMENT_STANDARDS

## 1. Estrutura

```
.
├── README.md
├── saidas.md
├── reflexao.md
├── .gitignore
├── requirements.txt
├── docs/                 # estas quatro diretrizes
├── infra/
│   ├── config.py         # nomes e parâmetros (única fonte)
│   ├── implantar.py
│   ├── implantar_iam.py  # papéis IAM das Lambdas
│   ├── remover.py
│   └── politicas/        # JSON das políticas IAM
├── src/
│   ├── observabilidade.py  # formato único de logs JSON
│   ├── ingestao/handler.py
│   ├── assistente/handler.py
│   ├── assistente/buscar.py     # código original, sem alteração
│   ├── assistente/indexar.py    # preparação de chunks do notebook
│   ├── assistente/responder.py
│   ├── processamento/
│   │   ├── handler.py
│   │   ├── extrair.py
│   │   └── metadados.py         # parser CSV compartilhado
│   └── verificacao/
│       ├── qualidade.py
│       └── reconciliar.py
├── sql/                  # 01_ddl.sql, 02_..., 03_..., 04_...
└── tests/
```

`buscar()` mantém a lógica original do notebook; `indexar.py` preserva o chunking
por seção usado por essa busca. O corpus e os CSVs fornecidos ficam na raiz do
repositório.

## 2. Nomes

| Item | Padrão | Exemplo |
|---|---|---|
| Recursos AWS | `ht-<função>` | `ht-ingestao`, `ht-wg` |
| Bucket | `ht-datalake-<id-da-conta>` | |
| Banco Glue | snake_case | `ht_datalake` |
| Tags | `Name`, `Project=horizontetech` | |
| Python | `snake_case`; classes em `PascalCase`; constantes em `MAIUSCULAS` | `gerar_chunks` |
| Idioma | Nomes de domínio em português, sem acentos | |

## 3. Código

- Python 3.13 nas Lambdas.
- Funções pequenas, com uma responsabilidade; regras de negócio separadas das chamadas AWS.
- Configuração em `infra/config.py` e variáveis de ambiente (`BUCKET`, `MODEL_ID`, `THRESHOLD`, `LOG_LEVEL`). O valor do threshold é o do código original. Modelo inicial escolhido: `amazon.nova-lite-v1:0`; autorização pela turma ainda pendente.
- Validar entradas: pergunta vazia ou longa demais, colunas do CSV, documento sem metadados (erro explícito).
- Erros: capturar exceções específicas, registrar com contexto e propagar. Nunca ignorar em silêncio.
- Logs em JSON: `evento`, `componente`, `resultado`, detalhes.
- `boto3` com novas tentativas no modo padrão.
- Dependências com versão fixada; incluir só o necessário (`boto3`, `pyarrow`, `pandas`, `scikit-learn`, `pytest` e dependências transitivas necessárias ao TF-IDF).
- Scripts de `infra/` podem ser executados mais de uma vez sem duplicar recursos.

## 4. Testes

`pytest`, sem chamadas reais à AWS, para: extração de seções, assinatura incremental e mudança de status, 4 verificações, reconciliação independente de `raw`, dez perguntas do gabarito, formato dos 5 campos, threshold sem chamada ao modelo, exclusão do `POL-004` e chamada mockada ao Bedrock.

## 5. Git e documentação

- Branch `desafio-1`; commits pequenos com mensagem no imperativo; um Pull Request.
- `README.md`: decisões, trade-offs, custo estimado, como executar, "Como usei IA".
- `saidas.md`: evidências na ordem das Partes, somente texto.
- `reflexao.md`: 3 respostas em texto corrido, escritas pelo aluno.
- Antes do PR: conferir segredos, evidências completas e a matriz de rastreabilidade.

## 6. Registro de uso de IA (levar ao README)

| Parte | Pedido à IA | Sugestão | Decisão | Motivo | Como validei |
|---|---|---|---|---|---|
| Planejamento | Analisar o PDF | DDL no Athena em vez de crawler | Aceita | Preservar custo | Conferido no PDF: crawler é opcional |
| Planejamento | Desenhar a geração de `trusted` | Uma Lambda registra e processa | Rejeitada | Evitar uma Lambda com muitas responsabilidades | A validar na implementação |
| Planejamento | Provisionamento | Template CloudFormation | Rejeitada | Preferência por Python, que domino melhor | A validar na implementação |
| Planejamento | Reduzir o risco na "carga por evento" | Segunda Lambda só para processamento | Aceita | Carga automática sem sobrecarregar uma função | A validar na implementação |
