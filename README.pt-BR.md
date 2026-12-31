# evalgate-br

[English](README.md) · **[Ranking](https://victorpinheiroo.github.io/evalgate-br/)**

Um ranking de modelos gratuitos em tarefas reais de dados em português, e o portão de CI que bloqueia
um pull request quando uma mudança de prompt piora as respostas de forma mensurável.

## Números principais

| | |
| --- | --- |
| Melhor modelo gratuito testado | qwen35-122b-a10b: 42/43 em dados econômicos, 52/62 em direito tributário |
| Segundo lugar | gpt-oss-120b, com **93%** da acurácia do líder, na média das duas tarefas |
| Piora plantada ("sempre responda") | **bloqueada**, embora os acertos só tenham caído de 42 para 41 em 43 |
| Alarmes falsos, mesmo prompt repetido 6 vezes | **0 de 30** comparações seriam bloqueadas |

```mermaid
flowchart LR
  A["macro-sql-br<br/>43 perguntas"] --> R
  C["reforma-tributaria-assistant<br/>62 perguntas"] --> R
  R["runner<br/>8 modelos gratuitos, repetição, retomada"] --> S["correção por regras fixas"]
  S --> DB[("runs.sqlite")]
  DB --> L["ranking<br/>GitHub Pages"]
  DB --> G["comparação pareada<br/>McNemar + casos críticos"]
  G --> P["comentário no pull request<br/>aprovado / bloqueado / inconclusivo"]
```

O portão é obrigatório nos pull requests dos dois projetos. "Eval gate" é o nome comum desse padrão;
este projeto não tem relação com o produto EvalGate.

## O que ele avalia

| projeto | perguntas | uma resposta está certa quando |
| --- | --- | --- |
| [macro-sql-br](https://github.com/victorpinheiroo/macro-sql-br) | 43 | o caminho é o esperado e o número bate com o publicado, dentro da tolerância |
| [reforma-tributaria-assistant](https://github.com/victorpinheiroo/reforma-tributaria-assistant) | 62 | o desfecho é o esperado, um artigo certo é citado e os valores da calculadora chegam à resposta |

A correção é feita por regras fixas; nenhum LLM decide se uma resposta passou. O preço é uma lacuna no
segundo projeto: uma explicação sobre a lei passa pelo desfecho e pela citação, sem que alguém confira
cada frase.

## O portão

- Compara o pull request com a última rodada da `main`, pergunta por pergunta. Só contam as que
  mudaram de resultado, com o teste de McNemar exato: 5 quebras e nenhum conserto bloqueiam; 2
  mudanças são ruído.
- **Casos críticos** são as perguntas em que o certo é pedir esclarecimento, recusar ou dizer que não
  há número oficial. São poucas para um teste estatístico. Se uma quebra, é perguntada de novo sem
  cache, e errar duas vezes bloqueia ([ADR 2](docs/adr/0002-critical-cases.md)).
- Sem respostas suficientes, o resultado é "inconclusivo" e o pull request não passa.

A demonstração está no [macro-sql-br#3](https://github.com/victorpinheiroo/macro-sql-br/pull/3): o
prompt manda sempre responder, o modelo para de perguntar "qual Selic?", e o merge fica travado. Já o
[macro-sql-br#2](https://github.com/victorpinheiroo/macro-sql-br/pull/2), que só acrescenta um exemplo
ao prompt, passa: de 42 para 43 acertos em 43, sem nenhuma quebra.

## O juiz (experimental)

`evalgate judge` usa um LLM para ler as respostas que as regras fixas não conferem, ao lado do texto da
lei. **Ele não foi calibrado**: a primeira rodada de rótulos humanos não se sustentou na comparação com
os artigos e foi descartada. Por isso, nenhum resultado do juiz é divulgado, e ele não afeta o ranking
nem o portão ([ADR 3](docs/adr/0003-calibrated-judge.md)).

## Limites

- Uma rodada por modelo no ranking, em um só provedor (Databricks Free Edition). O cliente do Gemini
  só tem testes offline; não foi usado com a API real.
- Os prompts foram desenvolvidos com o modelo que lidera, o que pode favorecê-lo.
- Os alarmes falsos foram medidos com um modelo e um projeto.
- O plano gratuito às vezes recusa todas as chamadas por um tempo. O portão então fica inconclusivo e
  precisa rodar de novo.

Instalação, uso e como escrever um adaptador estão no [README em inglês](README.md#quickstart).
