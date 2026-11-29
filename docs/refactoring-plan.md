# Plano de refatoração

Este plano guia a passagem da `v1-coupled` para a `v2-decoupled`: a aplicação deixa de conhecer provider, nome de
modelo físico, formato de API e credencial de provider, e passa a pedir uma **capacidade** por nome lógico a um AI
Gateway (LiteLLM, serviço `gateway` do compose). A refatoração é guiada pela métrica de acoplamento (Main Sequence)
e protegida pela suíte de caracterização, que está congelada desde a tag `v1-coupled`.

Etapas: fase 4 = gateway e piloto (este documento); fase 5 = migração de F2, F3 e F4 e tag `v2-decoupled`; fase 6 =
governança e resiliência no gateway.

Todos os números usam a régua fixa do `metrics/coupling.py` (a mesma nas três medições): componente é cada módulo
`.py` de `app/helpdesk/` (exceto `__init__.py`); dependência é um import que resolve para outro componente; Ca é
quantos componentes importam este; Ce é quantos este importa; I = Ce / (Ce + Ca), ou 0 quando Ce + Ca = 0; A = classes
abstratas (`Protocol` ou `ABC`) ÷ total de classes, ou 0 quando o módulo não tem classes; D = |A + I − 1|. Zona de
dor: A < 0,5, I < 0,5 e D ≥ 0,5. Valores com duas casas e vírgula decimal.

## Ponto de partida

Medição da `v1-coupled` (`metrics/results/v1-coupled.csv`):

| Componente | Ca | Ce | I | A | D |
|---|---|---|---|---|---|
| `classification` | 1 | 3 | 0,75 | 0,00 | 0,25 |
| `config` | 6 | 0 | 0,00 | 0,00 | 1,00 |
| `extraction` | 1 | 3 | 0,75 | 0,00 | 0,25 |
| `llm` | 4 | 1 | 0,20 | 0,00 | 0,80 |
| `main` | 0 | 5 | 1,00 | 0,00 | 0,00 |
| `report` | 1 | 4 | 0,80 | 0,00 | 0,20 |
| `schemas` | 5 | 0 | 0,00 | 0,00 | 1,00 |
| `suggestion` | 1 | 3 | 0,75 | 0,00 | 0,25 |
| `tickets` | 1 | 1 | 0,50 | 0,00 | 0,50 |

Na zona de dor (A < 0,5, I < 0,5, D ≥ 0,5): **`config`** (I 0,00, D 1,00), **`llm`** (I 0,20, D 0,80) e
**`schemas`** (I 0,00, D 1,00). `tickets` tem D = 0,50 mas I = 0,50, então não satisfaz I < 0,5 e fica fora da zona.

De onde vem o acoplamento: as quatro features importam `config` e `llm` (`from . import config, llm`), e `llm`
cada feature escolhe o provider e o modelo (`llm.call_openai(config.CLASSIFICATION_MODEL, …)`); `llm` instancia
diretamente os SDKs `openai` e `anthropic` com as chaves e URLs de `config`. Trocar provider, modelo ou credencial
atravessa todas as features. Nenhum componente é abstrato (A = 0,00 em todos), então nada permite substituir uma peça
sem tocar nos consumidores.

## Componentes-alvo e estratégia

Estrutura-alvo de `app/helpdesk/`, com os valores esperados pela mesma régua:

| Componente | Papel | Estratégia | Motivo | Ca | Ce | I | A | D |
|---|---|---|---|---|---|---|---|---|
| `ports` | `Protocol`s `LanguageModel` (`complete(capability, task, content) -> str`) e `TicketSource` (`in_period(start, end) -> list[dict]`) | Aumentar A; inverter a dependência | Features e adaptadores passam a depender de contratos abstratos, não de implementações | 6 | 0 | 0,00 | 1,00 | 0,00 |
| `gateway` | O único componente que fala com o gateway (SDK `openai` apontado para ele): `class GatewayLanguageModel(LanguageModel)` | Inverter a dependência; reduzir Ca | Isola o detalhe volátil de IA num lugar só; só o ponto de composição o importa; sem retries próprios: ver `## Revisões`, item 1 | 1 | 1 | 0,50 | 0,00 | 0,50 |
| `tickets` | `class JsonlTicketSource(TicketSource)`, lê `data/tickets.jsonl` | Inverter a dependência | A fonte de tickets passa a ser um adaptador da porta `TicketSource`, trocável sem tocar no `report` | 1 | 1 | 0,50 | 0,00 | 0,50 |
| `classification`, `suggestion`, `extraction`, `report` | Features; recebem as portas por parâmetro, cada uma com a constante da sua capacidade | Inverter a dependência | Recebem o que precisam em vez de importar `config` e `llm`; o nome lógico fica na feature | 1 | 2 | 0,67 | 0,00 | 0,33 |
| `main` | Ponto de composição: lê o ambiente, monta o adaptador do gateway e a fonte de tickets, liga as rotas | Nenhuma própria: já está na Main Sequence (I = 1,00, D = 0,00 antes e depois) | Recebe as dependências concretas que saem das features, o outro lado de "inverter a dependência"; concentra a montagem num lugar só | 0 | 7 | 1,00 | 0,00 | 0,00 |
| `schemas` | Tipos de valor (pydantic) | Nenhuma (estável por natureza) | Tipos de valor do domínio: concretos e sem dependências por definição | 5 | 0 | 0,00 | 0,00 | 1,00 |

