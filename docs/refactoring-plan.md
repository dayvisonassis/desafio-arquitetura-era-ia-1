# Plano de refatoração

Este plano guia a passagem da `v1-coupled` para a `v2-decoupled`: a aplicação deixa de conhecer provider, nome de
modelo físico, formato de API e credencial de provider, e passa a pedir uma **capacidade** por nome lógico a um AI
Gateway (LiteLLM, serviço `gateway` do compose). A refatoração é guiada pela métrica de acoplamento (Main Sequence)
e protegida pela suíte de caracterização, que está congelada desde a tag `v1-coupled`.

Etapas: fases 4 e 5 = gateway, piloto e migração de F2, F3 e F4, até a tag `v2-decoupled` (este documento cobre as
duas); fase 6 = governança e resiliência no gateway.

Todos os números usam a régua fixa do `metrics/coupling.py` (a mesma nas três medições): componente é cada módulo
`.py` de `app/helpdesk/` (exceto `__init__.py`); dependência é um import que resolve para outro componente; Ca é
quantos componentes importam este; Ce é quantos este importa; I = Ce / (Ce + Ca), ou 0 quando Ce + Ca = 0; A = classes
abstratas (`Protocol` ou `ABC`) ÷ total de classes, ou 0 quando o módulo não tem classes; D = |A + I − 1|. Zona de
dor: A < 0,5, I < 0,5 e D ≥ 0,5. Zona de inutilidade, simétrica à de dor: A > 0,5, I > 0,5 e D ≥ 0,5 (o triângulo com
A + I ≥ 1,5 que o gráfico sombreia). Valores com duas casas e vírgula decimal.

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

De onde vem o acoplamento: as quatro features importam `config` e `llm` (`from . import config, llm`), e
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

Na fase 4 (piloto, sem F2, F3 e F4 migradas), o segundo comando já dava só `main.py`; o primeiro ainda mostrava
`gateway.py` e `llm.py`, e os dois últimos ainda achavam `config.py` (nomes de modelo e chaves). Na fase 5, com
`config` e `llm` removidos, os quatro comandos dão o esperado: o primeiro só `app/helpdesk/gateway.py`, o segundo só
`app/helpdesk/main.py`, e os dois últimos vazios.

A métrica é o juiz do desenho; a suíte é o juiz do comportamento. Um não substitui o outro: estrutura boa que muda o
comportamento externo é rejeitada, e comportamento preservado com componente na zona de dor também.

## Piloto

**Escopo: a F1 (classificação).** É a feature mais simples e exercita sozinha a porta `LanguageModel`, o adaptador
do gateway e a composição em `main`. As outras três features continuam chamando o provider direto durante o piloto,
de modo que o piloto isola o efeito da mudança antes de escalar para F2, F3 (com a porta `TicketSource`) e F4.

**O que o piloto observa**

1. A métrica depois do piloto, comparada com a da `v1-coupled`.
2. A suíte de caracterização inteira passando (23 testes, sem alteração).
3. Pelo `/admin/calls`, que a F1 chega ao `large` certo. O `/admin/calls` registra provider, modelo e tarefa, não o
   nome lógico: a chamada da F1 deve aparecer como tarefa `classify` no modelo `large` que o gateway mapeia para
   `helpdesk-classify`.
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

## Resultado da v2-decoupled

Medida com `python metrics/coupling.py app/helpdesk v2-decoupled` (`metrics/results/v2-decoupled.csv` e
`metrics/results/v2-decoupled.svg`), com as quatro features atrás do gateway:

| Componente | Ca | Ce | I | A | D |
|---|---|---|---|---|---|
| `classification` | 1 | 2 | 0,67 | 0,00 | 0,33 |
| `extraction` | 1 | 2 | 0,67 | 0,00 | 0,33 |
| `gateway` | 1 | 1 | 0,50 | 0,00 | 0,50 |
| `main` | 0 | 7 | 1,00 | 0,00 | 0,00 |
| `ports` | 6 | 0 | 0,00 | 1,00 | 0,00 |
| `report` | 1 | 2 | 0,67 | 0,00 | 0,33 |
| `schemas` | 5 | 0 | 0,00 | 0,00 | 1,00 |
| `suggestion` | 1 | 2 | 0,67 | 0,00 | 0,33 |
| `tickets` | 1 | 1 | 0,50 | 0,00 | 0,50 |

