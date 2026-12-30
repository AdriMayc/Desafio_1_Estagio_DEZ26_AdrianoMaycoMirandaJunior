# Reflexão

## 1. Qual decisão técnica você mudaria se fizesse o desafio de novo? Por quê? 

Se eu refizesse o desafio uma outra vez, eu planejaria desde o início uma etapa para verificar se o trecho recuperado realmente responde à pergunta. Pois as dez perguntas do gabarito tiveram os resultados esperados, mas um teste adicional na Lambda me mostrou uma limitação. Ao perguntar pelo valor do auxílio-creche, o assistente recuperou um trecho sobre o auxílio para trabalho remoto. A busca TF-IDF atribuiu ao trecho um score de 0,36, acima do limiar de 0,30. Embora o Nova Lite tenha respondido que não havia informação suficiente, o assistente manteve o status `encontrado` e citou a política de trabalho remoto. Esse caso me mostrou que a semelhança entre as palavras da pergunta e as do documento pode levar o sistema a confundir benefícios diferentes. Eu manteria a busca e o limiar exigidos pelo desafio e testaria uma validação semântica antes de classificar a informação como encontrada. Para decidir se valeria a pena adotá-la, compararia a redução de falsos positivos com o impacto no custo e no tempo de resposta.

## 2. Em qual pergunta de perguntas_gabarito.csv a resposta gerada foi pior que a  extrativa? O que explica a diferença? 

Na minha avaliação, a P07 foi o caso em que a resposta gerada ficou mais prejudicada em relação à extrativa. As duas informaram o prazo de cinco dias úteis após o último dia de trabalho e o agendamento com a TI. A gerada, porém, mencionou apenas o notebook e deixou de fora o monitor, a cadeira e o crachá. Quem se orientasse só por ela poderia devolver o notebook e acreditar que já tinha cumprido toda a obrigação. Na P05, também faltou informar que a senha deve ser trocada a cada 180 dias. Imaginei que o próprio sistema pudesse solicitar essa troca automaticamente, embora a política não confirme isso. Por esse motivo, considerei mais preocupante o risco de uma devolução incompleta. Como o modelo recebeu o trecho inteiro na P07, minha interpretação é que ele priorizou o item citado na pergunta e, ao resumir a regra, descartou os demais.

## 3. Qual permissão você removeu ou reduziu durante o desafio? O que mudou?

Durante o desafio, reduzi o alcance da permissão `s3:GetObject` no papel `ht-processamento-role`. Antes, a função de processamento podia ler qualquer objeto em `raw/*`. Limitei a leitura nessa zona aos documentos em `raw/corpus/*.md` e ao arquivo `raw/metadados.csv`. Também restringi a leitura dos controles em `trusted/_controle/` aos arquivos JSON. Com isso, a função continuou recebendo os dados necessários para processar as políticas, e a permissão deixou de abranger arquivos de outras finalidades que a empresa pudesse acrescentar à zona de origem. Foi assim que apliquei o princípio do menor privilégio.