Em `ports`, Ca = 6: `gateway`, `tickets` e as quatro features. Em `main`, Ce = 7: as quatro features, `gateway`,
`tickets` e `schemas`. Em `schemas`, Ca = 5: as quatro features e `main`.

**O que sai e por quê**

- **`config` deixa de existir.** Era o maior ponto de acoplamento da v1 (Ca = 6) e, por ser concreto e sem
  dependências, fica na zona de dor enquanto todos o importarem. Estratégia: reduzir Ca até zero. A configuração
  passa a ser lida no ponto de composição (`main`) e entregue a quem precisa: URL e chave ao adaptador do gateway,
  o caminho do arquivo ao `tickets`, e `TICKETS_PER_CALL` vira constante do `report`.
- **`llm` deixa de existir.** O `gateway` o substitui (o SDK `openai` apontado para o gateway atende todas as
  capacidades, então o SDK `anthropic` também sai da aplicação), e o `json.loads` passa a ser chamado direto nas
  features. Estratégia: inverter a dependência, trocando um módulo concreto por uma porta e um adaptador.

**Efeito, na métrica, de o adaptador declarar a porta que implementa.** `GatewayLanguageModel(LanguageModel)` e
`JsonlTicketSource(TicketSource)` declaram nominalmente a porta que implementam. O motivo é de projeto: o contrato
fica explícito e verificável. O efeito colateral na métrica é que o adaptador passa a depender de `ports`
(I = 0,50) em vez de ficar isolado (I = 0,00, e portanto na zona de dor, por ser concreto). Isso é declarado aqui, e
será repetido no ADR da métrica, para não parecer um import adicionado só para fugir da fórmula: a dependência existe
porque o contrato é parte do desenho, e não foi acrescentada para mudar o número.

**`schemas` continua na zona de dor, por escolha.** Tipos de valor do domínio são o caso típico de componente
concreto estável que o enunciado aceita como exceção. A exceção será declarada com justificativa no ADR da métrica.
`gateway` e as features nunca são exceção, e não são: nenhum deles está na zona de dor na estrutura-alvo.

## Critério de pronto

A refatoração está pronta quando todos os itens abaixo valem, e cada um se verifica por um comando:

| Critério | Verificação |
|---|---|
| A suíte de caracterização passa sem alteração | `python -m pytest tests/characterization -q` (23 passed) e `git diff v1-coupled -- tests/characterization/` vazio |
| Nenhum componente na zona de dor (A < 0,5, I < 0,5 e D ≥ 0,5), exceto `schemas` | `python metrics/coupling.py app/helpdesk v2-decoupled`; ler `metrics/results/v2-decoupled.csv`: nenhuma linha com a < 0,5, i < 0,5 e d ≥ 0,5, a não ser `schemas` |
| Só `gateway` importa o SDK `openai`; nenhuma feature importa `gateway`; só `main` depende dele | Os dois primeiros comandos do bloco abaixo |
| A aplicação não conhece nome de modelo físico nem chave de provider | Os dois últimos comandos do bloco abaixo, ambos vazios |
| O ambiente do serviço `app` não tem as chaves dos providers | `docker compose exec app env` sem elas; `docker compose config` sem `env_file`, variável nem arquivo montado com essas chaves no serviço `app` |
| Cada tarefa chega ao `large` da capacidade | Com a suíte rodando, `GET http://localhost:8090/admin/calls` mostra as chamadas de cada tarefa no modelo `large` configurado no gateway para a capacidade |
| A subida é um comando só | `cp .env.example .env && docker compose up -d --build --wait` termina com código 0 e `curl -s localhost:8000/health` responde 200 |

