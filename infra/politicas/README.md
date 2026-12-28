# Políticas IAM

Os arquivos JSON desta pasta devem conter permissões mínimas por papel:

- `ht-ingestao-role`
- `ht-processamento-role`
- `ht-assistente-role`

Nenhum papel pode receber ações administrativas, `Action: "*"`, `Resource: "*"`
ou políticas gerenciadas amplas.

