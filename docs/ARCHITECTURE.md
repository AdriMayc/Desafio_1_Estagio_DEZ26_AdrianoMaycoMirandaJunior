# ARCHITECTURE

Região: `us-east-1`. Marcadores de origem em `PROJECT_GUIDELINES.md`.

## 1. Visão

```
upload -> S3 raw/ --evento--> Lambda ingestão --invocação assíncrona--> Lambda processamento
                                   |                                          |
                              CloudWatch Logs                    S3 trusted/ (Parquet)
                                                                              |
                                     Glue Catalog --> Athena --> refined/athena-results/

S3 raw/ --> Lambda assistente --> buscar() --> Bedrock --> saída de 5 campos
```

## 2. Componentes

| Componente | Responsabilidade | Origem |
|---|---|---|
| Lambda `ht-ingestao` | Registrar metadados e acionar o processamento | [PDF] e [APROVADO] |
| Lambda `ht-processamento` | Gerar `documentos` e `chunks` de forma incremental | [APROVADO] |
| Lambda `ht-assistente` | Receber pergunta e devolver os 5 campos | [APROVADO] |
| Scripts `src/verificacao` | 4 verificações e reconciliação, sob demanda | [PROPOSTO] |
| Glue Data Catalog + Athena | Catálogo por DDL, sem crawler, e consultas | [APROVADO] |
| Scripts `infra/` em Python (boto3) | Criar e remover recursos | [APROVADO] |

**Fora do escopo:** PySpark, Glue ETL, EMR (bloqueado), Bedrock Knowledge Bases, banco vetorial, DynamoDB, Step Functions, SNS, SQS, EventBridge, API Gateway, EC2, NAT Gateway. [PROPOSTO] O volume (13 arquivos) não os justifica.

## 3. Dados no S3 [PROPOSTO, exceto as zonas]

```
raw/metadados.csv
raw/corpus/<arquivo>.md
trusted/documentos/documentos.parquet
trusted/chunks/status=<valor>/<doc_id>.parquet
trusted/_controle/<doc_id>.json
refined/athena-results/
```

- `raw` nunca é alterado por código do projeto.
- `perguntas_gabarito.csv` não vai para `raw`, pois não é corpus.
- `refined/athena-results/` guarda os resultados do Athena [APROVADO]. É uma decisão do projeto, não uma definição do PDF.
- Tipos: `vigencia_inicio` como `date`; demais colunas como `string`.
- Chave única de `chunks`: (`doc_id`, `secao`).

## 4. Fluxos

### 4.1 Ingestão
- Evento `s3:ObjectCreated:*` filtrado pelo prefixo `raw/`, com destino único `ht-ingestao`.
- Ela registra em JSON: nome, tamanho, data e hora, ETag, lidos do evento.
- Depois invoca `ht-processamento` de forma assíncrona, repassando bucket e chave.
- Não grava no S3.

### 4.2 Processamento incremental e idempotente
1. Documento recebido: se o `metadados.csv` ainda não existe ou não o lista, registrar "aguardando metadados" e encerrar.
2. `metadados.csv` recebido: regravar `documentos` e avaliar todos os documentos já presentes em `raw/corpus/`.
3. Assinatura de cada documento: ETag + `status` + `PIPELINE_VERSION` de `infra/config.py`; incrementar a versão quando mudar a transformação. Igual à gravada em `_controle`: registrar "ignorado", sem ler o documento.
4. Novo ou alterado: gravar em chave determinística (sobrescreve) e apagar arquivos do mesmo `doc_id` em outras partições.
5. Gravar o controle por último, após sucesso. Há um arquivo de controle por documento, para evitar disputa entre execuções simultâneas; não há controle global do CSV, pois a ingestão precisa avaliar os documentos presentes no bucket.
6. Não gravar em `raw/`. Falhas são registradas e propagadas para as novas tentativas da invocação assíncrona.

Depois da carga, as tabelas e partições são registradas por DDL (`CREATE EXTERNAL TABLE IF NOT EXISTS`, `ALTER TABLE ... ADD IF NOT EXISTS PARTITION`), executado a partir de `sql/`.

Prova de R05: reenviar um arquivo e mostrar o log "ignorado" e as contagens inalteradas.

### 4.3 Consultas
- Três consultas em `sql/`, ao menos uma com junção por `doc_id`.
- Mesma consulta com e sem `WHERE status = ...`; registrar bytes varridos.
- Justificativa da partição: o uso principal filtra documentos vigentes.
- Declarar que, neste volume, a cobrança mínima por consulta torna a economia apenas demonstrativa.