Comandos de verificação dos critérios de importação e de nome/chave (uma linha por comando, com o resultado esperado):

```bash
grep -rnE "^(from|import) (openai|anthropic)" app/helpdesk/        # esperado na v2-decoupled: só app/helpdesk/gateway.py
grep -rnE '^\s*(from|import)\s.*\bgateway\b' app/helpdesk/        # esperado: só app/helpdesk/main.py
grep -rE "gpt-fake|claude-fake" app/                               # esperado na v2-decoupled: vazio
grep -rE "FAKE_OPENAI_KEY|FAKE_ANTHROPIC_KEY|sk-fake-openai|sk-ant-fake" app/   # esperado na v2-decoupled: vazio
```

Na fase 4 (piloto, sem F2, F3 e F4 migradas), o segundo comando já dá só `main.py`; o primeiro ainda mostra
`gateway.py` e `llm.py`, e os dois últimos ainda acham `config.py` (nomes de modelo e chaves), que saem com `config` e
`llm` na fase 5.

A métrica é o juiz do desenho; a suíte é o juiz do comportamento. Um não substitui o outro: estrutura boa que muda o
comportamento externo é rejeitada, e comportamento preservado com componente na zona de dor também.

## Piloto

**Escopo: a F1 (classificação).** É a feature mais simples e exercita sozinha a porta `LanguageModel`, o adaptador
do gateway e a composição em `main`. As outras três features continuam chamando o provider direto durante o piloto,
de modo que o piloto isola o efeito da mudança antes de escalar para F2, F3 (com a porta `TicketSource`) e F4.

**O que o piloto observa**

1. A métrica depois do piloto, comparada com a da `v1-coupled`.
2. A suíte de caracterização inteira passando (23 testes, sem alteração).
3. Pelo `/admin/calls`, que a F1 chega ao `large` certo pelo nome lógico `helpdesk-classify`.
4. Com o primário da F1 em `error_500`, quantas chamadas chegam ao provider, quanto tempo isso leva e o que o
   cliente recebe pela borda. Esse número mostra se as tentativas se multiplicam (retry do SDK da aplicação contra o
   retry padrão do gateway) e decide onde os retries ficam até a etapa de resiliência, que fecha a política
   completa de timeout, retry com backoff e fallback.

### Medição antes

A da `v1-coupled`, na tabela de "Ponto de partida" acima (`metrics/results/v1-coupled.csv`). Zona de dor: `config`,
`llm` e `schemas`. Quatro features com Ce = 3 ou 4 (todas dependem de `config` e `llm`), nenhuma abstração
(A = 0,00 em todos os componentes).

### Medição depois

Medida com `python metrics/coupling.py app/helpdesk piloto` sobre `app/helpdesk/` depois do piloto:

| Componente | Ca | Ce | I | A | D |
|---|---|---|---|---|---|
| `classification` | 1 | 2 | 0,67 | 0,00 | 0,33 |
| `config` | 5 | 0 | 0,00 | 0,00 | 1,00 |
| `extraction` | 1 | 3 | 0,75 | 0,00 | 0,25 |
| `gateway` | 1 | 1 | 0,50 | 0,00 | 0,50 |
| `llm` | 3 | 1 | 0,25 | 0,00 | 0,75 |
| `main` | 0 | 6 | 1,00 | 0,00 | 0,00 |
| `ports` | 2 | 0 | 0,00 | 1,00 | 0,00 |
| `report` | 1 | 4 | 0,80 | 0,00 | 0,20 |
| `schemas` | 5 | 0 | 0,00 | 0,00 | 1,00 |
| `suggestion` | 1 | 3 | 0,75 | 0,00 | 0,25 |
| `tickets` | 1 | 1 | 0,50 | 0,00 | 0,50 |

Em relação à `v1-coupled`, a F1 deixou de importar `config` e `llm` e passou a depender da porta `ports` (além de
`schemas`): o Ce de `classification` caiu de 3 para 2, o Ca de `config` de 6 para 5 e o de `llm` de 4 para 3. Nasceram
`ports` (A = 1,00, D = 0,00) e `gateway` (I = 0,50, D = 0,50, só `main` o importa). Continuam na zona de dor `config`,
`llm` e `schemas`: `config` e `llm` ainda atendem F2, F3 e F4, que só migram nas próximas tarefas, e `schemas` é a
exceção declarada (tipos de valor). `tickets` coincide com o alvo só nos números (Ce = 1, Ca = 1): hoje depende de
`config` e é importado por `report`; no alvo depende de `ports` e só `main` o importa. Migra junto com a F3.
`gateway` e `classification` já estão na forma final. `ports` já tem a forma final para `LanguageModel` e ganha
`TicketSource` com a F3. Os três batem com o alvo (o Ca de `ports` é 2 e não 6 porque só `gateway` e `classification`
o usam por enquanto).

