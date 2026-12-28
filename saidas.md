# Evidências locais

## Assistente e empacotamento

- Busca do notebook original integrada; threshold mantido em 0,30.
- Avaliação local das 10 perguntas do gabarito; `POL-004` excluída e P10 abaixo do threshold.
- Testes: `python -m pytest -q` — 128 passaram.
- Dependências: `python -m pip check` — nenhuma dependência quebrada.
- Pacotes gerados sem chamadas AWS para Linux x86_64/Python 3.13:
  - `ht-ingestao`: 3.244 bytes compactados; 7.271 bytes descompactados.
  - `ht-processamento`: 46.692.497 bytes compactados; 147.104.858 bytes descompactados.
  - `ht-assistente`: 62.373.610 bytes compactados; 205.290.853 bytes descompactados.
- O ZIP do assistente excede 50 MiB para upload direto, mas fica abaixo do limite descompactado de 250 MiB. A implantação deve obter o código por S3; nenhum upload foi feito.
- S3 e Bedrock foram simulados nos testes. Não houve chamadas, alterações ou implantação na AWS.

## Evidências pendentes da execução AWS

Implantação e logs reais, teste de acesso negado, carga e reenvio dos 13 objetos,
resultados de Glue/Athena, reconciliação do conteúdo em S3 e comparação das 10
respostas com Nova Lite, incluindo custo e latência.

