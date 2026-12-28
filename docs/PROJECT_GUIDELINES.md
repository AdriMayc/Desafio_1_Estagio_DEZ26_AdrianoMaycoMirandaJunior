# PROJECT_GUIDELINES

Documento principal. Ele e os três abaixo formam um único conjunto de regras obrigatórias:

- `ARCHITECTURE.md`: componentes, fluxos e dados.
- `AWS_GOVERNANCE.md`: custo, segurança e IAM.
- `DEVELOPMENT_STANDARDS.md`: código, nomes, testes, documentação e uso de IA.

Cada decisão tem um único dono: o arquivo que a define. Os demais apenas a referenciam.

**Marcadores de origem:** `[PDF]` exigência do desafio · `[APROVADO]` decidido pelo aluno · `[PROPOSTO]` sugestão técnica, vale até ser contestada · `[PENDENTE]` não decidido.

## 1. Objetivo [PDF]
Levar os dados e o assistente de políticas da Horizonte Tech (empresa fictícia) para a AWS: pipeline serverless, dados catalogados, custo conhecido e respostas geradas no Amazon Bedrock com fonte citada. Entrega individual por Pull Request.

- Prazo: 31/12/2026, prorrogação informada pelo aluno (o PDF registra 23/12/2026).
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
| R10 | Verificar contagem, nulos, duplicidade e schema; registrar falha e tratamento | Obrigatório |
| R11 | Reconciliar `raw` x `trusted` (12 documentos, 46 seções) | Obrigatório |
| R12 | Assistente lê do bucket e `responder()` gera com Bedrock a partir do chunk | Obrigatório |
| R13 | 10 perguntas nas versões extrativa e gerada, comparando fidelidade | Obrigatório |
| R14 | Custo e latência na comparação | Obrigatório para nível 5 |
| R15 | Pricing Calculator com premissas, localização dos logs, limpeza registrada | Obrigatório |
| R16 | PR com `README.md`, `saidas.md`, `reflexao.md`, código, IAM e SQL | Obrigatório |
| R17 | "Como usei IA" por Parte, com 1 sugestão aceita e 1 rejeitada | Obrigatório |
| R18 | Reflexão: 3 perguntas em texto corrido | Obrigatório |
| R19 | Guardrail com 3 perguntas fora do escopo | Opcional (Stretch) |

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

## 6. Pendências

| ID | Pendência | Bloqueia |
|---|---|---|
| P1 | Código original de `buscar()`, threshold e dependências para integrar o handler conforme R12-R14 | Resolvida localmente; implantação e avaliação real da Parte 4 pendentes |
| P2 | Seções em Markdown iniciadas por `##`; status `vigente`/`revogada` em `metadados.csv` | Resolvida pelos insumos |
| P3 | Amazon Nova Lite (`amazon.nova-lite-v1:0`) selecionado para início; confirmar autorização da turma e inferência liberada na conta em `us-east-1` | Parte 4 |
| P4 | Confirmar que a ferramenta de IA usada é liberada para a turma | Entrega |

## 7. Riscos
- **Falha de qualidade:** o aluno espera ao menos um erro nos insumos e não quer injetar dados. Se nenhuma falha aparecer, parar e decidir: o nível 5 da dimensão 4 fica em risco.
- **Concorrência:** os 13 envios geram execuções simultâneas. Gravações são determinísticas; validar as contagens após a carga.
- **Layer com `pyarrow`:** uma regra da organização pode bloqueá-la; testar cedo.
- **Regras da organização:** podem negar ações mesmo com o perfil administrador.

## 8. Controle de alterações

| Versão | Data | Mudança | Autorizado por |
|---|---|---|---|
| 0.9 | 28/12/2026 | Versão inicial, com pendências P1 a P4 | Aluno |
| 0.10 | 28/12/2026 | Segunda Lambda (`ht-processamento`) torna a carga em `trusted` automática por evento | Aluno |
| 0.11 | 28/12/2026 | Seleção inicial de Amazon Nova Lite; autorização da turma e acesso da conta continuam pendentes | Aluno |
| 0.12 | 28/12/2026 | Busca e assistente integrados localmente; pacote Python 3.13 validado sem chamadas AWS | Aluno |
