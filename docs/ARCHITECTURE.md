# Arquitetura e contratos

A divisão em três funções, os nomes físicos e o uso de `refined/` para resultados são decisões deste projeto. As exigências do enunciado estão mapeadas nas [diretrizes](PROJECT_GUIDELINES.md).

## 1. Fluxo

```text
S3 raw/ -> ht-ingestao -> ht-processamento -> trusted/ (Parquet)
                |               |                |
                +-- CloudWatch -+         Glue Catalog -> Athena -> refined/
S3 raw/ -> ht-assistente -> buscar() -> ApplyGuardrail
                                        | intervenção -> entrada ocultada
                                        | liberada, score < 0,30 -> mensagem padrão
                                        | liberada, score >= 0,30 -> verificar cobertura
                                             | insuficiente -> mensagem padrão
                                             | suficiente -> trecho ou Converse
```

## 2. Implantação

O empacotador seleciona wheels CPython 3.13 Linux para a arquitetura solicitada e inclui apenas o código de cada função. O runtime fornece Boto3, Botocore e suas dependências. Os ZIPs excluem o corpus e o gabarito. Os mesmos validadores conferem estrutura, CRC, imports locais, dependências nativas e limite extraído de 250 MiB na geração e antes de implantar.

O provisionador confere bucket e papéis, prepara grupos de logs e implanta o processamento antes da ingestão. Compara `CodeSha256` e arquitetura para decidir se deve atualizar o código. A configuração é comparada à parte. Aguarda a conclusão de cada operação. Acima de 50 MiB, confere o checksum do objeto ou grava com condição de ausência, usando a versão retornada quando disponível. A chave fica em `artefatos/<função>/<sha256>.zip`. O gatilho de ingestão cobre apenas `raw/`.

Alterações de código e configuração são operações distintas. Execute uma implantação por vez, fora da carga. Em falha parcial, confira tags, configuração e estado de cada recurso antes de repetir. Não há rollback automático. Um bucket incompleto exige revisão manual. As funções usam $LATEST, sem aliases.

## 3. Dados

| Chave S3 | Conteúdo |
|---|---|
| `raw/metadados.csv` | Catálogo UTF-8 com as sete colunas fornecidas |
| `raw/corpus/<arquivo>.md` | Markdown original |
| `trusted/documentos/documentos.parquet` | Colunas do CSV na ordem original, vigência como date32 e demais como string |
| `trusted/chunks/status=<valor>/<doc_id>.parquet` | doc_id, secao, texto como string. O catálogo acrescenta status da partição |
| `trusted/_controle/<doc_id>.json` | Assinatura da origem e ETag do resultado |
| `refined/athena-results/` | Resultados de consulta, elegíveis para expiração após 14 dias |

## 4. Operação

### 4.1 Ingestão

O evento `s3:ObjectCreated:*` contém nome, tamanho, data/hora e ETag. A ingestão valida o lote inteiro, registra esses dados e repassa bucket e chave. HTTP 202 confirma aceitação assíncrona. Confira também o término do processamento nos logs.

### 4.2 Processamento

Eventos atrasados leem a versão corrente. Um documento sem CSV ou sem linha correspondente fica aguardando. A chegada do CSV regrava a tabela de documentos e avalia todos os arquivos disponíveis. O reenvio de um Markdown verifica apenas o documento correspondente.

A assinatura combina ETag, status e `PIPELINE_VERSION`. Para ignorar o documento, a listagem de chunks também deve confirmar a chave exata, o ETag gravado e a ausência de outra partição para o mesmo ID. Os controles antigos sem ETag de destino são atualizados no reprocessamento. A listagem evita conceder leitura de chunks. Listar antes de ler CSV e controle permite separar ausência de erro de acesso mesmo com IAM restrito por prefixo.

O processamento confere os ETags da origem durante a transformação, grava o Parquet, remove apenas a chave antiga conhecida e confirma o controle por último. Erros são propagados. Eventos duplicados podem repetir trabalho. O S3 não fornece transação entre os objetos. Após alterações simultâneas, aguarde as tentativas, reenvie o CSV se necessário e reconcilie. Uma mudança na transformação exige incrementar a versão, reempacotar, implantar e reenviar o CSV. Remoções da origem ficam para revisão manual.

### 4.3 Catálogo

Execute cada instrução separadamente no Athena na ordem numérica de `sql/`, após substituir `{{BUCKET_NAME}}`. Confira as localizações existentes antes de usar `IF NOT EXISTS`. Registre ambas as partições antes dos SELECTs. A consulta mais frequente usa apenas vigentes.

