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

`bedrock:InvokeModel` não está incluído até a confirmação do modelo liberado e
seu ARN. Nenhum papel recebe ações administrativas, `Action: "*"` ou
`Resource: "*"`. Estes documentos ainda não criam papéis nem aplicam permissões
na conta AWS.