### 4.4 Qualidade e reconciliação
- Verificações: contagem, nulos, duplicidade e schema.
- A contagem de origem é calculada a partir de `raw`, de forma independente do parser do pipeline quando possível.
- Esperado [PDF]: 12 documentos e 46 seções. Cada diferença recebe explicação escrita.
- Falha: registrar, tratar no pipeline (nunca editando `raw`) e executar de novo.
- Não inserir dados além dos insumos [APROVADO].

### 4.5 Assistente
- Entrada: `{"pergunta": "...", "modo": "extrativo" | "gerado"}`.
- Invocação pelo AWS CLI (`aws lambda invoke`); a resposta é texto copiado para `saidas.md` [PROPOSTO]. Não é necessária captura de tela.
- Lê `raw/corpus/` e `raw/metadados.csv` para `/tmp`; reutiliza o índice TF-IDF e o recarrega se os ETags mudarem.
- `buscar()` é copiada sem alteração. Somente `responder()` muda.
- Abaixo do threshold: mensagem padrão, sem chamar o modelo.
- Modelo inicial escolhido: Nova Lite (`amazon.nova-lite-v1:0`), API Converse, temperatura 0. A janela de 300 mil tokens é capacidade máxima; o prompt contém somente a pergunta e um chunk recuperado, tratado como dado e não como instrução.
- Limites locais propostos: pergunta de até 1.000 caracteres e saída de até 256 tokens. Validar o custo e a autorização da turma antes de habilitar a política IAM do Bedrock.
- Registrar no log tokens de entrada e saída e latência.
- Se o modelo declarar contexto insuficiente acima do threshold: não criar regra nova sem aprovação.
- Guardrail (R19): só depois de R01 a R18 e com orçamento disponível.

## 5. Empacotamento local das Lambdas

Gerar os pacotes sem acessar a AWS:

```powershell
python -m infra.empacotar_lambdas --architecture x86_64
```

O empacotador usa `x86_64` por padrão; `arm64` também pode ser informado. Ele seleciona wheels Linux para CPython 3.13 e a arquitetura escolhida. O ZIP de `ht-processamento` inclui PyArrow; o de `ht-assistente` inclui NumPy, pandas, SciPy e scikit-learn; o de `ht-ingestao` não inclui essas dependências. `boto3` e `botocore` são fornecidos pelo runtime Lambda.

Os artefatos são gravados em `dist/lambda/`. O corpus (`.md` e `metadados.csv`) continua no S3 sob `raw/` e não é incluído nos ZIPs. O empacotador valida conteúdo, handler, imports locais, corrupção e tamanho; acima de 50 MiB compactados, indica implantação via S3, e acima de 250 MiB descompactados falha. Essa validação local não substitui execução no runtime real do Lambda.

Na validação local de 28/12/2026, o ZIP de `ht-assistente` ficou com 59,48 MiB compactados e 195,78 MiB descompactados. O provisionador atual não faz upload de código para S3; essa integração permanece pendente e não foi executada.

## 6. Preparação do provisionamento das Lambdas

Validar localmente os ZIPs e a configuração proposta sem consultar a AWS:

```powershell
python -m infra.implantar_lambdas
```

O comando acima não faz chamadas AWS. A aplicação futura exige `--aplicar` e `--retencao-logs-dias <valor-aprovado>`; o segundo parâmetro não tem padrão enquanto a retenção proposta não for aprovada. O provisionador reutiliza os papéis IAM existentes, cria os grupos de logs antes das funções e configura o gatilho S3 `ObjectCreated:*` somente para `raw/`, preservando notificações não conflitantes já existentes.

Não executar a aplicação AWS sem revisão prévia de custo e autorização explícita. Os testes usam mocks/stubs e não comprovam IAM efetivo, notificação S3 ou execução do runtime Lambda.

## 7. Validação local de qualidade

`src/verificacao/qualidade.py` valida contagem, nulos, duplicidade e schema a
partir dos Parquets, sem cliente AWS. `src/verificacao/reconciliar.py` compara
metadados e arquivos Markdown de origem com os Parquets; a contagem de seções
usa apenas os cabeçalhos `##` e não chama o parser de produção. Ambos emitem
resultados JSON para copiar como evidência após a execução real.

Os testes locais exercitam esses módulos com os 12 documentos e 46 seções do
corpus. Eles não substituem a execução de Athena, a medição de bytes varridos
nem a reconciliação dos objetos efetivamente gravados no S3.
