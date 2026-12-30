# Templates de execução

`infra.iam.carregar_documentos_iam` substitui conta, região e bucket em memória. O template do assistente começa sem permissão de inferência. Somente a seleção explícita de um modelo regional anexa a ação no ARN exato. Ao executar novamente a criação de papéis sem o modelo, a política volta ao modo extrativo.

Com `--guardrail ID:VERSAO`, o gerador acrescenta `bedrock:ApplyGuardrail` para um único ARN regional. A versão numerada fica na configuração da Lambda. Mantenha a opção ao reaplicar o IAM para preservar o acesso.

A [governança](../../docs/AWS_GOVERNANCE.md) descreve as ações, os recursos e a demonstração de negativa. O [README](../../README.md) indica a ordem de implantação.
