# PROJECT_GUIDELINES

A matriz resume o enunciado v4. Os documentos abaixo registram decisões do projeto e procedimentos internos. A escolha de três Lambdas e de DDL sem crawler é arquitetural.

- `ARCHITECTURE.md`: componentes, fluxos e dados.
- `AWS_GOVERNANCE.md`: custo, segurança e IAM.
- `DEVELOPMENT_STANDARDS.md`: código, nomes, testes, documentação e uso de IA.

Cada decisão tem um único dono: o arquivo que a define. Os demais apenas a referenciam.

**Marcadores de origem:** `[PDF]` exigência do desafio · `[APROVADO]` decidido pelo aluno · `[PROPOSTO]` sugestão técnica, vale até ser contestada · `[PENDENTE]` não decidido.

## 1. Objetivo [PDF]
Levar os dados e o assistente de políticas da Horizonte Tech (empresa fictícia) para a AWS: pipeline serverless, dados catalogados, custo conhecido e respostas geradas no Amazon Bedrock com fonte citada. Entrega individual por Pull Request.

- O autor confirmou a prorrogação do prazo de 23/12/2026 para 31/12/2026.
- O autor confirmou que as ferramentas registradas em [Como usei IA](../README.md#como-usei-ia) estão liberadas para a turma.
- Meta: nota máxima nas 6 dimensões [APROVADO].

## 2. Requisitos

| ID | Requisito | Classe |
|---|---|---|
| R01 | Bucket S3 com `raw/`, `trusted/`, `refined/` | Obrigatório |
| R02 | Política IAM mínima da Lambda, cada permissão justificada | Obrigatório |
| R03 | Teste de acesso negado com o mesmo papel | Obrigatório |
| R04 | Evento S3 em `raw` dispara Lambda que registra metadados no CloudWatch | Obrigatório |
| R05 | Enviar `metadados.csv` + 12 documentos; reenvio não duplica o resultado | Obrigatório |
| R06 | Tabela `documentos` com as 7 colunas do CSV | Obrigatório |
| R07 | Tabela `chunks` (`doc_id`, `secao`, `texto`, `status`), uma linha por seção | Obrigatório |
| R08 | Parquet em `trusted`, `chunks` particionada por `status`, tabelas no Glue Data Catalog | Obrigatório |
| R09 | 3 consultas Athena (1 com junção) e medição com e sem filtro de partição | Obrigatório |
| R10 | Verificar contagem, nulos, duplicidade e schema; registrar falha e tratamento se ocorrerem | Obrigatório |
| R11 | Reconciliar `raw` x `trusted` (12 documentos, 46 seções) | Obrigatório |
| R12 | Assistente lê do bucket e `responder()` gera com Bedrock a partir do chunk | Obrigatório |
| R13 | 10 perguntas nas versões extrativa e gerada, comparando fidelidade | Obrigatório |
| R14 | Custo e latência na comparação | Obrigatório para nível 5 |
| R15 | Pricing Calculator com premissas, localização dos logs, limpeza registrada | Obrigatório |
| R16 | PR com `README.md`, `saidas.md`, `reflexao.md`, código, IAM e SQL | Obrigatório |
| R17 | "Como usei IA" por Parte, com ao menos 1 sugestão aceita e 1 rejeitada no conjunto | Obrigatório |
| R18 | Reflexão: 3 perguntas em texto corrido | Obrigatório |
| R19 | Guardrail no Amazon Bedrock com 3 perguntas fora do escopo, resultados e ajustes | Opcional (Stretch) |

## 3. Restrições [PDF]
1. Somente a conta indicada, sem conta pessoal.
2. Somente região, serviços e modelos liberados.
3. Até US$ 5 por mês.
4. Crawler somente quando a estrutura mudar.
5. Código em Python.
6. Sem chaves, senhas ou tokens no código ou no repositório.
7. Somente dados sintéticos.
8. Somente ferramentas de IA liberadas para a turma, com registro do uso.
9. `buscar()` não muda. Threshold mantido: abaixo dele o modelo não é chamado.
10. `POL-004` (revogado) fora do ranqueamento.
11. Saída em texto puro, nesta ordem: `PERGUNTA`, `RESPOSTA`, `FONTE`, `SCORE`, `STATUS`. Sem cores, emojis ou símbolos de status.
12. `FONTE` (id, título, seção) e `SCORE` vêm de `buscar()`. Sem resposta, `FONTE: nenhuma`.
13. `STATUS`: `encontrado` ou `nao_encontrado`. A P10 fica `nao_encontrado`.
14. O assistente responde somente pelo corpus e por documentos vigentes.
15. Evidências somente em texto.

## 4. Governança

### 4.1 Hierarquia
1. Requisitos e restrições do PDF.
2. Segurança e governança aprovadas.
3. Arquitetura aprovada.
4. Boas práticas de engenharia.
5. Otimizações opcionais.

Exceções exigem autorização prévia e explícita do aluno.

### 4.2 Fidelidade e uniformidade
- Não substituir nem remover requisito por conveniência.
- Uma única forma de resolver cada problema. Sem código duplicado, recurso redundante ou solução temporária permanente.
- Não introduzir tecnologia ou padrão sem necessidade comprovada.
- Mudança de arquitetura exige explicar: problema, insuficiência do atual, componentes afetados, impacto em custo, segurança e manutenção, e como manter a consistência. Nada muda em silêncio.

### 4.3 Fluxo de cada implementação
Consultar as diretrizes, conferir o PDF, considerar a arquitetura, avaliar custo e IAM, preservar padrões, apontar conflitos, propor a abordagem e implementar só depois de resolver dúvidas relevantes.

Se um pedido contrariar uma regra: não executar, citar a regra, explicar o impacto, propor alternativa e pedir autorização para alterar a diretriz. A IA não tem autorização para flexibilizar regras sozinha.

## 5. Rastreabilidade

| Req. | Diretriz | Como validar (evidência em `saidas.md`) |
|---|---|---|
| R01 | ARCH 3 | Nome do bucket e prefixos |
| R02 | GOV 2 | JSON da política e justificativas |
| R03 | GOV 3 | Mensagem `AccessDenied` |
| R04 | ARCH 4.1 | Configuração do evento e trecho do log |
| R05 | ARCH 4.2 | Contagens iguais antes e depois do reenvio |
| R06-R08 | ARCH 3 e 4.2 | Schema, partições, tabelas no catálogo |
| R09 | ARCH 4.3 | SQL, resultados e bytes varridos |
| R10-R11 | ARCH 4.4 | Resultado das 4 verificações e tabela de reconciliação |
| R12-R14 | ARCH 4.5 | 20 saídas e tabela comparativa |
| R15 | GOV 1 e 4 | Estimativa, logs e recursos removidos |
| R16-R18 | DEV 5 | Checklist do PR |
| R19 | ARCH 4.5 | 3 perguntas, resultados e ajuste |

## 6. Auditoria de entrega contra o enunciado v4

Revisão atualizada em 30/12/2026. As evidências estão em [saidas.md](../saidas.md). A conferência abaixo segue as seis dimensões da rubrica da página 7 do PDF v4. A nota depende da avaliação da turma.

| Dimensão | Evidência conferida | Limite da evidência |
|---|---|---|
| 1. Ambiente e segurança | Três papéis, políticas e justificativas. O papel da ingestão recebeu HTTP 403 ao listar o bucket. | O nome do bucket está com a conta mascarada. A negativa comprova a ação testada. |
| 2. Ingestão | 13 recebimentos no CloudWatch e 25 ETags estáveis após o reenvio. | A causa da ausência inicial de eventos observados permanece indeterminada. |
| 3. Catálogo | Duas tabelas, três consultas, junção e medição com e sem filtro. | Redução de 590 bytes sem economia comprovada na fatura. |
| 4. Qualidade | Quatro controles e reconciliação de 12 documentos e 46 seções no S3. | A perda e a recuperação do Parquet foram reproduzidas em memória. |
| 5. Assistente | 66 invocações na Lambda. As 20 saídas do gabarito incluem comparação de fidelidade, custos e latências. P10 e as dez perguntas adicionais sem cobertura receberam `nao_encontrado` nos dois modos. | P04, P05 e P07 perderam detalhes. Na simulação local, uma [pergunta curta sobre férias](../saidas.md#limite-da-busca-em-perguntas-curtas) recuperou uma seção sobre venda de dias. |
| 6. Documentação, custo e IA | README com decisões, alternativas e ferramentas por etapa. Estimativa de 14 itens e [inventário do S3](../saidas.md#logs-e-limpeza) após a remoção de quatro ZIPs antigos. | A estimativa mantém as premissas de 29/12. O ambiente e dois pacotes foram mantidos para demonstração e recuperação. |
| Stretch | Bedrock Guardrails bloqueou os três casos externos e sete outros casos nos dois modos. | A amostra não garante cobertura para todas as formulações. |

### Pendências para o autor

- Revisar o README, a reflexão e as evidências.
- Conferir a branch publicada e o PR individual. Enviar o link no AI/R Learning.
- Após a demonstração, conferir e registrar a retirada dos recursos que deixarem de ser necessários.

## 7. Riscos

- Falhas simuladas de qualidade devem ser identificadas como tal. Não modificar os insumos para provocar falha real.
- Eventos concorrentes podem repetir trabalho. Após estabilização, conferir as duas zonas.
- Os ZIPs incluem bibliotecas nativas. Validar o runtime e a memória no ambiente de destino.
- A organização pode restringir ações mesmo com o perfil administrativo.

## 8. Controle de alterações

As datas indicam quando cada etapa ocorreu. Os commits de 30/12 também preservam evidências da execução de 29/12.

| Versão ou registro | Data da etapa | Mudança | Autorizado por |
|---|---|---|---|
| 0.9 | 28/12/2026 | Versão inicial das diretrizes | Aluno |
| 0.10 | 28/12/2026 | A segunda Lambda (`ht-processamento`) automatizou a carga em `trusted` por evento | Aluno |
| 0.11 | 28/12/2026 | Seleção inicial do Amazon Nova Lite, antes da confirmação do acesso na conta da turma | Aluno |
| 0.12 | 28/12/2026 | Busca e assistente integrados localmente. Pacote Python 3.13 validado sem chamadas AWS | Aluno |
| `167d089` | 29/12/2026 | Implantação das três funções, catálogo, consultas, reconciliação e avaliação com Nova Lite e Guardrail v1 na conta da turma | Aluno |
| `3f4b408` | 30/12/2026 | Validação lexical de relevância nos dois modos, conferência automática do gabarito e 202 testes locais aprovados | Aluno |
| `51c23b3` | 30/12/2026 | Registro das 66 invocações reais após a atualização e da remoção de quatro ZIPs antigos. Pacotes ativo e anterior preservados | Aluno |