Para medir a leitura da coluna texto, desative a reutilização de resultados e rode os dois últimos SELECTs no mesmo workgroup e conjunto de dados. Registre ID e `QueryExecution.Statistics.DataScannedInBytes` de cada execução. Calcule a diferença e explique o resultado inclusive se for zero. A soma dos caracteres é o resultado SQL. O volume varrido e a cobrança mínima são medidas distintas.

### 4.4 Qualidade

Após a carga, o verificador lista os objetos atuais, valida os inventários e emite JSON para contagem, nulos, duplicidade e schema. Compara as sete colunas, as chaves e partições e o conteúdo de cada seção com uma leitura independente dos intervalos entre títulos Markdown. A contagem usa os arquivos e seções de raw como referência e compara a distribuição por status das duas zonas. A opção `--corpus-original` exige também os IDs e as contagens por status do desafio. Código de saída diferente de zero sinaliza falha. Guarde o diagnóstico, corrija a transformação ou reprocesse a origem e execute novamente.

### 4.5 Assistente

Exemplo com a P01 do gabarito, verificada nos dois modos em 30/12/2026

```json
{"pergunta":"Com quantos dias de antecedência devo solicitar minhas férias?","modo":"extrativo"}
```

A busca selecionou a seção “Como solicitar” da POL-002, com score 0,41. A resposta informa a antecedência mínima de 30 dias e o prazo de até 5 dias úteis para a decisão do gestor. As [saídas completas](../saidas.md#saídas-completas-por-pergunta) permitem conferir os cinco campos.

Cada execução confere o CSV e lista ETags. O índice é reutilizado por bucket e assinatura. Ao reconstruir, o handler lê o CSV uma vez, confere ETags e mantém os dados em memória. O parser de metadados é compartilhado. A preparação de texto da busca preserva espaços, ordem e títulos do notebook. A transformação para Parquet preserva quebras de linha e trata blocos de código.

O índice inclui o histórico para preservar TF-IDF. Apenas vigentes participam do ranking. Após a busca local, antes de liberar o trecho ou chamar o Nova, a Lambda configurada com `GUARDRAIL=ID:VERSAO` chama ApplyGuardrail com INPUT. A entrada original e sua forma normalizada compartilham um bloco de texto. Uma intervenção oculta a entrada e preserva o score da busca. Se o serviço falhar, a execução termina em erro. Sem essa variável, a proteção fica desligada.

Para entradas liberadas, a decisão usa o score completo antes do arredondamento. Abaixo de 0,30 ambos os modos retornam a mensagem padrão. A partir de 0,30, [relevancia.py](../src/assistente/relevancia.py) compara os termos da pergunta com a seção, o corpo e o título do documento vencedor. Ao menos um termo relevante precisa aparecer na seção ou no corpo. A comparação normaliza acentos, algumas flexões e sinônimos. Perguntas sobre valores monetários e prazos também exigem indícios do tipo de informação solicitado no corpo. Por exemplo, o trecho sobre vale-transporte descreve quem recebe o benefício, mas não informa uma quantia.

O filtro roda na própria função nos dois modos. Ele pode recusar sinônimos desconhecidos ou aceitar palavras usadas em outro sentido. Por exemplo, na [simulação local da pergunta curta sobre férias](../saidas.md#limite-da-busca-em-perguntas-curtas), o trecho vencedor tratava de venda de dias. Quando o filtro rejeita o trecho, a função dispensa a inferência e preserva o score e o ranking de `buscar()`. O log `assistente:responder` identifica o motivo da decisão sem registrar a pergunta.

No modo gerado, o modelo recebe instruções de fundamentação, pergunta e trecho vencedor. Se a resposta começar com uma das recusas de informação insuficiente reconhecidas, a aplicação devolve a mensagem padrão e remove a fonte. Nessa situação já houve consumo de tokens. A avaliação do gabarito reprova divergências de status ou fonte entre os modos. Respostas sem texto, truncadas, bloqueadas pelo modelo ou com métricas inválidas geram erro.

O avaliador alterna a ordem dos modos por pergunta. Em AWS, mede a invocação síncrona inteira pelo cliente e lê os eventos JSON no final do log retornado por Invoke. Use o formato de logs padrão de texto. Se faltar telemetria, investigue os logs antes de repetir. Compare separadamente reconstruções do índice e inicializações a frio, conferindo Init Duration no REPORT. A simulação mede apenas o caminho local com índice pronto e modelo fictício.