Os nove componentes têm os valores da tabela de "Componentes-alvo e estratégia".

**Comparação com a `v1-coupled`.** Na `v1-coupled` estavam na zona de dor `config` (D = 1,00), `llm` (D = 0,80) e
`schemas` (D = 1,00). `config` e `llm` deixaram de existir: a configuração passou a ser lida em `main` e entregue a quem
precisa, e o `gateway` substituiu `llm` atrás da porta `LanguageModel`, de modo que nenhuma feature importa mais um
módulo concreto de configuração ou de provider. Ficou só `schemas` (A = 0,00, I = 0,00, D = 1,00), a exceção declarada:
tipos de valor do domínio, concretos e sem dependências por natureza. Nenhum outro componente satisfaz A < 0,5,
I < 0,5 e D ≥ 0,5: `gateway` e `tickets` têm D = 0,50, mas com I = 0,50.

O D das features sobe: `classification`, `extraction` e `suggestion` de 0,25 e `report` de 0,20 para 0,33. A subida
vem de o Ce ter caído para 2 (de 3 ou 4) enquanto o Ca continua 1: o I baixa de 0,75 ou 0,80 para 0,67 e, com
A = 0,00, a feature se afasta da Main Sequence. Isso não é regressão: as duas dependências que restaram (`ports` e
`schemas`) são as que o desenho pede, e as features continuam fora da zona de dor (I = 0,67, acima de 0,5) e da zona de
inutilidade (A = 0,00).

**Critério de pronto, verificado nesta fase:**

| Critério | Resultado observado |
|---|---|
| A suíte de caracterização passa sem alteração | `python -m pytest tests/characterization -q`: 23 passed. `git diff v1-coupled -- tests/characterization/`: vazio. |
| Nenhum componente na zona de dor, exceto `schemas` | A tabela acima: só `schemas` tem A < 0,5, I < 0,5 e D ≥ 0,5. |
| Só `gateway` importa o SDK `openai`; nenhuma feature importa `gateway`; só `main` depende dele | `grep` de SDK: só `app/helpdesk/gateway.py` (`from openai import OpenAI`). `grep` de `gateway`: só `app/helpdesk/main.py` (`from .gateway import GatewayLanguageModel`). |
| A aplicação não conhece nome de modelo físico nem chave de provider | Os dois `grep` de nome e de chave em `app/`: vazios. |
| O ambiente do serviço `app` não tem as chaves dos providers | `docker compose exec app env` mostra, de aplicação, só `HELPDESK_GATEWAY_KEY` e `HELPDESK_GATEWAY_URL`. O serviço `app` em `docker compose config` tem só essas duas variáveis, sem `env_file`, e monta só `data` somente leitura. |
| Cada tarefa chega ao `large` da capacidade | `/admin/calls?last=100` logo depois da suíte (17 chamadas, todas `200`): `classify` 7 e `extract` 6, só em `gpt-fake-large`; `suggest` 1 e `topics` 3, só em `claude-fake-large`. |
| A subida é um comando só | Num checkout limpo de `a779571`: `cp .env.example .env`, `docker compose build --no-cache app` e `docker compose up -d --build --wait` com código 0 (40 s); `/health` 200; suíte 23/23; um segundo `docker compose up -d --wait` também com código 0 (o `gateway-keys` registra «já existe»). |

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

