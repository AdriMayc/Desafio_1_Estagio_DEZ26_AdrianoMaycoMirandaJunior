# AWS_GOVERNANCE

## 1. Custo (limite: US$ 5/mês [PDF])

- Somente serviços sob demanda listados em `ARCHITECTURE.md`.
- Sem crawler: tabelas por DDL [APROVADO].
- Processar apenas o que mudou (ARCH 4.2).
- Alerta no AWS Budgets em 50%, 80% e 100% de US$ 5, se permitido [APROVADO]. O alerta avisa com atraso e não bloqueia gastos.
- Workgroup Athena `ht-wg` com limite de 10 MB por consulta [PROPOSTO].
- Ciclo de vida: expirar `refined/athena-results/` em 14 dias [APROVADO].
- Retenção de logs: 14 dias [PROPOSTO]; a aplicação de `infra/implantar_lambdas.py` exige que o aluno informe explicitamente os dias e não assume 14 dias por padrão.
- Lambdas: ingestão 128 MB e 30 s; processamento 512 MB e 60 s; assistente 512 MB e 60 s [PROPOSTO, ajustar por medição].
- Bedrock: Nova Lite somente on-demand, sem Provisioned Throughput; custo por token varia conforme entrada e saída.
- Assistente: limites propostos de 1.000 caracteres por pergunta e 256 tokens de saída; usar somente um chunk recuperado.
- Conferir o gasto no console a cada sessão de trabalho [PDF].
- Riscos de custo: Bedrock em laço, recursão de Lambda, recursos esquecidos.
- Decisão que aumente muito o custo exige comparação de alternativas antes.

### 1.1 Estimativa local preliminar

Estimativa por unidades públicas consultadas em 28/12/2026, `us-east-1`; não é
exportação da AWS Pricing Calculator nem uma garantia de limite. Premissas e
contas reproduzíveis estão no `README.md`. O cenário considera 13 uploads, 13
invocações de cada Lambda até o timeout configurado, 10 MiB de logs e quatro
consultas Athena limitadas a 10 MB cada. Bedrock usa 10 chamadas, cada uma
hipoteticamente consumindo a janela inteira de 300 mil tokens de entrada e a
saída local proposta de 256 tokens; a arquitetura real envia só um chunk.

Estimativa combinada: aproximadamente US$ 0,193 para esse cenário, antes de
créditos, impostos, retries, workloads alheios ao projeto e tráfego adicional.
O alerta de AWS Budgets é atrasado e não interrompe consumo; sem limitar a
quantidade de invocações, não há teto rígido de US$ 5.

Referências oficiais: [S3](https://aws.amazon.com/s3/pricing/),
[Lambda](https://aws.amazon.com/lambda/pricing/),
[CloudWatch](https://aws.amazon.com/cloudwatch/pricing/),
[Athena](https://aws.amazon.com/athena/pricing/),
[Glue](https://aws.amazon.com/glue/pricing/),
[Bedrock](https://aws.amazon.com/bedrock/pricing/) e
[cartão do Nova Lite](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-lite.html).
Os valores devem ser atualizados na Pricing Calculator antes de qualquer aplicação AWS.

## 2. IAM

`AlunoAdmin` é usado apenas pela pessoa que implanta. **Nenhum componente recebe permissão administrativa.**

| Papel | Permissão | Recurso | Motivo |
|---|---|---|---|
| `ht-ingestao-role` | `logs:CreateLogStream`, `logs:PutLogEvents` | Log group da função | Registrar metadados |
| `ht-ingestao-role` | `lambda:InvokeFunction` | ARN de `ht-processamento` | Acionar o processamento |
| `ht-processamento-role` | As mesmas de log | Log group da função | Registrar execução |
| `ht-processamento-role` | `s3:GetObject` | `raw/*`, `trusted/_controle/*` | Ler origem e controle |
| `ht-processamento-role` | `s3:ListBucket` (prefixos `raw/`, `trusted/`) | Bucket | Listar arquivos e partições |
| `ht-processamento-role` | `s3:PutObject` | `trusted/*` | Gravar Parquet e controle |
| `ht-processamento-role` | `s3:DeleteObject` | `trusted/chunks/*` | Remover partição antiga |
| `ht-assistente-role` | As mesmas de log | Log group da função | Registrar execução |
| `ht-assistente-role` | `s3:GetObject` | `raw/corpus/*`, `raw/metadados.csv` | Ler o corpus |
| `ht-assistente-role` | `s3:ListBucket` (condição de prefixo `raw/`) | Bucket | Listar documentos e ETags |
| `ht-assistente-role` | `bedrock:InvokeModel` | ARN do modelo escolhido (e do perfil de inferência, se usado) | Gerar resposta |

- Trust policy: somente `lambda.amazonaws.com`.
- Permissão de invocação pelo S3 restrita ao ARN do bucket e à conta.
- Log groups são criados por `infra/`, por isso os papéis não têm `logs:CreateLogGroup`.
- Sem `Action: "*"`, sem `Resource: "*"`, sem políticas gerenciadas amplas. Exceção inevitável exige motivo, risco e alternativas.
- Revisar esta tabela a cada novo componente.

## 3. Segurança

- Teste negado: invocar `ht-ingestao` com `{"teste_acesso_negado": true}`; ela tenta listar o bucket e registra o `AccessDenied` [PROPOSTO].
- Bucket com bloqueio de acesso público, SSE-S3 e política que nega acesso sem TLS.
- Somente credenciais temporárias (portal ou CloudShell). Não criar usuários IAM nem chaves permanentes.
- Sem segredos no projeto; não há necessidade de Secrets Manager.
- Não registrar credenciais nos logs.
- Nunca enviar o corpus completo por causa da janela máxima do modelo; usar apenas o chunk selecionado e limitar a saída.
- Auditoria: CloudTrail da organização, sem alterá-lo.

## 4. Logs e limpeza

- Logs: `/aws/lambda/ht-ingestao`, `/aws/lambda/ht-processamento` e `/aws/lambda/ht-assistente`. As verificações registram no terminal; copiar para `saidas.md`.
- Antes de limpar, salvar todas as evidências em texto.
- `infra/remover.py` lista o que vai apagar e exige confirmação: evento, Lambdas, papéis, log groups, workgroup, tabelas e banco do Glue, objetos, bucket e budget.

## 5. Regras da conta

- Bloqueados, entre outros: Redshift, EMR, EKS, ELB, CloudFront, Route 53, Amazon Q.
- Não contratar Savings Plans, reservas, produtos do Marketplace, domínios, suporte ou aumento de cota.
- Não tocar em recursos `aws-controltower-*`, `AWSControlTower`, `AWSReservedSSO_*`, `stacksets-exec-*`, CloudTrail e Config, nem usar esses nomes.
- EC2 não é usado neste projeto.
- "Acesso negado" pode vir de regra da organização: registrar a mensagem e avisar o Scrum Master no mesmo dia.