## Revisões

**Piloto: o que o plano original previa e o que a medição mostrou**

1. **Retries multiplicados entre a aplicação e o gateway (regra disparada).**
   - Observado: com `gpt-fake-large` em `error_500`, uma única F1 pela borda devolveu `500` em 15,8 s e gerou 9
     chamadas ao provider (a v1 fazia 3 e devolvia `500` em cerca de 1,3 s). Os logs do `gateway` mostram
     `LiteLLM Retried: 2 times, LiteLLM Max Retries: 2` em cada requisição que ele recebeu: o gateway faz 3 tentativas
     por requisição (2 retries padrão) e o SDK `openai` da aplicação (`max_retries=2` padrão) fez 3 requisições ao
     gateway, ou seja 3 x 3 = 9. As duas camadas retentam e os retries se multiplicam.
   - Muda no plano: até a etapa de resiliência (fase 6) os retries ficam só no gateway. O cliente `openai` do
     `gateway.py` passa a `max_retries=0`. A política final de timeout, retry com backoff e fallback continua sendo
     decidida na fase 6, em um lugar só.
   - Depois da mudança, repetida a mesma sonda: `500` em 4,9 s e 3 chamadas ao provider (as 3 tentativas do gateway).
     Antes: 9 chamadas e 15,8 s. Depois: 3 chamadas e 4,9 s.
2. **Métrica dos componentes migrados: sem divergência.** `ports`, `gateway` e `classification` batem com o alvo
   (`ports` com Ca = 2, esperado menor que o final porque só a F1 o usa). Os demais componentes ainda não migraram e
   diferem do alvo por construção; os alvos da fase 5 não mudam.
3. **Comportamento externo: sem diferença.** Suíte de caracterização com 23 passando, sem alteração, antes e depois da
   mudança de `max_retries`; a F1 pela borda devolve o corpo da v1 e aparece em `/admin/calls` como `classify` em
   `gpt-fake-large`.

## Handoff para o agente

**Como o trabalho é entregue.** A refatoração é feita por agentes de IA, em tarefas pequenas e independentes:

- Cada tarefa tem um **brief** próprio: arquivos a tocar, interfaces, restrições globais e o que conferir ao fim.
- O **implementador** é um subagente em Claude Sonnet 5.5. O **revisor** é um subagente independente em Claude
  Opus 5.5, usado na revisão da tarefa, na reanálise após correção e na revisão final da branch. A sessão que
  planeja e arbitra (o controlador) roda em Claude Opus 5.5. O implementador nunca revisa o próprio trabalho.
- Uma rejeição volta ao mesmo implementador para uma rodada de correção, seguida de uma reanálise com escopo
  restrito, em até 5 rodadas.

**Como o resultado é aceito ou rejeitado.** O revisor decide com base em evidência executada, não só na leitura do diff:

- **Suíte de caracterização:** `python -m pytest tests/characterization -q` tem de passar sem alteração. Falha, ou
  arquivo da suíte modificado, rejeita.
- **Métrica:** `python metrics/coupling.py app/helpdesk v2-decoupled` roda sobre `app/helpdesk/` e o CSV gerado é
  comparado com a estrutura-alvo. Componente novo na zona de dor (fora a exceção declarada de `schemas`), ou
  dependência sem motivo de projeto, rejeita. Um import que só existe para mudar o número também rejeita.
- **Critério de pronto:** cada item da tabela acima, pelo comando que o verifica. Nome de modelo físico ou chave de
  provider em `app/`, chave mestra do gateway no ambiente do `app`, ou subida que exige passo manual, rejeita.
- **Fronteiras do projeto:** nada em `provider-fake/`, `edge/`, `data/` ou `tests/characterization/` é alterado.

Achados menores podem ser adiados para a revisão final da fase; achado importante rejeita a tarefa.

**Registro**

