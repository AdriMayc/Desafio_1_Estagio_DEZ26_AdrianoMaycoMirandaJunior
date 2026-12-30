# Governança AWS

## 1. Limites

Use somente a conta individual da turma, o perfil temporário e `us-east-1`. O guia geral v7 menciona US$ 10 para a conta. O desafio v4 limita este trabalho a **US$ 5 por mês**. Confira o gasto no início e no fim de cada sessão. Custos podem aparecer com atraso. Alertas em 50%, 80% e 100% dependem de permissão e não interrompem o consumo. Confira o [cenário mensal](../README.md#custo-mensal) na Pricing Calculator.

Em 30/12/2026, o workgroup `ht-wg` do Athena estava ativo com limite de **10 MiB por consulta** (10.485.760 bytes). A [estimativa de custo](../saidas.md#aws-pricing-calculator-com-guardrails) usa 10 MB faturáveis por consulta como premissa de cálculo. O limite configurado controla o volume varrido.

Ajuste memória e timeout em `infra/config.py` com base na duração e na memória máxima registradas nos logs. Interrompa a execução se houver repetição de erros, notificações recursivas ou aumento inesperado do consumo.

## 2. IAM

Os [templates](../infra/politicas/) confiam somente em `lambda.amazonaws.com`. As três funções têm `logs:CreateLogStream` para abrir fluxos e `logs:PutLogEvents` para registrar eventos no grupo da própria função. O provisionador cria os grupos e define retenção.

| Papel | Ação | Escopo e motivo |
|---|---|---|
| ht-ingestao-role | lambda:InvokeFunction | Acionar exclusivamente ht-processamento. Os metadados vêm do evento |
| ht-processamento-role | s3:GetObject | Ler e consultar ETags de raw/corpus/*.md, raw/metadados.csv e trusted/_controle/*.json |
| ht-processamento-role | s3:ListBucket | Listar raw/corpus/, conferir raw/metadados.csv, trusted/_controle/*.json e localizar resultados com prefixo trusted/chunks/status= |
| ht-processamento-role | s3:PutObject | Atualizar somente documentos/documentos.parquet, controles JSON e Parquets nas duas partições de trusted |
| ht-processamento-role | s3:DeleteObject | Retirar o Parquet da partição antiga entre vigente e revogada |
| ht-assistente-role | s3:GetObject | Ler raw/metadados.csv e raw/corpus/*.md para montar o índice |
| ht-assistente-role | s3:ListBucket | Listar somente raw/corpus/ para verificar os ETags |
| ht-assistente-role | bedrock:InvokeModel | Opcional, somente para Converse no ARN regional explicitamente autorizado |
| ht-assistente-role | bedrock:ApplyGuardrail | Somente no ARN de ht-assistente-guardrail da conta em us-east-1. Verifica a entrada nos dois modos. |

Os ARNs de S3 e as condições de listagem usam o bucket da conta. A política da função restringe a invocação pelo S3 ao ARN do bucket e à conta. O operador controla os ZIPs e a execução sob demanda das verificações. Nenhuma Lambda pode escrever em raw ou administrar infraestrutura.

## 3. Segurança

O script consulta HeadBucket com ExpectedBucketOwner antes de criar. Só um 404 de ausência permite criação. Na reutilização, exige região, tags Name e Project=horizontetech, bloqueio público completo, propriedade do bucket sem ACLs, SSE-S3, política TLS e ciclo de vida esperados. Configuração ausente ou diferente interrompe a execução. Revise manualmente até diferenças equivalentes de representação. Não execute dois provisionamentos simultâneos, pois a verificação e a criação são chamadas distintas.

### Teste de acesso negado da Parte 0

Somente após autorização, crie uma função temporária sem gatilho, com tags próprias do projeto e o **mesmo ARN de ht-ingestao-role**. Compare o campo Role das duas funções e configure BUCKET com o nome do bucket validado. Não acrescente permissões. A função de teste pode devolver o resultado ao invocador mesmo sem permissão de logs no grupo temporário.

```python
import os
import boto3
from botocore.exceptions import ClientError

def handler(event, context):
    try:
        boto3.client("s3").list_objects_v2(Bucket=os.environ["BUCKET"], MaxKeys=1)
    except ClientError as erro:
        if erro.response["Error"]["Code"] != "AccessDenied":
            raise
        return {"acao": "s3:ListBucket", "erro": erro.response["Error"]["Code"],
                "http": erro.response["ResponseMetadata"]["HTTPStatusCode"]}
    raise RuntimeError("Listagem permitida. Revise o papel e a política do bucket.")
```

Invoque a função temporária uma vez de modo síncrono. Registre ação, recurso, papel, retorno real e horário. Diferencie uma falha de execução de uma negativa S3. Confira políticas da conta antes de atribuir a causa. Remova a função temporária e qualquer grupo criado exclusivamente para ela. O handler de ingestão espera Records de S3 e permanece sem diagnóstico de produção.

## 4. Logs e limpeza

Em 30/12/2026, os grupos `/aws/lambda/ht-ingestao`, `/aws/lambda/ht-processamento` e `/aws/lambda/ht-assistente` estavam configurados com retenção de 14 dias. Para reproduzir essa configuração, use `--retencao-logs-dias 14` com `--aplicar`. A validação local dos pacotes não consulta o CloudWatch. As verificações de dados emitem JSON no terminal. Preserve as evidências em texto sem credenciais.

Na [limpeza de 30/12](../saidas.md#logs-e-limpeza), foram removidos quatro ZIPs antigos do assistente. O ambiente permanece disponível para demonstração com o pacote ativo e a versão anterior para recuperação.

### Encerramento após a demonstração

A limpeza é manual porque o bucket pode preexistir e o catálogo, alertas e workgroup podem estar compartilhados. `python -m infra.remover` imprime somente um inventário previsto. Para cada entrada, confira a conta, região, ARN, tags, dependências e registro de criação. Marque explicitamente “confirmo remover <ARN ou chave>” no inventário de trabalho antes de executar a ação no console. Sem prova de propriedade exclusiva, preserve o recurso.

1. Suspenda cargas, remova apenas a notificação criada pelo projeto e a respectiva permissão. Aguarde invocações e tentativas pendentes.
2. Preserve logs necessários. Remova funções do projeto, grupos exclusivos, políticas inline e papéis sem outros consumidores.
3. Retire partições, tabelas e banco exclusivo, workgroup próprio e eventual alerta criado pelo projeto.
4. Revise objetos e versões individualmente, incluindo resultados e artefatos. Preserve os originais locais. Remova o bucket apenas se criado para este projeto e vazio.
5. Após a retirada da Lambda, confira a propriedade de ht-assistente-guardrail e das versões antes de removê-las. Confira o inventário restante e o custo. Registre em saidas.md as remoções reais e as justificativas de retenção.

## 5. Regras da conta

Use o portal da turma com MFA. Não crie usuários, chaves permanentes, compromissos de compra, produtos de Marketplace ou pedidos de aumento de cota. Não altere CloudTrail, Config, Control Tower, perfis reservados ou recursos da organização. Respeite serviços bloqueados, incluindo Redshift, EMR, EKS, ELB, CloudFront, Route 53 e Amazon Q. Em falha de acesso, registre o erro sem segredos e avise o Scrum Master no mesmo dia.
