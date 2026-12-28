# Políticas IAM

Os JSON são templates carregados por `infra/iam.py`. Os marcadores de conta,
região e bucket são preenchidos em memória; não inclua IDs nem credenciais nos
arquivos versionados.

- `lambda-trust.json`: trust policy somente para `lambda.amazonaws.com`.
- `ht-ingestao-role.json`: logs e invocação da Lambda de processamento; sem acesso S3.
- `ht-processamento-role.json`: origem e controle em leitura, escrita em `trusted/`
  e exclusão limitada a `trusted/chunks/`.
- `ht-assistente-role.json`: logs e leitura somente de `raw/corpus/` e
  `raw/metadados.csv`.

`bedrock:InvokeModel` não está incluído: Nova Lite (`amazon.nova-lite-v1:0`) foi
escolhido para início, mas sua autorização pela turma e disponibilidade na
conta ainda precisam ser confirmadas. Quando liberado, a permissão deve apontar
somente ao ARN desse modelo. Nenhum papel recebe ações administrativas,
`Action: "*"` ou `Resource: "*"`.

`python -m infra.implantar_iam` faz somente a validação de identidade por padrão.
Use `--criar-papeis` para criar ou atualizar apenas `ht-ingestao-role` e
`ht-processamento-role`. O script recusa papéis existentes sem as tags do
projeto, com política de confiança divergente ou com permissões adicionais.
O papel de assistente e qualquer permissão Bedrock permanecem fora desta etapa.