**Fase 5: medição da v2-decoupled sem divergência.** As nove linhas de `metrics/results/v2-decoupled.csv` bateram com
a tabela-alvo, sem revisão nova do plano: os alvos da fase 5 ficaram como estavam. Os quatro `grep` do critério de
pronto deram o esperado.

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
| Fase 4, Task 3: piloto da F1 | Um brief com a porta `LanguageModel`, o adaptador `GatewayLanguageModel`, a F1 recebendo a porta e a composição no `main`; a sonda de falha, a medição e as duas regras de decisão (retries só no gateway se houver mais de 3 chamadas; ajuste dos alvos se um componente divergir). | Rejeitado na primeira revisão, com 1 achado importante: uma frase dava motivo falso para o `tickets` coincidir com o alvo em "Medição depois". Aprovado depois de 1 rodada de correção (`ee08e9b`); 8 achados menores adiados. O revisor recalculou a métrica à mão (11 linhas iguais) e conferiu nos logs do gateway a atribuição dos retries (3 requisições do SDK x 3 tentativas do LiteLLM). | Commits `fbb0d60` e `ee08e9b`. Suíte de caracterização 23/23 antes e depois do ajuste de retries. F1 pela borda: `200` e `/admin/calls` com uma chamada `classify` em `gpt-fake-large`. Sonda com `error_500`: 9 chamadas e `500` em 15,8 s antes de `max_retries=0`, 3 chamadas e `500` em 4,9 s depois. Veredito dos juízes: suíte 23/23 aceita (duas vezes, antes e depois de `max_retries=0`); métrica: `ports`, `gateway` e `classification` batem com o alvo (o Ca de `ports` à parte). |
| Revisão final da fase 4 (branch inteira + critérios de aceite da etapa) | O diff da branch inteira, o plano, o design e o registro do controlador, com os vereditos e os achados menores adiados. | Pronto para integrar com correções: código, compose e as cinco verificações de aceite da etapa passaram, inclusive uma subida em checkout limpo com CRLF (`up --build --wait` com código 0, `/health` 200, suíte 23/23, métrica idêntica à de "Medição depois"). 4 achados importantes, todos neste documento: comandos de `grep` que passavam em falso, erros no registro do handoff, quatro afirmações contrariadas pelo código ou pelos logs e um rótulo de estratégia sem herança a substituir. 1 rodada de correção (`92be25c`). Reanálise: todos os achados corrigidos (`92be25c`); ela encontrou 1 frase truncada nova (a origem do acoplamento, no ponto de partida), corrigida em `f26ae56` antes do merge. | Veredito dos juízes: suíte 23/23 aceita; métrica idêntica à de "Medição depois". |
| Fase 5, Task 1: F2 e F4 atrás do gateway | Um brief com as capacidades `helpdesk-suggest` e `helpdesk-extract`, as assinaturas com `language_model: LanguageModel`, a F1 do piloto como padrão e as restrições (mensagem `TASK: <tarefa>\n<texto>`, `max_tokens=2000`, regras de import). | Aprovado na primeira revisão, sem achado importante; 2 achados menores adiados (o comentário do `gateway.py` não diz que as tentativas são o padrão do LiteLLM; código morto em `config.py` e `llm.py` até a tarefa seguinte, que os apaga). | Commit `fb13095`. Suíte 23/23; F2 e F4 pela borda com os corpos da v1; `/admin/calls` com `suggest` em `claude-fake-large` e `extract` em `gpt-fake-large`; o revisor conferiu a paridade de erros com a v1 (o mesmo `502` para número de pedido fora do formato `#` + 6 dígitos; JSON inválido do modelo continua em `500`). Veredito dos juízes: suíte 23/23 aceita; métrica conferida na tarefa seguinte. |
| Fase 5, Task 2: F3 atrás do gateway com a porta `TicketSource`; saem `config` e `llm` | Um brief com a porta `TicketSource`, o adaptador `JsonlTicketSource` (só guarda o caminho; lê o arquivo a cada pedido, sem cache), o `report` com `TICKETS_PER_CALL = 150` e o CSV esperado da medição. | Aprovado na primeira revisão, sem achado importante; 3 achados menores adiados (um no relatório do agente, um no README da entrega, o `anthropic` ainda no `requirements.txt` até a tarefa seguinte). | Commit `2fc9cc4`. Suíte 23/23; F3 de um dia pela borda com o corpo esperado e chamadas `topics` em `claude-fake-large`; medição de rascunho idêntica ao alvo, recontada à mão pelo revisor; o revisor conferiu que o código no contêiner era o do commit. Veredito dos juízes: suíte 23/23 aceita; métrica igual ao alvo (só `schemas` na zona de dor). |
| Fase 5, Task 3: só o gateway no ambiente do `app`; dependências fixadas | Um brief com o `app/requirements.txt` final (sai o `anthropic`; `pydantic==2.14.4` e `pydantic-core==2.50.5` fixados) e o serviço `app` só com `HELPDESK_GATEWAY_URL` e `HELPDESK_GATEWAY_KEY`, esperando o `gateway-keys`. | Aprovado na primeira revisão, sem achado importante; 1 achado menor adiado (linha de coautoria dos commits). | Commit `fa7a451`. `docker compose build --no-cache app` com `pydantic==2.14.4` e `pydantic_core==2.50.5` e sem `anthropic`; suíte 23/23; `/health` 200; `docker compose exec app env` e `docker compose config` sem chaves de provider, sem `env_file` e sem arquivo montado com elas; o `grep` de chaves em `app/` vazio. Veredito dos juízes: suíte 23/23 aceita; métrica não se aplica (`app/helpdesk/` não mudou). |
| Fase 5, Task 4: rótulos do gráfico e SVG da v1 regenerado | Um brief com dois testes escritos primeiro (níveis vizinhos de rótulo não colidem; o texto "Main Sequence" não cobre ponto nem rótulo), as posições candidatas do texto sobre a linha e a regeneração do SVG da v1 sem mudar o CSV. | Rejeitado na primeira revisão, com 2 achados importantes: as posições de reserva do texto caíam fora da Main Sequence (I = A em vez de A = 1 − I), e a metade do teste sobre os rótulos passava mesmo sem a correção (o cenário do plano não tinha rótulo perto do texto). Aprovado depois de 1 rodada de correção (`08b5429`), com o teste falhando sem cada uma das correções; 4 achados menores adiados. | Commits `f431e45` e `08b5429`. Testes da métrica 28/28 (2 testes novos, vermelhos antes da correção); `metrics/results/v1-coupled.csv` idêntico byte a byte (o revisor regenerou a v1 a partir do código da tag e comparou CSV e SVG); o SVG da v1 mudou uma linha (um rótulo desceu um nível: deixou de pular o nível vizinho). Veredito dos juízes: testes da métrica aceitos; suíte de caracterização não se aplica (`app/` não mudou). |
| Fase 5, Task 5: medição `v2-decoupled` e registro | Um brief com a medição de `app/helpdesk/` como `v2-decoupled`, a conferência de todo o critério de pronto e as mudanças deste documento (seção "Resultado da v2-decoupled", revisões, handoff). | Aprovado na primeira revisão, sem achado importante; 5 achados menores de redação, corrigidos na rodada da revisão final da fase. | Medição `metrics/results/v2-decoupled.csv` com as nove linhas iguais ao alvo; os quatro `grep` com o resultado esperado; diff da suíte contra `v1-coupled` vazio; suíte 23/23; `/admin/calls` da suíte com `classify` e `extract` só em `gpt-fake-large` e `suggest` e `topics` só em `claude-fake-large`. Veredito dos juízes: suíte 23/23 aceita; métrica igual ao alvo (só `schemas` na zona de dor); o revisor reproduziu o CSV e recontou a métrica à mão. |
| Revisão final da fase 5 (branch inteira + critérios de aceite da `v2-decoupled`) | O diff da branch inteira, o plano, o design e o registro do controlador, com os vereditos e os achados menores adiados. | Pronto para integrar e marcar a tag com correções: os nove itens de aceite da `v2-decoupled` passaram, inclusive uma subida em checkout limpo com a imagem do `app` construída sem cache (`up --build --wait` com código 0, `/health` 200, suíte 23/23, cada tarefa no `large` da sua capacidade em `/admin/calls`), a métrica reproduzida byte a byte (v1 e v2) e uma sonda com `error_500` na F2 (o cliente recebe `500`, com 3 tentativas do gateway). 1 achado importante (o critério «a subida é um comando só» sem evidência neste documento) e 4 achados menores de fato no registro, todos neste documento; 1 rodada de correção. Reanálise: todos os achados corrigidos (`c3bd13f`), sem quebra nova importante. | Veredito dos juízes: suíte 23/23 aceita; métrica igual ao alvo, reproduzida byte a byte. |
