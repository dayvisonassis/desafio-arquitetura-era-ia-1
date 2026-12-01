# Helpdesk com IA: da integração frágil à arquitetura resiliente

Entrega do desafio [devfullcycle/desafio-arquitetura-era-ia-1](https://github.com/devfullcycle/desafio-arquitetura-era-ia-1).
O enunciado completo está no repositório base.

## Visão geral

Um helpdesk com IA com quatro features: classificar o ticket (F1), sugerir uma resposta (F2), montar o relatório de temas (F3) e extrair os dados do pedido (F4). A aplicação (`app/helpdesk/`, Python 3.12 e FastAPI) não fala com nenhum provider: toda chamada a modelo passa por um gateway LiteLLM self-hosted (serviço `gateway`), que conhece os dois providers simulados e as chaves deles. A aplicação só usa quatro nomes lógicos (`helpdesk-classify`, `helpdesk-suggest`, `helpdesk-topics`, `helpdesk-extract`) e uma chave do próprio gateway, com orçamento e limite de requisições. Cada feature usa o modo que o contrato dela pede: F1 e F4 síncronas (cerca de 1,1 s), F2 em streaming (o primeiro trecho em cerca de 1 s, o texto completo em cerca de 16 s) e F3 assíncrona (`202` na hora, status consultado até o relatório ficar pronto). O componente de `app/` que chama o gateway é `app/helpdesk/gateway.py`, e só o ponto de composição (`app/helpdesk/main.py`) o importa. Cada decisão tem um ADR (ver "Mapa de decisões").

Quando um provider cai, o gateway tenta de novo uma vez (erro `500`, `503` ou `429`), passa para o `large` equivalente do outro provider e, onde a política aceita uma resposta pior, para o `mini`. Com a queda de um provider, as quatro features seguem respondendo. Sem nenhum `large` disponível, a F1, a F2 e a F3 respondem pelo `mini`; a F4 (um campo errado gera uma troca errada) não usa modelo fraco e falha de forma explícita, com `503`. Se a chave da aplicação atinge o orçamento ou o limite de requisições, o gateway recusa antes de chamar o provider, e cada feature devolve esse limite à sua maneira (ver "Tabela de fallback"). Nenhuma requisição termina em `504` da borda, nem nos cenários de falha.

## Diagnóstico da v1

Diagnóstico da aplicação recebida, feito antes de qualquer mudança em `app/`. As linhas citadas são as do
código recebido, preservado na tag `v1-coupled`, idêntico ao repositório base.

**Para reproduzir.** Os comandos das quatro dores só reproduzem as observações num checkout da `v1-coupled`,
rodando o compose dela: na `main`, a aplicação chama o gateway e as dores não existem. Pare antes a stack da
`main` (`docker compose down`), por causa das portas, e suba a da tag:

```bash
git worktree add ../v1 v1-coupled
cd ../v1
cp .env.example .env   # o .env não é versionado
docker compose up -d --build --wait
```

Os comandos das dores rodam nesse checkout. Ao terminar, volte à raiz e suba a `main` de novo:

```bash
docker compose down -v   # ainda em ../v1
cd -                     # volta à raiz do repositório
git worktree remove --force ../v1
docker compose up -d --build --wait
```

As linhas de `app/` citadas abaixo são as da tag, não as da `main`.

**Como foi medido.** Ambiente subido com `cp .env.example .env && docker compose up -d --build --wait`.
Toda requisição passou pela borda (`localhost:8000`), com o tempo medido por
`curl -w '%{http_code} %{time_starttransfer} %{time_total}'`. O provider foi zerado com
`POST localhost:8090/admin/reset` antes de cada cenário. Horários em UTC, como o `/admin/calls` registra.

**Ponto de partida, com o provider normal:**

| Feature | Status | Tempo total | Chamadas no provider (`/admin/calls`) |
|---|---|---|---|
| F1 classificação | 200 | 1,1 s | 1 × `gpt-fake-large`, 11 tokens de saída |
| F4 extração | 200 | 1,1 s | 1 × `gpt-fake-large`, 11 tokens de saída |
| F2 sugestão | 200 | 16,0 s | 1 × `claude-fake-large`, 606 tokens de saída |
| F3 relatório de 1 dia (137 tickets) | 200 | 9,9 s | 1 × `claude-fake-large` |

Entrada inválida (texto vazio, `ticket_id` ausente, data que não é data, início depois do fim) volta `422`
sem chegar ao provider.

**Três fatos valem para as quatro dores:**

- A borda encerra a requisição com `504` quando a aplicação passa 30 s sem enviar nenhum byte
  (`edge/nginx.conf:21`, `proxy_read_timeout 30s`).
- Os SDKs instalados (`openai` 3.19.0 e `anthropic` 1.8.0) esperam até **600 s** pela leitura e fazem
  **2 retries**, até 3 tentativas. Medido no container com
  `docker compose exec app python -c "import openai, anthropic; print(openai.DEFAULT_TIMEOUT, openai.DEFAULT_MAX_RETRIES, anthropic.DEFAULT_TIMEOUT, anthropic.DEFAULT_MAX_RETRIES)"`.
  Os clientes de `app/helpdesk/llm.py:8-9` não mudam nenhum dos dois.
- Uma requisição abandonada pela borda não deixa linha no log do app, porque o uvicorn só registra quando
  responde. O trabalho feito depois do `504` só aparece no `/admin/calls`.

### Dor 1: o relatório do mês não chega

```bash
curl -s -X POST localhost:8090/admin/reset
curl -s -X POST localhost:8000/reports/topics -H "Content-Type: application/json" \
  -d '{"start": "2026-08-01", "end": "2026-08-31"}' \
  -w '\nHTTP %{http_code} em %{time_total}s\n'
# nos minutos seguintes, repetir:
curl -s "localhost:8090/admin/calls?last=50"
```

**Observado:**

- A borda devolveu **`504 Gateway Time-out` em 30,04 s**. O cliente não recebeu relatório.
- A aplicação continuou. Quando o `504` saiu, tinha feito 4 chamadas `topics`. Depois dele fez as outras 30,
  até completar **34 chamadas** (5.000 tickets ÷ 150 por lote), uma depois da outra, todas
  `claude-fake-large` com status 200, de 14:21:57 a 14:27:29: **5 min 31 s**, cerca de 9,8 s por chamada.
- Consumo: **222.114 tokens de entrada e 12.162 de saída, cerca de US$ 0,85** pelos preços do provider
  (US$ 3 por milhão de tokens de entrada e US$ 15 por milhão de saída), por um relatório que ninguém
  recebeu.

**Causa no código:**

- `app/helpdesk/main.py:30-32`: a rota é síncrona. O resultado só sai quando o relatório inteiro termina, e
  nenhum byte é enviado antes.
- `app/helpdesk/report.py:15-18`: os 34 lotes são chamados em sequência (`config.py:18`,
  `TICKETS_PER_CALL = 150`). A 9,8 s cada, o relatório leva cerca de 5,5 min, onze vezes os 30 s da borda.
- Nada interrompe o laço quando o cliente desiste: a rota roda numa thread que não observa a desconexão.

### Dor 2: a sugestão deixa o atendente olhando para uma tela parada

```bash
curl -s -X POST localhost:8090/admin/reset
curl -sN -X POST localhost:8000/tickets/reply-suggestion -H "Content-Type: application/json" \
  -d '{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}' \
  -w '\nHTTP %{http_code} | primeiro byte %{time_starttransfer}s | total %{time_total}s\n'
curl -s "localhost:8090/admin/calls?last=1"
```

No Git Bash do Windows, o acento na linha de comando chega corrompido e a resposta é `400`: grave o corpo num arquivo
UTF-8 e use `--data-binary @arquivo`.

**Observado:**

- `200`, com **primeiro byte em 15,97 s e total em 15,97 s**. Nada aparece na tela antes de a resposta
  inteira estar pronta.
- `/admin/calls`: 1 chamada `claude-fake-large`, `stream=false`, 606 tokens de saída, 15.951 ms. São 0,8 s
  até o primeiro token mais 606 tokens a 40 tokens/s.

**Causa no código:**

- `app/helpdesk/llm.py:20-26`: `messages.create` é chamado sem `stream=True`. O SDK espera a geração
  inteira e devolve só `content[0].text`.
- `app/helpdesk/suggestion.py:5-7` e `app/helpdesk/main.py:20-22`: a rota devolve um JSON único com o
  texto completo. Uma saída longa a 40 tokens/s vira 16 s de tela parada.

### Dor 3: com um provider fora do ar ou travado, parte do helpdesk para

**3a. Anthropic fora do ar (`error_500`):**

```bash
curl -s -X POST localhost:8090/admin/reset
curl -s -X POST localhost:8090/admin/failures -H "Content-Type: application/json" \
  -d '{"provider": "anthropic", "mode": "error_500"}'
TICKET='{"ticket_id": "TK-00042", "text": "Meu pedido #481516 ainda nao chegou, entrega atrasada, urgente"}'
W='\nHTTP %{http_code} em %{time_total}s\n'
curl -s -X POST localhost:8000/tickets/reply-suggestion -H "Content-Type: application/json" -d "$TICKET" -w "$W"
curl -s -X POST localhost:8000/reports/topics -H "Content-Type: application/json" -d '{"start": "2026-08-01", "end": "2026-08-01"}' -w "$W"
curl -s -X POST localhost:8000/tickets/classification -H "Content-Type: application/json" -d "$TICKET" -w "$W"
curl -s -X POST localhost:8000/tickets/extraction -H "Content-Type: application/json" -d "$TICKET" -w "$W"
curl -s "localhost:8090/admin/calls?last=20"
```

| Feature | Provider | Resposta | Tempo | Chamadas no provider |
|---|---|---|---|---|
| F2 sugestão | anthropic | `500 Internal Server Error` (texto puro) | 1,3 s | 3 × `claude-fake-large`, todas 500 |
| F3 relatório de 1 dia | anthropic | `500 Internal Server Error` (texto puro) | 1,4 s | 3 × `claude-fake-large`, todas 500 |
| F1 classificação | openai | 200 | 1,1 s | 1 × `gpt-fake-large` |
| F4 extração | openai | 200 | 1,1 s | 1 × `gpt-fake-large` |

O log do app mostra `anthropic.InternalServerError` sem tratamento, levantada a partir de `llm.py:21`.

**3b. OpenAI travada (`timeout`: o provider segura a conexão por 300 s sem enviar byte):**

```bash
curl -s -X POST localhost:8090/admin/reset
curl -s -X POST localhost:8090/admin/failures -H "Content-Type: application/json" \
  -d '{"provider": "openai", "mode": "timeout"}'
TICKET='{"ticket_id": "TK-00042", "text": "Meu pedido #481516 ainda nao chegou, entrega atrasada, urgente"}'
W='\nHTTP %{http_code} em %{time_total}s\n'
curl -s -X POST localhost:8000/tickets/classification -H "Content-Type: application/json" -d "$TICKET" -w "$W"
curl -s -X POST localhost:8000/tickets/reply-suggestion -H "Content-Type: application/json" -d "$TICKET" -w "$W"
curl -s "localhost:8090/admin/calls?last=20"
```

| Feature | Provider | Resposta | Tempo | Chamadas no provider |
|---|---|---|---|---|
| F1 classificação | openai | `504` da borda | 30,04 s | 1 × `gpt-fake-large` presa (`duration_ms: null`) |
| F2 sugestão | anthropic | 200 | 16,0 s | 1 × `claude-fake-large` |

O provider voltou ao normal às 14:29:03. A chamada da F1 ficou presa 300.000 ms e recebeu `504` do provider
às 14:32:56. O SDK tentou de novo sozinho, e a segunda tentativa respondeu 200 em 1.075 ms: 4 min 30 s
depois de o cliente receber o `504` da borda. Nenhuma linha no log do app. Com o provider ainda travado,
pelos padrões do SDK, seriam até 3 tentativas de 300 s cada.

**Causa no código:**

- `app/helpdesk/config.py:9-13`: cada feature está presa a um modelo de um único provider (F1 e F4 na
  OpenAI, F2 e F3 na Anthropic). Com um cliente por provider (`llm.py:8-9`) e nenhum destino alternativo,
  a queda de um provider derruba metade das features.
- `app/helpdesk/llm.py:8-9`: os clientes não definem `timeout` nem `max_retries`, então valem os 600 s e
  os 2 retries do SDK. Com `error_500`, são 3 tentativas e a exceção sobe sem tratamento
  (`llm.py:21` → `main.py:22`) como um 500 genérico. Com `timeout`, a thread fica esperando o provider
  enquanto a borda já devolveu `504` aos 30 s.

### Dor 4: trocar o modelo de uma feature exige mudar código e reconstruir a aplicação

```bash
curl -s -X POST localhost:8090/admin/reset
grep -n "_MODEL" app/helpdesk/config.py
docker compose exec -T app env </dev/null | grep -i model        # nenhuma variável de modelo
# f1: F1 pela borda e o modelo da última chamada
TICKET='{"ticket_id": "TK-00042", "text": "Meu pedido #481516 ainda nao chegou, entrega atrasada, urgente"}'
f1() {
  curl -s -X POST localhost:8000/tickets/classification -H "Content-Type: application/json" -d "$TICKET" -w '\n'
  curl -s "localhost:8090/admin/calls?last=1" | grep -o '"model":"[^"]*"'
}
f1                                        # antes
# 1. troca no código
sed -i 's/^CLASSIFICATION_MODEL = "gpt-fake-large"/CLASSIFICATION_MODEL = "gpt-fake-mini"/' app/helpdesk/config.py
# 2. só reiniciar o container (o segundo comando apenas espera ele ficar saudável)
docker compose restart app && docker compose up -d --wait app
f1                                        # a troca não teve efeito
# 3. reconstruir a imagem e recriar o container
docker compose up -d --build --wait app
f1                                        # agora o modelo novo
# desfazer
git checkout -- app/helpdesk/config.py && docker compose up -d --build --wait app
f1                                        # o modelo original
```

| Passo | Modelo da F1 no `/admin/calls` |
|---|---|
| Antes | `gpt-fake-large` |
| `config.py` alterado + restart do app (4 s) | `gpt-fake-large`: a troca não teve efeito |
| Build da imagem + recriação do container (7 s) | `gpt-fake-mini` |
| Arquivo restaurado + novo build | `gpt-fake-large`, e `git diff a1aedd7 -- app/` vazio |

**Causa no código:**

- `app/helpdesk/config.py:10-13`: os nomes físicos dos modelos estão no código, e o app não lê modelo de
  nenhuma variável de ambiente.
- `app/Dockerfile:6`: `COPY helpdesk ./helpdesk` grava o código na imagem. Trocar o modelo é um deploy da
  aplicação: mudar o arquivo, reconstruir a imagem e recriar o container.
- As credenciais e as URLs dos providers também moram na aplicação (`config.py:3-7`), que recebe as chaves
  `FAKE_OPENAI_KEY` e `FAKE_ANTHROPIC_KEY` pelo `env_file` do `compose.yaml`.

## Como rodar

```bash
cp .env.example .env
docker compose up -d --build --wait
curl -s localhost:8000/health
```

O gasto da chave da aplicação fica no volume `gateway-db-data` (banco do gateway) e sobrevive a `docker compose down` e `up`, junto com a janela do teto mensal. `docker compose down -v` apaga o volume e zera gasto e chaves. É preciso quando o teto é atingido em desenvolvimento e depois de trocar uma chave no `.env`: o gateway exige alias único por chave, e o serviço `gateway-keys` falha (`HTTP 400 Key with alias ... already exists`) se o volume antigo guarda a chave anterior.

Nos comandos deste README, `python` é o Python 3.12 ou mais novo (`python3`, se o sistema não tiver `python`). Os comandos são para um shell POSIX.

### Arquivos e serviços do projeto

Além de `provider-fake/`, `edge/` e `data/` (da base, sem alteração), a entrega tem:

| Caminho | O que é |
|---|---|
| `app/` | a aplicação (serviço `app`); `app/helpdesk/gateway.py` é o único componente que chama o gateway |
| `gateway/` | configuração do gateway (`config.yaml`) e o script que cria as chaves (`create_keys.py`) |
| serviço `gateway` | LiteLLM Proxy na frente dos providers (ADR 0002) |
| serviço `gateway-db` | Postgres do gateway, com o volume nomeado `gateway-db-data` (ADR 0008) |
| serviço `gateway-keys` | execução única: cria as chaves da aplicação e de demonstração a cada `up` (ADR 0009) |
| `tests/characterization/` | suíte de caracterização |
| `tests/resilience/` | testes de resiliência, governança e dos modos de execução |
| `tests/metrics/` | testes do script de métrica |
| `metrics/` | o script `coupling.py`, e `metrics/results/` com CSV e gráfico das três medições |
| `tools/compare_models.py` | compara `large` e `mini` nas quatro tarefas (evidência do ADR 0005) |
| `docs/adr/`, `docs/refactoring-plan.md` | decisões e plano de refatoração |

O `tools/compare_models.py` chama o provider simulado direto (`localhost:8090`), com as chaves `FAKE_*` do ambiente ou do `.env`, e leva cerca de 4 minutos:

```bash
curl -s -o /dev/null -X POST localhost:8090/admin/reset && python tools/compare_models.py
```

### Testes de caracterização

Exigem Python 3.12+ e o compose no ar (passo acima). Recomendamos rodar dentro de um ambiente virtual:
`python -m venv .venv && source .venv/bin/activate` (no Windows, `.venv\Scripts\activate`). Na raiz do repositório:

```bash
python -m pip install -r tests/requirements.txt && python -m pytest tests/characterization -q
```

A suíte começa chamando `POST /admin/reset` no provedor. Isso volta os modos de falha ao normal e apaga o registro de `/admin/calls`. A execução leva cerca de 1 minuto (23 testes).

Na `main`, a suíte segue o contrato novo da F2 (stream SSE) e da F3 (assíncrona). A versão congelada, a do comportamento síncrono da aplicação recebida, vive nas tags `v1-coupled` e `v2-decoupled`, e `git diff v1-coupled v2-decoupled -- tests/characterization/` não mostra diferença. Os testes de F1, F4 e `/health` são os mesmos nas três versões.

Variáveis de ambiente opcionais:

- `HELPDESK_URL`: endereço da borda (padrão `http://localhost:8000`).
- `PROVIDER_URL`: endereço do provedor simulado, usado só para `POST /admin/reset` (padrão `http://localhost:8090`).

### Testes de resiliência

Exigem o compose no ar e as dependências de `tests/requirements.txt`. Na raiz do repositório:

```bash
python -m pytest tests/resilience -q -m "not slow"
```

A rodada rápida tem 51 testes e leva cerca de 10 minutos (medido: 9 min 50 s). Ela está em cinco arquivos:

| Arquivo | O que cobre | Duração medida |
|---|---|---|
| `test_gateway_chain.py` | a cadeia de destinos no gateway, chamado direto em `localhost:4000` | ~104 s |
| `test_governance.py` | orçamento e limite de requisições das chaves | ~1,5 s |
| `test_edge_fallback.py` | a tabela de fallback pela borda (tentativas, `503`/`429`, tempos com provider travado e limite de uso) | ~117 s |
| `test_f2_streaming.py` | F2 em stream: primeiro trecho, eventos `end` e `error`, falha no meio, antes do primeiro trecho e limite de uso | ~106 s |
| `test_f3_async.py` | F3 assíncrona: `202`, status, `303`, `404`, falha com motivo, fila e um relatório por vez | ~236 s |

O teste do mês inteiro (`test_zz_month_report.py`: 5000 tickets, 34 chamadas `topics` por `/admin/calls`) leva cerca de 5,6 min e está marcado `slow`. `-m "not slow"` o pula; `-m slow` roda só ele; sem `-m`, a suíte inteira passa de 15 minutos:

```bash
python -m pytest tests/resilience -q -m slow
```

Os testes da cadeia e da governança chamam o gateway direto, em `localhost:4000`; os de borda chamam a aplicação por `localhost:8000`. A maioria coloca um provider em modo de falha (`error_500`, `error_429`, `timeout`, `slow`, `midstream_error`) por `POST /admin/failures`, e alguns não definem nenhum modo de falha. Onde o teste confere tentativas, o que cada destino recebeu vem de `/admin/calls`. Ao fim de cada teste, mesmo que ele falhe, o provider volta ao modo normal (`POST /admin/reset`), e nenhum teste deixa relatório em andamento. Precisa da CLI `docker` no PATH (vários testes rodam uma sonda dentro do contêiner `app`, sem passar por `localhost:8000`: `test_edge_fallback.py`, `test_f2_streaming.py` e `test_f3_async.py`) e da porta 4000 publicada. Rode as suítes sem relatório em andamento: há um só trabalhador, e um relatório do mês na fila ou rodando deixa os testes da F3 em `pending` (o prazo de 120 s estoura) e quebra as listas exatas de `/admin/calls`. Se houver dúvida, rode `docker compose restart app` antes.

### Métrica de acoplamento

O script mede o acoplamento entre os componentes de `app/helpdesk` e gera um CSV e um gráfico SVG (Main Sequence, abstração × instabilidade). Usa só a biblioteca padrão do Python, sem instalar nada. Como o script lê o código com o `ast` do próprio Python, use o Python 3.12+, a mesma versão da aplicação. Na raiz do repositório, para medir a versão atual:

```bash
python metrics/coupling.py app/helpdesk main
```

Para medir uma tag, use um checkout separado. Assim o diretório de trabalho não muda de versão. Exemplo com `v1-coupled`:

```bash
git worktree add ../v1-coupled-checkout v1-coupled
python metrics/coupling.py ../v1-coupled-checkout/app/helpdesk v1-coupled
git worktree remove ../v1-coupled-checkout
```

Os resultados ficam em `metrics/results/<nome>.csv` e `metrics/results/<nome>.svg`.

Para conferir que a medição reproduz a versionada, rode os comandos da tag e depois `git status --short metrics/results/`: se não mostrar nenhuma mudança, o resultado é idêntico ao do repositório. O `.gitattributes` mantém esses arquivos com final de linha LF, também no Windows.

Os testes do script usam o `pytest` de `tests/requirements.txt`:

```bash
python -m pytest tests/metrics -q
```

## Métrica

A mesma régua e o mesmo script (`metrics/coupling.py`) mediram `app/helpdesk/` nas três versões. Cada módulo `.py` é um componente; Ca é quantos componentes o importam, Ce é quantos ele importa, I = Ce / (Ce + Ca), A é a fração de classes abstratas (as que herdam direto de `Protocol` ou `ABC`) e D = |A + I − 1|. A **zona de dor** é A < 0,5, I < 0,5 e D ≥ 0,5: o componente concreto do qual muita gente depende. A **zona de inutilidade** é A > 0,5, I > 0,5 e D ≥ 0,5: o componente abstrato que ninguém usa. Em cada gráfico (abstração × instabilidade) a Main Sequence é a reta A + I = 1, e as duas zonas aparecem sombreadas. Os valores abaixo vêm só dos três CSVs versionados em `metrics/results/`.

| Medição | CSV | Gráfico |
|---|---|---|
| `v1-coupled` | `metrics/results/v1-coupled.csv` | ![A × I da v1-coupled](metrics/results/v1-coupled.svg) |
| `v2-decoupled` | `metrics/results/v2-decoupled.csv` | ![A × I da v2-decoupled](metrics/results/v2-decoupled.svg) |
| `main` | `metrics/results/main.csv` | ![A × I da main](metrics/results/main.svg) |

**`v1-coupled` (9 componentes).** `config` (Ca 6, Ce 0, I 0,00, D 1,00), `llm` (Ca 4, Ce 1, I 0,20, D 0,80) e `schemas` (Ca 5, Ce 0, I 0,00, D 1,00) estão na zona de dor. As quatro features importam `config` e `llm` direto, e por isso têm Ce 3 (`classification`, `extraction`, `suggestion`) ou 4 (`report`). `config` guarda os nomes físicos dos modelos, as chaves e as URLs dos providers, e `llm` cria os clientes dos providers: tudo concreto, e com todas as features dependendo deles.

**`v2-decoupled` (9 componentes).** `config` e `llm` deixam de existir. Entra `ports` (A 1,00, Ca 6, I 0,00, D 0,00), com as interfaces `LanguageModel` e `TicketSource` (`Protocol`), e entra `gateway` (Ca 1, Ce 1, I 0,50, D 0,50), o adaptador que implementa `LanguageModel` falando com o gateway. A configuração é lida em `main` e entregue a quem precisa. As features passam a depender só de `ports` e `schemas` (Ce 2), e o I delas cai de 0,75–0,80 para 0,67. O D delas sobe de 0,20–0,25 para 0,33: não é regressão, porque com A = 0,00 um I menor afasta a feature da Main Sequence, e as duas dependências que restaram são as que o desenho pede (a porta e os tipos de valor). Só `schemas` fica na zona de dor.

**`main` (10 componentes).** O único componente novo é `jobs` (Ca 1, Ce 2, I 0,67, D 0,33), o adaptador da fila da F3. `ports` ganha a porta `ReportJobs` e a exceção `LanguageModelUnavailable` (A 1,00 para 0,75: três portas em quatro classes), passa a importar `schemas` (Ce 0 para 1) e a ser importada por mais componentes (Ca 6 para 8). `schemas` sobe de Ca 5 para 7 porque `ports` e `jobs` usam os tipos do relatório. Só `schemas` fica na zona de dor, e a zona de inutilidade está vazia (o único componente com A > 0,5 é `ports`, com I 0,11).

**Exceção declarada.** `schemas` (modelos Pydantic de entrada e saída, sem nenhuma dependência: Ce 0) é estável por natureza: os contratos de entrada e saída das features são fixos pelo enunciado, e abstrair um dado não o torna mais fácil de mudar. É a única exceção. O componente que chama o gateway (`gateway`) e os componentes das features (`classification`, `suggestion`, `report`, `extraction`) nunca são exceção, e nenhum deles está na zona de dor. Um adaptador que herda da porta (`gateway`, `jobs`, `tickets`) tem A = 0,00 pela régua, que só conta a base direta; a abstração está em `ports`. A leitura completa da régua e a justificativa da exceção estão no [ADR 0007](docs/adr/0007-leitura-da-metrica-de-acoplamento-e-excecoes.md). Os comandos para remedir estão em "Como rodar", subseção "Métrica de acoplamento".

## Tabela de capacidades

A aplicação só conhece os quatro nomes lógicos da primeira coluna. Os modelos físicos, os timeouts e os retries moram em `gateway/config.yaml`. As chaves dos providers não estão nesse arquivo: ele só referencia `os.environ/FAKE_OPENAI_KEY` e `os.environ/FAKE_ANTHROPIC_KEY`. Os valores vêm do `.env` e chegam ao serviço `gateway` (e ao próprio `provider-fake`, que as valida), nunca ao serviço `app`. Cada capacidade é uma cadeia de destinos: primário, fallback técnico (o `large` equivalente do outro provider) e, quando a feature aceita uma resposta pior, o modelo fraco (`mini`).

| Capacidade lógica | Feature | Modelo primário | Fallback técnico | Política com modelo fraco | Tentativas por destino |
|---|---|---|---|---|---|
| `helpdesk-classify` | F1 Classificar ticket | `openai/gpt-fake-large` | `anthropic/claude-fake-large` | usa `anthropic/claude-fake-mini` | até 2 em cada destino |
| `helpdesk-suggest` | F2 Sugerir resposta | `anthropic/claude-fake-large` | `openai/gpt-fake-large` | usa `openai/gpt-fake-mini` | até 2 em cada destino |
| `helpdesk-topics` | F3 Relatório de temas | `anthropic/claude-fake-large` | `openai/gpt-fake-large` | usa `openai/gpt-fake-mini` | até 2 em cada destino |
| `helpdesk-extract` | F4 Extrair dados do pedido | `openai/gpt-fake-large` | `anthropic/claude-fake-large` | não usa modelo fraco: falha de forma explícita | até 2 em cada destino |

A cadeia de `helpdesk-suggest` (F2) está declarada encadeada no gateway, um passo por grupo, por um limite do LiteLLM em streaming (ver "Limites conhecidos"); a ordem é a da tabela.

Tentativas por destino, como aparecem em `/admin/calls`:

- Erro HTTP `500` ou `503` do provider: 2 tentativas (a original e 1 retry, com backoff exponencial do gateway). Um `502` não é repetido.
- Erro `429` do provider: 2 tentativas.
- Timeout: 1 tentativa, sem retry. Os demais `4xx`: 1 tentativa.
- O `502` e o `503` não se observam com o provider simulado: o comportamento deles decorre da configuração (`gateway/config.yaml`). Os retries observáveis em `/admin/calls` são os de `500` e `429` (e de `503`, se o provider devolvesse um).
- Os retries existem só no gateway. O cliente da aplicação (`app/helpdesk/gateway.py`) usa `max_retries=0`, então os retries não se multiplicam.

Exemplos medidos: com o primário em `error_500`, `/admin/calls` mostra 2 chamadas falhas no primário e 1 de sucesso no `large` do outro provider. Com os dois `large` em `error_500`, mostra 2 + 2 falhas e 1 sucesso no `mini` (na F4, 2 + 2 falhas e o erro).

Timeout por tentativa (vale para cada destino da cadeia da capacidade):

| Capacidade | Timeout por tentativa |
|---|---|
| `helpdesk-classify` | 4,5 s (três destinos em timeout somam 13,5 s: a F1 responde em menos de 15 s) |
| `helpdesk-extract` | 5 s |
| `helpdesk-topics` | 15 s |
| `helpdesk-suggest` | 25 s por chamada sem streaming; 5 s sem receber nada no streaming (`stream_timeout`), que é o que a F2 usa (a aplicação só chama essa capacidade em streaming; os 25 s não valem para as chamadas dela) |

O cliente da aplicação espera no máximo 28 s por chamada, abaixo dos 30 s da borda, exceto na F3 (`helpdesk-topics`), que espera 50 s. A F3 roda fora da conexão da borda (é assíncrona), e os 50 s cobrem a cadeia de três destinos de 15 s (45 s). Na F2 em streaming, o `stream_timeout` de 5 s por destino limita a espera até o primeiro trecho e entre trechos: com o primário travado, o primeiro trecho vem do outro provider em cerca de 6 s, e com a cadeia inteira travada o erro sai em cerca de 15 s (medidos pelo gateway).

## Tabela de fallback

O que cada feature devolve pela borda (`localhost:8000`) quando não há `large` disponível, e quando nenhum modelo responde.

| Feature | Sem nenhum `large` (os dois em `error_500`, erro imediato) | Nada responde (cadeia inteira em falha) |
|---|---|---|
| F1 Classificar | `200` com a resposta do `anthropic/claude-fake-mini` | `503` `{"detail": "Classificação indisponível: nenhum modelo disponível no momento"}` |
| F2 Sugerir resposta | `200` `text/event-stream` com o texto do `openai/gpt-fake-mini` e o evento `end` | `200` `text/event-stream` só com `event: error` e `message` `Sugestão indisponível: nenhum modelo disponível no momento` (sem nenhum `chunk`) |
| F3 Relatório de temas | `202`; o status chega a `done` (`303`) com o relatório montado pelas respostas do `openai/gpt-fake-mini` | `202`; o status chega a `failed` com `reason` `Relatório indisponível: nenhum modelo disponível no momento` |
| F4 Extrair dados | `503` `{"detail": "Extração indisponível: nenhum modelo com a precisão exigida está disponível"}` (sem modelo fraco) | o mesmo `503` |

Outros casos:

- Quando o gateway recusa a chave da própria aplicação (orçamento ou limite de requisições): a F1 e a F4 respondem `429` `{"detail": "Limite de uso de IA da aplicação atingido"}`; a F2 responde `200` com só `event: error` e esse texto em `message` (o `200` já saiu quando a recusa chega); na F3 o pedido já foi aceito, e o status chega a `failed` com esse texto em `reason`. Um `429` do provider não é isso: com a cadeia inteira em `error_429`, é falta de modelo (`503` na F1 e na F4; `event: error` de falta de modelo na F2; `failed` com o motivo de falta de modelo na F3).
- Outros erros `4xx` do gateway (por exemplo, uma chave inválida) não são falta de modelo nem limite de uso, e cada feature os trata à sua maneira: a F1 e a F4 respondem `500` (como na v1); a F2 responde `200` com `event: error` e `A geração foi interrompida` (o `200` já saiu); na F3 o status chega a `failed` com `reason` `Falha interna ao gerar o relatório`. O erro fica registrado no log do `app`.

Limites conhecidos. Os tempos citados são medidos nesta máquina pela borda (`localhost:8000`). O antivírus do computador em que medimos (o Web Anti-Virus do Kaspersky, que monitora a porta 8000) segura cerca de 1 s só nas respostas em streaming, como a da F2; as respostas com `Content-Length` (F1, F4, F3 e `/health`) não atrasam. Essa espera acontece enquanto o modelo gera, então quase não muda os tempos da F2: o primeiro trecho muda cerca de 0,2 s, e nos cenários de timeout e `slow` o tempo é o dos `stream_timeout` de 5 s por destino, igual com ou sem antivírus. Só uma resposta de streaming que falha antes do primeiro trecho (por exemplo, a F2 com tudo em `error_500`) pode aparecer com até cerca de 1 s a mais. Os limites:

- A F2 longa e a F3 do mês inteiro não prendem a conexão da borda: o texto da F2 chega aos poucos, e o pedido da F3 volta com `202` na hora. Nenhum cenário de falha termina em `504` da borda.
- F2 com o primário em `timeout`: o primeiro trecho vem do outro provider em cerca de 6 s (medido: 5,96 s). Com os dois `large` em `timeout`, o primeiro trecho vem do `mini` em cerca de 10,4 s (medido: 10,38 s). Com os dois providers em `timeout`: `200` com só `event: error` de falta de modelo em cerca de 15 s (medido: 15,15 s).
- F2 com os dois `large` lentos (`slow`): o primeiro trecho vem do `openai/gpt-fake-mini` em cerca de 10,4 s (medido pela borda: 10,40 s; o texto completa em 12,40 s), e `/admin/calls` mostra as duas chamadas aos `large` cortadas aos 5 s e a do `mini` com sucesso. Com a lentidão só na leitura do stream (o provider manda o `200` e demora a mandar o texto), o LiteLLM v1.102.1 avança um único destino da lista de fallbacks. Por isso a cadeia da F2 é encadeada em `gateway/config.yaml`, um passo por grupo (`helpdesk-suggest` cai em `helpdesk-suggest-alt`, que cai em `helpdesk-suggest-weak`), e não uma lista `[alt, weak]`. A ordem e o número de tentativas por destino são os mesmos da Tabela de capacidades.
- F2 depois do primeiro trecho: não há troca de destino. Uma falha no meio do texto termina o stream com `event: error` e `A geração foi interrompida`, e o cliente fica com o texto parcial.
- F2 com falta de modelo ou limite de uso: `200` com `event: error`, não mais `503` nem `429` em JSON. O motivo é a rota devolver os headers antes do primeiro trecho, quando ainda não se sabe se o modelo vai responder.
- F3 com o primário em `timeout`, um lote: `done` em cerca de 25 s (medido: 25,30 s). Com os dois `large` em `timeout`, um lote termina em `done` pelo `mini` em cerca de 33 s (medido: 33,06 s). Com os dois providers em `error_500`, `failed` em cerca de 6,5 s (medido: 6,4 s a 6,6 s com um pedido); em `timeout`, em cerca de 46 s.
- F3 faz um relatório por vez, com um só trabalhador. Os pedidos seguintes ficam em `{"state": "pending"}` até a vez deles. Se o relatório em andamento falha por falta de modelo ou por limite de uso, os que estavam na fila falham junto, na hora, com o mesmo `reason`; um pedido feito depois disso começa do zero e pode ter sucesso (a fila não fica envenenada).
- F3 guarda os relatórios na memória do processo do `app`. Reiniciar o `app` perde os pedidos em andamento e os relatórios prontos (`404`). Isso está fora de escopo, assim como cancelar a geração no provider e persistir relatórios. Eles não expiram: ficam na memória até o `app` reiniciar.
- F1 e F4, síncronas. Com os dois `large` em `timeout`, F1 responde pelo `claude-fake-mini` em cerca de 9,5 s (medido: 9,45 s) e F4 devolve o `503` em cerca de 10 s (medido: 10,10 s). Com o primário da F1 em `timeout`, F1 responde com sucesso em cerca de 5,6 s (medido: 5,64 s). Com os três destinos da F1 em `timeout` (os dois providers inteiros), a F1 devolve o `503` em 13,61 s, abaixo de 15 s (medido).

## Fluxos

Cada feature usa o modo que o contrato dela pede. Todos os comandos chamam a borda (`localhost:8000`) com o provider em modo normal. Os exemplos usam o mesmo ticket:

```bash
TICKET='{"ticket_id": "TK-00042", "text": "Meu pedido #481516 ainda nao chegou, entrega atrasada, urgente"}'
```

| Feature | Modo | Pergunta que decide |
|---|---|---|
| F1 Classificar | síncrono | alguém está esperando agora, e a saída é curta e cabe no orçamento de latência? Sim: uma chamada de cerca de 1 s |
| F2 Sugerir resposta | streaming (SSE) | alguém está esperando, e a saída longa é consumível aos poucos? Sim: o atendente lê e edita enquanto o texto chega |
| F3 Relatório de temas | assíncrono (Request-Reply) | alguém está esperando agora? Não: ninguém fica olhando o painel, e o mês leva cerca de 5,6 min. O painel também não expõe callback, por isso o cliente consulta o status em vez de receber um webhook |
| F4 Extrair dados | síncrono | alguém está esperando agora, e cabe no orçamento de latência? Sim: a automação precisa do resultado para seguir, e a saída é curta (cerca de 1 s) |

### F1 Classificar ticket (síncrono)

```bash
curl -s -X POST localhost:8000/tickets/classification -H "Content-Type: application/json" -d "$TICKET"
```

Esperado: `200` em cerca de 1,1 s, `{"ticket_id":"TK-00042","category":"delivery","priority":"high"}`. Entrada inválida (por exemplo, `text` vazio ou `ticket_id` ausente) devolve `422`.

### F2 Sugerir resposta (streaming)

```bash
curl -N -X POST localhost:8000/tickets/reply-suggestion -H "Content-Type: application/json" -d "$TICKET"
```

Esperado: `200` com `Content-Type: text/event-stream; charset=utf-8` (para ver os headers, acrescente `-i` ao comando). O texto chega em eventos `data:` e o stream termina com um evento `end`:

```
data: {"chunk": "Olá!"}

data: {"chunk": " Sin"}
...
event: end
data: {"ticket_id": "TK-00042"}
```

A resposta completa tem cerca de 600 trechos e leva cerca de 16 s. Para medir o primeiro trecho pela borda:

```bash
START=$(python -c 'import time; print(time.time())')
curl -sN -X POST localhost:8000/tickets/reply-suggestion -H "Content-Type: application/json" -d "$TICKET" \
  | python -c 'import sys, time; next(l for l in sys.stdin if l.strip()); print(f"primeira linha em {time.time() - float(sys.argv[1]):.2f} s")' "$START"
```

O primeiro trecho aparece em cerca de 1 s, bem antes da metade do tempo total. A rota devolve o `200` e os headers na hora, antes de o modelo gerar qualquer texto, com `X-Accel-Buffering: no` para a borda repassar cada trecho sem acumular. Na máquina em que medimos, um antivírus que inspeciona HTTP no computador (o Web Anti-Virus do Kaspersky, que monitora a porta 8000) segura cerca de 1 s só das respostas em streaming, como esta (as respostas com `Content-Length`, como as da F1, da F4 e da F3, não atrasam). Com esse atraso, o primeiro trecho continua abaixo de 1,5 s: cerca de 1,05 s com o antivírus e cerca de 0,85 s sem ele (a mesma borda numa porta que ele não inspeciona). Os tempos desta seção são medidos aqui, e o corretor pode ver valores um pouco diferentes.

Falhas de modelo viram um evento `error`, e o stream termina logo depois do evento. O `200` já foi enviado, então não há outro status para devolver:

- Falha no meio do texto (por exemplo, `midstream_error`): os trechos já enviados ficam e o último evento é `event: error` com `data: {"ticket_id": "TK-00042", "message": "A geração foi interrompida"}`. Não há troca de destino depois do primeiro trecho.
- Falha antes do primeiro trecho (nenhum modelo responde): só o evento `event: error`, sem nenhum `chunk`, com `message` `Sugestão indisponível: nenhum modelo disponível no momento`.
- Limite de uso da chave da aplicação: só o evento `event: error`, com `message` `Limite de uso de IA da aplicação atingido`.

Entrada inválida continua `422` em JSON, porque a validação acontece antes do stream.

### F3 Relatório de temas (assíncrono)

O pedido não espera o relatório. A resposta é um `202` sem corpo, com o endereço do status (`Location`) e o intervalo sugerido para consultar (`Retry-After`). O primeiro comando abaixo zera o registro do provider e o volta ao modo normal, para a contagem de chamadas `topics` no fim valer só para este relatório:

```bash
curl -s -o /dev/null -X POST localhost:8090/admin/reset
RESP=$(curl -s -i -X POST localhost:8000/reports/topics -H "Content-Type: application/json" \
  -d '{"start": "2026-08-01", "end": "2026-08-31"}')
echo "$RESP"
LOCATION=$(echo "$RESP" | tr -d '\r' | sed -n 's/^[Ll]ocation: //p')
```

Esperado, em cerca de 0,01 s (um trecho: a borda devolve os nomes dos headers em minúsculas, `location:` e `retry-after:`, e mais alguns, como `Server`, `Date`, `Content-Length: 0` e `Connection`):

```
HTTP/1.1 202 Accepted
Location: /reports/topics/status/<id>
Retry-After: 5
```

Consulta do status (usa o `LOCATION` do passo anterior), repetida a cada 5 s até o relatório ficar pronto (`303`) ou falhar:

```bash
while true; do
  RESP=$(curl -s -w ' HTTP %{http_code}' "localhost:8000$LOCATION")
  echo "$RESP"
  case "$RESP" in *'HTTP 303'*|*failed*) break ;; esac
  sleep 5
done
```

Esperado, enquanto roda: `200` `{"state":"running","progress":"1800/5000"}`. Quando o relatório termina, o status devolve `303 See Other` com `Location: /reports/topics/<id>`. Resultado:

```bash
curl -i "localhost:8000$LOCATION"
ID=${LOCATION##*/}
curl -s "localhost:8000/reports/topics/$ID" | head -c 300
```

O primeiro comando mostra o `303` e o `Location`; o segundo devolve `200` com `{"start": "2026-08-01", "end": "2026-08-31", "total_tickets": 5000, "topics": [...]}`. O mês inteiro leva cerca de 335 s (5,6 min, medido) e faz 34 chamadas `topics` ao provider, todas visíveis em `/admin/calls`:

```bash
curl -s "localhost:8090/admin/calls?last=5000" | grep -o '"task":"topics"' | wc -l
```

Campos novos do contrato da F3:

| Resposta | Corpo |
|---|---|
| `POST /reports/topics` | `202`, sem corpo, com `Location` e `Retry-After: 5`. Data inválida ou início depois do fim: `422`, antes de enfileirar |
| status, na fila | `200` `{"state": "pending"}`, com `Retry-After: 5` (também nos cerca de 50 ms depois de o trabalhador pegar o pedido, enquanto lê os tickets do período) |
| status, rodando | `200` `{"state": "running", "progress": "<processados>/<total>"}`, com `Retry-After: 5` |
| status, falhou | `200` `{"state": "failed", "reason": "<motivo>"}` |
| status, pronto | `303` com `Location: /reports/topics/<id>` |
| status, id desconhecido | `404` com `detail` |
| resultado | `200` com o relatório. Id desconhecido, não pronto ou falho: `404` com `detail` |

Os valores de `reason`: `Relatório indisponível: nenhum modelo disponível no momento` (nenhum modelo respondeu), `Limite de uso de IA da aplicação atingido` (a chave da aplicação foi recusada) e `Falha interna ao gerar o relatório` (outro erro, registrado no log do `app`). Uma tarefa que não consegue terminar chega a `failed` em até 60 s e nunca fica presa em `running`: com os dois providers em `error_500`, em cerca de 6,5 s; com os dois em `timeout`, em cerca de 46 s (três destinos de 15 s).

### F4 Extrair dados do pedido (síncrono)

```bash
curl -s -X POST localhost:8000/tickets/extraction -H "Content-Type: application/json" -d "$TICKET"
```

Esperado: `200` em cerca de 1,1 s, `{"ticket_id":"TK-00042","order_number":"#481516","product":null}`. Um campo errado gera uma troca errada, por isso a F4 não usa modelo fraco (ver "Tabela de fallback").

## Troca de modelo

Trocar o modelo físico de uma capacidade muda só a configuração do gateway. A aplicação não é reconstruída nem reiniciada.

Antes de começar, rode `docker compose ps app` e anote a coluna `STATUS` (por exemplo, `Up 5 minutes`), para comparar no fim.

1. Em `gateway/config.yaml`, no bloco da capacidade (por exemplo, `model_name: helpdesk-classify`), troque o campo `model` (por exemplo, `openai/gpt-fake-large` por `openai/gpt-fake-mini`). Troque também `input_cost_per_token` e `output_cost_per_token` do bloco para os preços do novo modelo (tabela de `provider-fake/README.md`; no exemplo, `0.00000015` e `0.0000006`), senão o orçamento das chaves é cobrado pelo preço do modelo antigo. Se o novo modelo for de outro provider, troque também `api_base` e `api_key` do bloco.
2. Reinicie só o gateway e espere ele ficar saudável. A aplicação não faz retry, então uma chamada feita durante o reinício falha:

```bash
docker compose restart gateway
docker compose ps gateway
```

Repita o `docker compose ps gateway` até a coluna `STATUS` mostrar `(healthy)`.

3. Chame a feature pela borda e confira o modelo em `/admin/calls` (a chamada mais recente vem primeiro). O exemplo usa a F1:

```bash
curl -s -X POST localhost:8000/tickets/classification -H "Content-Type: application/json" -d '{"ticket_id": "TK-00042", "text": "Meu pedido atrasou e ninguem me avisou."}'
curl -s "localhost:8090/admin/calls?last=1"
```

O campo `model` da chamada mostra o modelo novo. `docker compose ps app` mostra o mesmo tempo de vida de antes: a aplicação não foi tocada.

Para desfazer a troca e deixar o ambiente como estava:

```bash
git checkout -- gateway/config.yaml
docker compose restart gateway
```

Espere o gateway ficar `(healthy)` e repita a chamada do passo 3: o campo `model` volta a ser `gpt-fake-large`.

## Roteiro de governança

A chave da aplicação (`HELPDESK_GATEWAY_KEY`) tem orçamento de US$ 20 por 30 dias (o gateway alinha a janela ao dia 1 do mês, então a primeira janela pode ser parcial) e limite de 120 requisições por minuto. Quando um dos dois é atingido, a F1 e a F4 respondem `429` `{"detail": "Limite de uso de IA da aplicação atingido"}` pela borda; a F2 responde `200` com só `event: error` e esse texto, e a F3 aceita o pedido (`202`) e o status chega a `failed` com esse texto em `reason` (ver "Outros casos" na tabela de fallback).

Para demonstrar as recusas sem gastar o orçamento real, o serviço `gateway-keys` (executa a cada `docker compose up`, sem passo manual) cria duas chaves de demonstração, ambas restritas à capacidade `helpdesk-classify`:

| Chave | Valor | Limite |
|---|---|---|
| `GOVERNANCE_BUDGET_KEY` | `sk-demo-budget-0001` | orçamento de US$ 0,0001: a primeira chamada é aceita e a seguinte é recusada |
| `GOVERNANCE_RPM_KEY` | `sk-demo-rpm-0001` | 1 requisição por minuto |

As recusas vêm do gateway, antes do provider. Por isso o total de `/admin/calls` não aumenta com elas. Os comandos chamam o gateway direto (`localhost:4000`), com as chaves de demonstração. Para contar as chamadas, o roteiro usa uma função:

```bash
contar() { curl -s "localhost:8090/admin/calls?last=5000" | grep -o '"ts"' | wc -l; }
# repete o roteiro do zero: recria as chaves de demonstração com gasto zero e zera o registro do provider
docker compose run --rm -T gateway-keys </dev/null
curl -s -X POST localhost:8090/admin/reset -o /dev/null
echo "chamadas no inicio: $(contar)"
```

Recusa por orçamento. A primeira chamada é aceita e consome o orçamento; a segunda é recusada:

```bash
BODY='{"model": "helpdesk-classify", "messages": [{"role": "user", "content": "TASK: classify\nMeu pedido atrasou."}]}'
curl -s -o /dev/null -w "1a chamada: HTTP %{http_code}\n" localhost:4000/v1/chat/completions -H "Authorization: Bearer sk-demo-budget-0001" -H "Content-Type: application/json" -d "$BODY"
echo "chamadas depois da 1a: $(contar)"
curl -s -w "\n2a chamada: HTTP %{http_code}\n" localhost:4000/v1/chat/completions -H "Authorization: Bearer sk-demo-budget-0001" -H "Content-Type: application/json" -d "$BODY"
echo "chamadas depois da recusa: $(contar)"
```

Esperado: a 1a chamada devolve `200` e o total passa de 0 para 1. A 2a devolve `429` com `error.type` `budget_exceeded`, e o total continua em 1.

Recusa por limite de requisições. A chave permite 1 requisição por minuto. A janela do limite não é zerada ao recriar a chave: se a chave `sk-demo-rpm-0001` foi usada no último minuto, espere 1 minuto antes de começar.

```bash
curl -s -o /dev/null -w "1a chamada: HTTP %{http_code}\n" localhost:4000/v1/chat/completions -H "Authorization: Bearer sk-demo-rpm-0001" -H "Content-Type: application/json" -d "$BODY"
echo "chamadas depois da 1a: $(contar)"
curl -s -i localhost:4000/v1/chat/completions -H "Authorization: Bearer sk-demo-rpm-0001" -H "Content-Type: application/json" -d "$BODY" | grep -iE "^HTTP|retry-after|throttling_error"
echo "chamadas depois da recusa: $(contar)"
```

Esperado: a 1a chamada devolve `200` e o total sobe em 1 (de 1 para 2, seguindo o bloco anterior). A 2a devolve `429` com `error.type` `throttling_error` e o header `retry-after: 60`, e o total não muda.

Quando é a chave da aplicação que atinge o teto, o texto da recusa é o mesmo em todas as features, mas só a F1 e a F4 o devolvem como `429` pela borda; a F2 e a F3 o entregam como `event: error` e como `reason` (ver "Outros casos" na tabela de fallback). As chaves de demonstração são recriadas a cada `docker compose up` (ou com `docker compose run --rm gateway-keys`), sempre com gasto zero.

## Mapa de decisões

Um ADR por decisão, em `docs/adr/`. Cada um traz contexto, opções consideradas, decisão, consequências e a evidência (comandos que se executam pela borda ou pelo `/admin/calls`).

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-teto-mensal-de-gasto-com-ia.md) | corporativa | Teto de US$ 20 por 30 dias na chave da aplicação, imposto pelo gateway antes do provider |
| [0002](docs/adr/0002-gateway-litellm-self-hosted-na-frente-dos-providers.md) | solução | LiteLLM self-hosted entre a aplicação e os dois providers; das peças do helpdesk, só a aplicação fala com ele (o `gateway-keys` só administra as chaves) |
| [0003](docs/adr/0003-capacidades-logicas-e-mapeamento-para-modelos-fisicos.md) | solução | Quatro capacidades lógicas, cada uma com primário e `-alt`, e `-weak` onde a política aceita modelo fraco (a F4 não tem), mapeadas para modelos físicos só no gateway |
| [0004](docs/adr/0004-modo-de-execucao-por-feature.md) | solução | F1 e F4 síncronas, F2 em streaming, F3 assíncrona, cada uma pela pergunta da árvore de decisão |
| [0005](docs/adr/0005-fallback-tecnico-e-com-modelo-fraco-timeouts-e-retries.md) | solução | Fallback técnico, modelo fraco por feature (F4 sem ele), timeouts e retries, com a evidência `large` × `mini` |
| [0006](docs/adr/0006-governanca-de-chaves-orcamentos-e-limites.md) | solução | Chaves virtuais com orçamento e limite de requisições, e como cada feature devolve a recusa |
| [0007](docs/adr/0007-leitura-da-metrica-de-acoplamento-e-excecoes.md) | software | Régua fixa da métrica de acoplamento, zonas e a exceção declarada (`schemas`) |
| [0008](docs/adr/0008-banco-do-gateway-com-volume-nomeado.md) | solução | Banco do gateway (`gateway-db`) com volume nomeado, para o gasto sobreviver a `down` e `up` |
| [0009](docs/adr/0009-criacao-das-chaves-sem-passo-manual.md) | software | Serviço `gateway-keys`, de execução única, que cria e converge as chaves sem passo manual |
