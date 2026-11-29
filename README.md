# Helpdesk com IA: da integração frágil à arquitetura resiliente

Entrega do desafio [devfullcycle/desafio-arquitetura-era-ia-1](https://github.com/devfullcycle/desafio-arquitetura-era-ia-1).
O enunciado completo está no repositório base.

## Visão geral

_A preencher ao fim da evolução._

## Diagnóstico da v1

Diagnóstico da aplicação recebida, feito antes de qualquer mudança em `app/`. As linhas citadas são as do
código recebido, preservado na tag `v1-coupled`, idêntico ao repositório base.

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
# as 4 features pela borda (F3 com start = end = 2026-08-01), depois:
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
# F1 e F2 pela borda, depois:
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
grep -n "_MODEL" app/helpdesk/config.py
docker compose exec app env | grep -i model        # nenhuma variável de modelo
# 1. troca no código
sed -i 's/^CLASSIFICATION_MODEL = "gpt-fake-large"/CLASSIFICATION_MODEL = "gpt-fake-mini"/' app/helpdesk/config.py
# 2. só reiniciar o container
docker compose restart app
# 3. reconstruir a imagem e recriar o container
docker compose up -d --build --wait app
# depois de cada passo: F1 pela borda e o modelo da última chamada
curl -s "localhost:8090/admin/calls?last=1"
# desfazer
git checkout -- app/helpdesk/config.py && docker compose up -d --build --wait app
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

### Testes de caracterização

Exigem Python 3.11+ e o compose no ar (passo acima). Recomendamos rodar dentro de um ambiente virtual:
`python -m venv .venv && source .venv/bin/activate` (no Windows, `.venv\Scripts\activate`). Na raiz do repositório:

```bash
python -m pip install -r tests/requirements.txt && python -m pytest tests/characterization -q
```

A suíte começa chamando `POST /admin/reset` no provedor. Isso volta os modos de falha ao normal e apaga o registro de `/admin/calls`. A execução leva cerca de 1 minuto.

Variáveis de ambiente opcionais:

- `HELPDESK_URL`: endereço da borda (padrão `http://localhost:8000`).
- `PROVIDER_URL`: endereço do provedor simulado, usado só para `POST /admin/reset` (padrão `http://localhost:8090`).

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