| Tarefa | O que foi entregue ao agente | Resultado da revisão | Evidência |
|---|---|---|---|
| Fase 4, Task 1: gateway no compose | Um brief com a configuração do LiteLLM (as quatro capacidades lógicas e seus modelos `large`), o script que cria a chave virtual da aplicação sem passo manual e os serviços `gateway-db`, `gateway` e `gateway-keys`. O Review Focus do plano oferecia um plano B (criar a chave dentro do contêiner `gateway`) caso `docker compose up --wait` não terminasse com 0 por causa do serviço de execução única. Mais uma decisão do controlador: o serviço `app` deixa o `env_file` e recebe só as variáveis que usa, para a chave mestra do gateway não chegar a ele. | O agente viu o `--wait` terminar com 1 e aplicou o plano B; o controlador aceitou, pois o plano o previa. A primeira revisão rejeitou a tarefa, com 1 achado importante: o `--wait` terminou com 1 só porque, nessa tarefa, nenhum serviço dependia do `gateway-keys` (o plano deixava o `app` sem alteração). O revisor reproduziu os dois casos (sem dependente: código 1; `app` dependendo dele com `service_completed_successfully`: código 0), o que mostrou que o desenho aprovado funcionava. O controlador revogou o plano B e passou a dependência `app` → `gateway-keys` para a Task 1. Aprovado depois de 1 rodada de correção; 8 achados menores adiados para a revisão final da fase. | Commits `8592dc0` e `051e613`. `cp .env.example .env && docker compose up -d --build --wait` com código 0 e, em seguida, `docker compose up -d --wait` com código 0 (o `gateway-keys` termina com 0 nas duas: "criada" e depois "já existe"). As quatro capacidades respondem 200 e aparecem em `/admin/calls` no modelo `large` da tabela e com a tarefa certa. Chave inválida e chave ausente recebem 401 sem chamada nova em `/admin/calls`. `docker compose exec app env` sem a chave mestra. Veredito dos juízes: suíte de caracterização 23/23, aceita; métrica não se aplica (`app/` não mudou nesta tarefa). |
| Fase 4, Task 2: `docs/refactoring-plan.md`, versão original | Um brief com as seções do documento, na ordem, e as fontes (o design aprovado e `metrics/results/v1-coupled.csv`), mais a linha da Task 1 desta tabela. | Rejeitado na primeira revisão, com 2 achados importantes: a estratégia "reduzir Ca" no `main`, que já tinha Ca = 0, e o critério de pronto pela métrica sem o comando que o verifica. Aprovado depois de 1 rodada de correção. 11 achados menores adiados (9 da primeira revisão e 2 da reanálise) para a revisão final da fase. | Commits `fb5ccd5` e `6aed14b`. Veredito dos juízes: suíte não se aplica (só documento); as 9 linhas da tabela do ponto de partida conferidas com `metrics/results/v1-coupled.csv`, todas iguais. |
| Fase 4, Task 3: piloto da F1 | Um brief com a porta `LanguageModel`, o adaptador `GatewayLanguageModel`, a F1 recebendo a porta e a composição no `main`; a sonda de falha, a medição e as duas regras de decisão (retries só no gateway se houver mais de 3 chamadas; ajuste dos alvos se um componente divergir). | Rejeitado na primeira revisão, com 1 achado importante: uma frase dava motivo falso para o `tickets` coincidir com o alvo em "Medição depois". Aprovado depois de 1 rodada de correção (`ee08e9b`); 8 achados menores adiados. O revisor recalculou a métrica à mão (11 linhas iguais) e conferiu nos logs do gateway a atribuição dos retries (3 requisições do SDK x 3 tentativas do LiteLLM). | Suíte de caracterização 23/23 antes e depois do ajuste de retries. F1 pela borda: `200` e `/admin/calls` com uma chamada `classify` em `gpt-fake-large`. Sonda com `error_500`: 9 chamadas e `500` em 15,8 s antes de `max_retries=0`, 3 chamadas e `500` em 4,9 s depois. Veredito dos juízes: suíte 23/23 aceita (duas vezes, antes e depois de `max_retries=0`); métrica: `ports`, `gateway` e `classification` iguais aos alvos. |
| Revisão final da fase 4 (branch inteira + critérios de aceite da etapa) | O diff da branch inteira, o plano, o design e o registro do controlador, com os vereditos e os achados menores adiados. | Pronto para integrar com correções: código, compose e as cinco verificações de aceite da etapa passaram, inclusive uma subida em checkout limpo com CRLF (`up --build --wait` com código 0, `/health` 200, suíte 23/23, métrica idêntica à de "Medição depois"). 4 achados importantes, todos neste documento: comandos de `grep` que passavam em falso, erros no registro do handoff, quatro afirmações contrariadas pelo código ou pelos logs e um rótulo de estratégia sem herança a substituir. 1 rodada de correção (esta). Resultado da reanálise: a registrar (preenchido no início da próxima fase). | Veredito dos juízes: suíte 23/23 aceita; métrica idêntica à de "Medição depois". |
