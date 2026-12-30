# Horizonte Tech | Assistente de políticas internas

Desafio 1 individual do Fellowship AWS AI FDE Foundations, Sprints 1 e 2. O projeto transforma o corpus sintético Jornada do Colaborador em tabelas consultáveis e responde perguntas com a política vigente, a seção de origem e o score de recuperação.

**Implantado em 29/12/2026 em us-east-1 e atualizado em 30/12/2026.** As três funções estavam ativas em Python 3.13 x86_64 na verificação final. A carga reconciliou 12 documentos e 46 seções. O Athena executou as consultas e o assistente respondeu ao gabarito nos dois modos com Amazon Nova Lite na geração. Consulte as [evidências por parte](saidas.md), a [avaliação das respostas](saidas.md#avaliação-final-na-lambda-em-30122026) e a [reflexão pessoal](reflexao.md).

### Usar a função implantada

No console AWS da turma, abra Lambda em us-east-1, selecione ht-assistente e execute um evento de teste privado com o JSON abaixo. Os dois modos usam o Bedrock Guardrails, com cobrança por entrada. No modo gerado, o Nova Lite só é chamado se o Guardrail liberar a pergunta, o score atingir 0,30 e o trecho passar pela validação de relevância.

```json
{"pergunta": "Quantos dias por semana posso trabalhar de forma remota?", "modo": "gerado"}
```

## Arquitetura e decisões

- S3 em `raw/` aciona `ht-ingestao`, que registra o recebimento e invoca `ht-processamento`. A separação mantém PyArrow e as permissões de escrita fora da ingestão. Acrescenta uma invocação assíncrona cujo término precisa ser conferido.
- O processamento grava Parquet em `trusted/`. Chaves determinísticas, ETags de origem e destino, status e versão evitam duplicatas e permitem recuperar arquivos ausentes. Não há transação entre objetos. A reconciliação após a carga detecta divergências.
- Athena registra as tabelas por DDL no Glue e grava resultados em `refined/`. O schema pequeno e estável dispensa crawler. A partição por status permite restringir leituras aos vigentes, com benefício financeiro potencialmente pequeno neste volume.
- `ht-assistente` lê o corpus em S3 para preservar a preparação do [Bootcamp](https://github.com/AdriMayc/Desafio_Bootcamp_SEP26_AdrianoMaycoMirandaJunior). Reutiliza o índice TF-IDF em memória, ao custo de consultar os ETags. O Guardrail avalia a entrada nos dois modos. Quando intervém, oculta a pergunta e impede a entrega de conteúdo. Os dois modos usam a mesma busca e o mesmo filtro de relevância. Abaixo de 0,30 ou sem cobertura do trecho, a geração é dispensada.
- Cada Lambda tem papel próprio. O assistente pode ler o corpus e o CSV, gravar logs, aplicar a proteção do projeto e invocar o Nova Lite regional. O ZIP maior usa S3 fora do gatilho. Consulte [arquitetura](docs/ARCHITECTURE.md) e [permissões e limpeza](docs/AWS_GOVERNANCE.md).

### Perguntas sem resposta

Depois da busca, o assistente verifica se o trecho cobre os termos relevantes da pergunta. Por exemplo, a política explica o uso do vale-transporte, mas não informa seu valor. Ao perguntar pelo valor, os dois modos preservam o score e retornam a mensagem padrão, fonte `nenhuma` e status `nao_encontrado`. O filtro local evita uma chamada adicional ao modelo. Como compara palavras e algumas variações, pode rejeitar uma paráfrase válida ou deixar passar uma pergunta com termos em comum. Consulte os [testes de cobertura na Lambda](saidas.md#regra-8--validação-após-a-busca).

## Estrutura e execução local

| Caminho | Finalidade |
|---|---|
| corpus/, metadados.csv, perguntas_gabarito.csv | Insumos originais e avaliação separada |
| src/ | Ingestão, processamento, assistente e verificações |
| infra/ | Configuração, políticas IAM, pacotes e provisionamento Boto3 |
| sql/ | DDL, partições, consultas e comparação |
| tests/, docs/ | Testes pytest e [rastreabilidade](docs/PROJECT_GUIDELINES.md) |

Use Python 3.13 de 64 bits como referência do runtime, pip e ambiente virtual. Em PowerShell, na raiz do repositório, execute os comandos abaixo. O empacotamento pode baixar wheels Linux do índice Python. Nenhum destes comandos exige credenciais AWS.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pip check
python -m pytest -q
python -m infra.empacotar_lambdas --architecture x86_64
python -m infra.implantar_lambdas
python -m src.verificacao.avaliar --destino dados/simulacao.csv
python -m infra.remover
```

Os ZIPs são gerados em `dist/lambda/`. Use um nome novo para cada CSV, pois o avaliador preserva execuções anteriores. A simulação usa modelo fictício e tempos locais. As tarifas nela são apenas hipóteses.

## Reprodução da implantação AWS

Os passos abaixo descrevem a ordem recomendada para uma nova implantação. Na [execução de 29/12](saidas.md#parte-2--catálogo-e-consultas), o catálogo e as partições foram registrados antes da carga bem-sucedida. As consultas de leitura ocorreram depois da carga.

O ambiente já está ativo. Para uma nova implantação, prossiga **somente após autorização da turma**, com perfil temporário `ht-desafio`, conta individual conferida, região `us-east-1`, custo revisto e modelo liberado. Os scripts de bucket e IAM consultam STS mesmo sem flags de criação. Os comandos desta seção acessam a AWS.

1. Confira a identidade e o bucket previamente mencionado no projeto. Execute `python -m infra.implantar --criar-bucket` apenas se o inventário estiver correto. O script valida um bucket existente sem reconfigurá-lo.
2. Em uma conta nova, execute `python -m infra.guardrail --criar`. Se já existir, confira a versão publicada de `ht-assistente-guardrail` no Bedrock. Substitua `<ID:VERSAO>` pela referência numerada em ambos os comandos. Execute `python -m infra.implantar_iam --criar-papeis --modelo-autorizado amazon.nova-lite-v1:0 --guardrail <ID:VERSAO>`. Omitir a opção de proteção ao reaplicar o IAM retira a permissão da Lambda.
3. Ajuste memória e timeout em [config.py](infra/config.py), reempacote e valide localmente. Execute `python -m infra.implantar_lambdas --aplicar --retencao-logs-dias 14 --modelo amazon.nova-lite-v1:0 --guardrail <ID:VERSAO>`. Confira as três funções e faça o [teste isolado de negativa](docs/AWS_GOVERNANCE.md#teste-de-acesso-negado-da-parte-0).
4. Envie somente os 12 Markdown para `raw/corpus/` e o CSV para `raw/metadados.csv`. Confira os 13 recebimentos e aguarde o fim do processamento. Execute `python -m src.verificacao.executar --s3 --corpus-original`. Reenvie um arquivo sem alterações, aguarde o processamento e repita a verificação para comparar os resultados.
5. Configure o workgroup `ht-wg` do Athena com saída em `refined/athena-results/` e limite de 10 MiB por consulta. Substitua `{{BUCKET_NAME}}` nos arquivos SQL. Execute os arquivos de 01 a 04, uma instrução por vez, com a reutilização de resultados desativada. Registre resultados e bytes varridos.
6. Use `python -m src.verificacao.avaliar --aws --destino dados/avaliacao.csv --entrada <USD_por_milhao> --saida <USD_por_milhao>` com as tarifas vigentes. São 20 invocações do gabarito. O CSV calcula o custo de inferência do Nova. Para reproduzir a [comparação de custo por modo](saidas.md#avaliação-final-na-lambda-em-30122026), some o custo do Guardrail em ambos os modos conforme as unidades registradas nos logs. Confira a fidelidade de cada resposta com o trecho, incluindo exceções e condições.
7. Registre o cálculo mensal, os logs e a limpeza confirmada. Complete a reflexão pessoal e revise o PR individual.

## Bônus — expansão da base de políticas

Para incluir uma política, envie primeiro o Markdown com seções `## ` para `raw/corpus/`. Depois, acrescente a linha correspondente ao CSV de sete colunas, preservando os registros anteriores, e envie a versão completa para `raw/metadados.csv`. Use um ID e um nome de arquivo únicos. Essa ordem evita que o assistente tente carregar um arquivo ainda ausente.

Após a carga estabilizar, execute `python -m src.verificacao.executar --s3`. O verificador usa a origem como referência para comparar documentos, seções e totais por status com os Parquets. Confira a [simulação com uma política adicional](saidas.md#bônus--reconciliação-dinâmica).

Para a entrega, acrescente `--corpus-original` ao comando. Essa opção exige também os IDs e totais por status do desafio. Se um documento desaparecer do CSV, do corpus e do destino ao mesmo tempo, a comparação dinâmica sozinha pode aprovar a base reduzida.

## Stretch — Bedrock Guardrails

A versão 1 protege a entrada dos modos extrativo e gerado. Para testar, envie `{"pergunta":"Qual é a capital da França?","modo":"gerado"}`. O resultado deve trazer `[entrada bloqueada]`, fonte nenhuma e status `nao_encontrado`. Os [testes na Lambda](saidas.md#stretch--bedrock-guardrails) registram os limites da cobertura em português. A simulação local sem a variável `GUARDRAIL` não acessa esse serviço.

## Custo mensal

**US$ 0,054070 por mês** segundo a AWS Pricing Calculator em 29/12/2026, antes de descontos e impostos. A projeção considera 100 perguntas mensais, metade em cada modo, mais 10% de novas tentativas, duas cargas completas e dez consultas Athena. O consumo anterior da conta fica fora do cenário. O valor corresponde a cerca de 1,08% do teto de US$ 5.

| Serviço | US$/mês |
|---|---:|
| S3 | 0,016200 |
| CloudWatch Logs | 0,005300 |
| Lambda | 0,002164 |
| Glue Data Catalog | 0,001050 |
| Bedrock Nova Lite | 0,001356 |
| Bedrock Guardrails | 0,027500 |
| Athena | 0,000500 |
| **Total arredondado** | **0,054070** |

A projeção considera 110 verificações de entrada. Perguntas longas podem consumir mais unidades. A retenção dos logs e a expiração dos resultados do Athena são de 14 dias. A estimativa mantém a reserva de 0,4 GB-mês adotada em 29/12. Após a [limpeza de 30/12](saidas.md#logs-e-limpeza), o bucket ocupava 124.755.530 bytes, incluindo dois ZIPs. Confira o consumo da conta durante o uso, pois a estimativa não limita a cobrança.

## Como usei IA

Em 30/12/2026, pedi ao Codex uma revisão do projeto com base no PDF que detalha a base da montagem do projeto e nas boas práticas de desenvolvimento. A revisão comparou os insumos com o ZIP original, conferiu `buscar()` com o notebook do Bootcamp e cruzou as 20 saídas do gabarito com os registros salvos. Os 180 testes locais passaram, mas a simulação também reproduziu os falsos positivos sobre auxílio-creche e animais no escritório descritos na [Parte 4](saidas.md#parte-4--assistente). A revisão inicial foi local.

Na etapa seguinte, pedi ao Codex que implementasse a validação de relevância nos dois modos, repetisse os testes e a avaliação na AWS, atualizasse as evidências e consolidasse as mudanças no Git. Autorizei a remoção dos ZIPs antigos com preservação do pacote em uso e do anterior. A validação incluiu 202 testes locais, nova reconciliação no S3 e 66 invocações reais da Lambda. As 20 saídas do gabarito foram preservadas e as dez perguntas adicionais sem cobertura receberam `nao_encontrado` nos dois modos. A listagem após a limpeza confirmou os dois pacotes previstos.

Na etapa de reflexão, usei o Codex para comparar as respostas finais, conferir a alteração de permissões no Git e organizar em texto corrido minhas observações e a explicação técnica que aprovei.

Usei o **Claude** para gerar a primeira versão dos arquivos de `docs/`. Eles serviram de base para organizar o projeto, definir a arquitetura e registrar requisitos, padrões de desenvolvimento e cuidados com a conta AWS. Esses documentos passaram por revisões durante a implementação.

O **GitHub Copilot** apoiou a preparação até o commit `99cf818`. Pedi ajuda para interpretar o enunciado, organizar o repositório, planejar o acesso por SSO e desenvolver o pipeline, os scripts de infraestrutura, os testes e o assistente local. Nessa etapa já havia um bucket e papéis de ingestão e processamento. Os três pacotes Linux foram validados e 128 testes passaram. Os testes do assistente usavam serviços simulados.

Com o **Codex**, revisei a implementação, investiguei falhas e autorizei a implantação e os testes na conta da turma. O **Amazon Nova Lite** gera respostas em execução. O **Amazon Nova Pro** foi usado em uma comparação controlada com as mesmas nove perguntas com fonte. As [evidências](saidas.md) separam os ensaios locais dos resultados na AWS.

| Parte | Apoio solicitado | Como o resultado foi conferido |
|---|---|---|
| 0. Ambiente | Planejar papéis com o Copilot e restringir os recursos com o Codex | Conferência das políticas implantadas e negativa HTTP 403 ao listar o bucket com o papel de ingestão |
| 1. Ingestão | Implementar processamento incremental com o Copilot e investigar reenvios com o Codex | Eventos no CloudWatch, 12 documentos ignorados após o reenvio e ETags estáveis nos 25 objetos de destino |
| 2. Catálogo | Preparar o SQL com o Copilot e revisar a ordem de criação e particionamento com o Codex | Três consultas no Athena, incluindo junção, e comparação de leituras com e sem filtro |
| 3. Qualidade | Criar verificações com o Copilot e aplicar a checklist do workshop com o Codex | Quatro verificações, reconciliação no S3, recuperação de um Parquet removido em memória e simulação de crescimento para 13 documentos |
| 4. Assistente | Recuperar a busca do Bootcamp com o Copilot e usar o Codex para testar modelos, configurar o Guardrail e verificar a relevância do trecho nos dois modos | 66 invocações na Lambda. As 20 saídas do gabarito foram preservadas. As 46 chamadas adicionais cobriram bloqueios, perguntas sem resposta e perguntas com fonte válida. |
| 5. Operação | Preparar pacotes e estimativas com o Copilot e usar o Codex para conferir a implantação, os custos e a limpeza | Conferência dos 14 itens da calculadora, remoção da função temporária e de quatro ZIPs obsoletos. A listagem do S3 confirmou os pacotes ativo e anterior. |

Na revisão final, pedi ao Codex que comparasse os relatórios com o código, os registros de execução e a configuração da AWS. A conferência distinguiu o histórico das versões anteriores dos resultados de 30/12 e identificou uma [limitação da busca em perguntas curtas](saidas.md#limite-da-busca-em-perguntas-curtas). Também pedi que atualizasse a documentação e a mensagem da validação local dos pacotes.

**Sugestão aceita.** Adotei a reconciliação dinâmica proposta pelo Codex. A simulação com uma política adicional mostrou que os valores fixos reprovavam uma carga correta. Mantive a opção `--corpus-original` para detectar a perda de um documento nas duas zonas durante a avaliação do desafio.

**Sugestão rejeitada.** O Codex sugeriu começar com uma proteção própria em Python. Escolhi o Bedrock Guardrails para atender ao Stretch, que pede a configuração do serviço no Bedrock. A solução tem custo por entrada e a restrição regional limita a cobertura semântica em português. Também mantive o Nova Lite após comparar a qualidade com o Pro. Na amostra, o Lite preservou mais detalhes em seis das nove perguntas.

**Implantação pelo S3.** O Copilot ajudou a identificar o limite do envio direto durante o empacotamento. O Codex ajudou a implementar o envio pelo bucket. O ZIP final de `ht-assistente` tem 59,47 MiB, acima do [limite de 50 MiB para envio direto](https://docs.aws.amazon.com/lambda/latest/dg/gettingstarted-limits.html). O provisionador usa uma chave baseada no SHA-256 do ZIP em `artefatos/ht-assistente/`, no mesmo bucket e fora do gatilho de `raw/`. A execução na Lambda confirmou que o pacote funciona. Os ZIPs ficam disponíveis para recuperação durante a demonstração e entram no inventário de limpeza.
