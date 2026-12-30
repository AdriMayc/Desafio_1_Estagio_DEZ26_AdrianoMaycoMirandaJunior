# DEVELOPMENT_STANDARDS

## 1. Estrutura

O [README](../README.md) descreve a estrutura e os comandos. Preserve os insumos
e a função buscar() do Bootcamp. As adaptações de texto do índice devem manter
a ordem das seções e ser verificadas com o gabarito.

## 2. Nomes

| Item | Padrão | Exemplo |
|---|---|---|
| Recursos AWS | `ht-<função>` | `ht-ingestao`, `ht-wg` |
| Bucket | `ht-datalake-<id-da-conta>` | |
| Banco Glue | snake_case | `ht_datalake` |
| Tags | `Name`, `Project=horizontetech` | |
| Python | `snake_case`; classes em `PascalCase`; constantes em `MAIUSCULAS` | `gerar_chunks` |
| Idioma | Nomes de domínio em português, sem acentos | |

## 3. Código

- Python 3.13 nas Lambdas.
- Funções pequenas, com uma responsabilidade; regras de negócio separadas das chamadas AWS.
- Configuração em `infra/config.py` e variáveis de ambiente `BUCKET`, `MODEL_ID` e `GUARDRAIL`. O limiar original é 0,30. O assistente implantado usa `amazon.nova-lite-v1:0` e uma versão numerada da proteção regional.
- Validar entradas: pergunta vazia ou longa demais, colunas do CSV, documento aguardando metadados (log explícito).
- Erros: capturar exceções específicas, registrar com contexto e propagar. Nunca ignorar em silêncio.
- Logs em JSON: `evento`, `componente`, `resultado`, detalhes.
- `boto3` com limite de tentativas. O avaliador desativa repetições automáticas na invocação síncrona para evitar duplicar custo.
- Dependências com versão fixada; incluir só o necessário (`boto3`, `pyarrow`, `pandas`, `scikit-learn`, `pytest` e dependências transitivas necessárias ao TF-IDF).
- Confira os recursos antes de reaplicar a infraestrutura. O criador do Guardrail interrompe a execução quando encontra o nome do projeto. Para reutilizá-lo, passe a referência da versão publicada aos scripts de IAM e Lambda.

## 4. Testes

`pytest`, sem chamadas reais à AWS, para: extração de seções, assinatura incremental e mudança de status, 4 verificações, reconciliação independente de `raw`, dez perguntas do gabarito, formato dos 5 campos, threshold sem chamada ao modelo, perguntas sem cobertura acima do limiar, recusas do modelo, exclusão do `POL-004` e chamada mockada ao Bedrock.

## 5. Git e documentação

- Branch `desafio-1`; commits pequenos com mensagem no imperativo; um Pull Request.
- `README.md`: decisões, trade-offs, custo estimado, como executar, "Como usei IA".
- `saidas.md`: evidências na ordem das Partes, somente texto.
- `reflexao.md`: 3 respostas em texto corrido, escritas pelo aluno.
- Antes do PR: conferir segredos, evidências completas e a matriz de rastreabilidade.
