# 0004. Escolher o modo de execução de cada feature (síncrono, streaming ou assíncrono)

- Status: aceita
- Data: 2026-11-30
- Nível: solução

## Contexto

As quatro features chegavam à borda como chamadas síncronas, e a borda (`edge/nginx.conf`) devolve `504` quando a aplicação passa 30 s sem enviar nenhum byte. Duas delas não cabiam nisso: a F2 deixava o atendente olhando para uma tela parada por cerca de 16 s, e o relatório do mês da F3 (5.000 tickets, 34 chamadas ao modelo de cerca de 10 s cada, em sequência) nunca chegava. O enunciado fixa o que cada feature recebe e devolve; só a forma de entrega pode mudar.

Três modos estavam à mão, e cada um cobra algo diferente:

- **Síncrono:** uma requisição, uma resposta. Simples, mas a conexão fica aberta até o resultado inteiro existir.
- **Streaming (SSE):** muda a espera percebida, porque o primeiro trecho aparece logo, mas mantém a conexão aberta pelo tempo todo da geração. Também muda o contrato de erro: depois do `200` já enviado, só um evento `error` no fluxo consegue avisar o cliente.
- **Assíncrono (Request-Reply):** libera a conexão (`202` na hora, consulta depois), mas cobra estado guardado em algum lugar, rotas de status e de resultado, uma fila ou trabalhador, e um contrato de falha (`failed` com motivo).

Cada feature responde a três perguntas da árvore de decisão: "alguém está esperando agora?", "cabe no orçamento de latência?" e "é consumível aos poucos?". As características do contrato que alimentam as respostas, tiradas do enunciado:

| Feature | Quem consome e como | Saída | Medido (provider em modo normal) |
|---|---|---|---|
| F1 Classificar | O cliente espera a confirmação na tela, na abertura do ticket | Curta, de valores fixos | cerca de 1,1 s |
| F2 Sugerir resposta | O atendente olha a tela e começa a ler e editar assim que o texto aparece | Longa | 602 trechos, cerca de 16 s |
| F3 Relatório de temas | Um painel interno no navegador, que não expõe callback; ninguém fica olhando | 5.000 tickets em lotes de 150 | 34 chamadas, cerca de 5,6 min |
| F4 Extrair dados | Uma automação de troca e devolução, sem revisão humana | Curta; um campo errado gera uma troca errada | cerca de 1,1 s |

## Opções consideradas

Para cada feature as três formas de entrega foram pesadas. Além delas, a F3 teve de escolher onde guardar o estado e como executar os lotes:

1. **Fila com um trabalhador, na memória do processo, atrás de uma porta (`ports.ReportJobs`).** Sem serviço novo; `pending` e `running` são estados reais; a ordem é a da fila; a carga no gateway é de um lote por vez. Paga: o estado some se o `app` reiniciar (o enunciado dispensa sobreviver a reinício) e um relatório espera o anterior.
2. **`BackgroundTasks` do FastAPI com um dicionário global.** Menos código, mas sem fila nem limite: vários relatórios concorreriam pela cota da chave, e a tarefa ficaria presa ao ciclo da requisição. Sem porta, a feature importaria o adaptador.
3. **Redis (ou outra fila) e um serviço trabalhador.** Sobrevive a reinício, mas são dois serviços novos e dois ADRs para um requisito que o enunciado põe fora de escopo. Descartada.

Para a ordem dos lotes da F3: em sequência ou em paralelo de 4 em 4. Em paralelo o mês levaria cerca de 1,5 min em vez de cerca de 5,6, ocuparia cerca de 25 requisições por minuto da chave compartilhada com F1, F2 e F4, e exigiria juntar os lotes na ordem certa. Como ninguém espera olhando, em sequência.

Para a F2: o método `stream` da porta, com a aplicação traduzindo os trechos e os erros para o formato do contrato, ou repassar o SSE do gateway até o cliente. Repassar faria o cliente ver o formato e os erros do LiteLLM, e a aplicação deixaria de controlar o contrato.

## Decisão

Um modo por feature, escolhido pela pergunta da árvore que o contrato responde.

### F1 Classificar ticket: síncrono

- **Características do contrato:** roda na abertura do ticket, com o cliente esperando a confirmação; a saída é curta e de valores fixos (`category`, `priority`).
- **Pergunta que decidiu:** "alguém está esperando agora?" Sim. "Cabe no orçamento de latência?" Sim: uma chamada de cerca de 1,1 s, contra o limite de 3 s. Streaming não ajuda (a saída são dois campos curtos) e assíncrono obrigaria o cliente a consultar uma confirmação que ele quer na hora.
- **Comportamento implementado:** `POST /tickets/classification` devolve `200` com `{"ticket_id", "category", "priority"}` em cerca de 1,1 s. Sem modelo, `503` com motivo; chave da aplicação recusada pelo gateway, `429`.
- **Pior caso:** o contrato exige que uma feature síncrona nunca fique pendurada quando o provider trava. Com os três destinos em `timeout` a F1 responde em cerca de 13,6 s (`503`), abaixo dos 15 s do requisito, porque cada tentativa tem timeout de 4,5 s (ADR 0005).
- **Por acaso?** Os 3 s valem por causa da saída curta e de o provider simulado responder em cerca de 1 s. O ADR não promete o mesmo modo para uma classificação de saída longa. Os 15 s com o provider travado não são acaso, mas dependem do timeout por tentativa do gateway (ADR 0005).

### F2 Sugerir resposta: streaming

- **Características do contrato:** o atendente está olhando a tela e começa a ler e a editar assim que o texto aparece; a saída é longa (602 trechos, cerca de 16 s).
- **Pergunta que decidiu:** "alguém está esperando agora?" Sim, e "é consumível aos poucos?" também: quem lê começa pelo início. Síncrono deixaria 16 s de tela parada e passaria dos 30 s da borda em qualquer lentidão; assíncrono tiraria o texto da frente do atendente, que está esperando agora.
- **O que o streaming muda e o que não muda:** a espera percebida cai de 16 s para cerca de 1,1 s (o primeiro trecho). A conexão continua aberta pelos mesmos cerca de 16 s, e o estado de erro passa a viajar dentro do fluxo.
- **Comportamento implementado:** `POST /tickets/reply-suggestion` devolve `200` com `Content-Type: text/event-stream`, um evento `data: {"chunk": ...}` por trecho e, ao final, `event: end` com o `ticket_id`.
  - **Headers na hora:** o `200` sai antes do primeiro trecho (o modelo é chamado já dentro do fluxo). Motivo medido: o antivírus do host (Kaspersky, que inspeciona HTTP na porta 8000 desta máquina) segura cerca de 1 s das respostas em streaming (*chunked*, como o SSE) a partir do primeiro byte; respostas com `Content-Length` (F1, F4, `202` da F3) não são atrasadas. Com os headers depois do primeiro trecho, o primeiro trecho chegava em 1,85 s pela borda, acima do limite de 1,5 s; com os headers na hora, essa espera corre enquanto o modelo gera e o primeiro trecho chega em cerca de 1,1 s (cerca de 0,85 s numa borda idêntica sem inspeção).
  - **Falha antes do primeiro trecho** (nenhum modelo responde, ou a chave da aplicação foi recusada): como o `200` já saiu, o contrato é só um `event: error` com `message` (`Sugestão indisponível: nenhum modelo disponível no momento` ou `Limite de uso de IA da aplicação atingido`), sem nenhum `chunk`, e o stream termina. Isso troca o `503`/`429` em JSON pela uniformidade do fluxo; o custo é aceito e está no README.
  - **Falha depois do primeiro trecho** (`midstream_error`): os trechos já enviados ficam, o último evento é `event: error` com `A geração foi interrompida`, e o stream termina. Não há troca de destino depois do primeiro trecho (o gateway só troca antes dele).
  - **O que impede o acúmulo:** a rota manda `X-Accel-Buffering: no` e `Cache-Control: no-cache`. O nginx consome `X-Accel-Buffering`, então o cliente na porta 8000 não o vê; a prova de que nada acumula é o primeiro trecho chegar muito antes do fim (ver Evidência).
- **Por acaso?** O requisito "primeiro trecho em até 1,5 s" tem margem fina: cerca de 1,1 s medido pela porta 8000 desta máquina. Sem a decisão dos headers na hora ele falhava nesta máquina por causa do antivírus. A margem existe porque o provider simulado gera o primeiro token rápido, não por folga estrutural.

### F3 Relatório de temas: assíncrono (Request-Reply)

- **Características do contrato:** lê os tickets do período (o mês tem 5.000); quem pede é um painel no navegador que não expõe callback; ninguém fica esperando olhando.
- **Pergunta que decidiu:** "alguém está esperando agora?" Não. "Cabe no orçamento de latência?" Não: 34 chamadas de cerca de 10 s não cabem numa conexão de 30 s, e streaming não resolveria (a saída é um JSON agregado, só consumível inteiro). Como o painel não expõe callback, o cliente consulta o estado em vez de ser avisado.
- **O que o assíncrono cobra:** estado guardado (`jobs.py`, `InMemoryReportJobs`), mais uma porta (`ports.ReportJobs`), quatro respostas (`202`, status, `303`, resultado) e um contrato de falha. O estado vive só na memória do processo.
- **Comportamento implementado:**
  - `POST /reports/topics` valida o período (`start` depois de `end` ainda é `422`, antes de enfileirar) e devolve `202` sem corpo, com `Location: /reports/topics/status/<id>` e `Retry-After: 5`, em cerca de 0,02 s (a leitura dos tickets acontece no trabalhador, não na rota).
  - `GET /reports/topics/status/<id>`: `200` com `{"state": "pending"}`, `{"state": "running", "progress": "1800/5000"}` ou `{"state": "failed", "reason": "..."}`; `303` com `Location: /reports/topics/<id>` quando termina; `404` para id desconhecido.
  - `GET /reports/topics/<id>`: `200` com o relatório (`total_tickets` 5000 para o mês).
  - Um trabalhador só, lotes de 150 em sequência, o progresso atualizado a cada lote. O timeout do cliente da aplicação para esta capacidade é 50 s, porque a F3 não prende conexão da borda (ADR 0005).
  - Uma tarefa que não termina chega a `failed` em até 60 s e nunca fica presa em `running`: o trabalhador captura qualquer exceção. Com os dois providers em `error_500` o primeiro lote esgota a cadeia em cerca de 7 s e o pedido vai a `failed` com motivo.
  - Falha com fila: quando um relatório falha por falta de modelo ou limite de uso, os pedidos que estavam na fila falham na hora com o mesmo motivo (falhariam do mesmo jeito, e com um trabalhador só o segundo passaria dos 60 s); um pedido feito depois começa do zero.
- **Por acaso?** Cumprir "mês com 5.000 tickets" não depende de sorte: o resultado é independente da ordem dos lotes porque a execução é em sequência. A falha em até 60 s com a fila só vale por causa da regra "a fila falha junto"; sem ela, o segundo pedido atrás de um provider travado (cerca de 46 s por pedido) passaria dos 60 s. O preço da escolha: o estado some num reinício do `app`, e os relatórios prontos não expiram.

### F4 Extrair dados do pedido: síncrono

- **Características do contrato:** alimenta uma automação de troca e devolução sem revisão humana; um campo errado gera uma troca errada, que custa frete, estoque e cliente; a saída é curta (`order_number`, `product`).
- **Pergunta que decidiu:** "alguém está esperando agora?" Sim: a automação precisa do resultado para seguir. "Cabe no orçamento de latência?" Sim: cerca de 1,1 s. O risco desta feature é errar, não demorar, e nenhum modo de entrega melhora a precisão: a defesa é a falha explícita (`503`, sem modelo fraco, ADR 0005).
- **Comportamento implementado:** `POST /tickets/extraction` devolve `200` com `{"ticket_id", "order_number", "product"}` em cerca de 1,1 s. Sem nenhum `large` disponível, `503` com `Extração indisponível: nenhum modelo com a precisão exigida está disponível`.
- **Por acaso?** F1 e F4 têm o mesmo modo por razões diferentes: na F1 há uma pessoa esperando, na F4 uma automação. Assíncrono para a F4 seria defensável (não há humano), mas não há callback no contrato, a saída é curta e um pedido de ~1 s não paga a fila, o estado e as rotas de status. A escolha é por custo, não por necessidade.

## Consequências

- **Melhor:** nenhuma feature termina em `504` da borda, nem nos cenários de falha. A F2 deixa de ser tela parada (primeiro trecho em cerca de 1,1 s). A F3 responde `202` em centésimos de segundo e entrega o mês completo (5.000 tickets). F1 e F4 não mudaram de contrato (a suíte de caracterização delas segue igual).
- **Pior, F2:** a conexão fica aberta cerca de 16 s por sugestão; erros antes do primeiro trecho viram `200` com `event: error` em vez de `503`/`429`; o cliente fica com o texto parcial numa falha no meio; a borda precisa de `X-Accel-Buffering: no` e nada no caminho pode acumular a resposta.
- **Pior, F3:** o estado vive no processo (reiniciar o `app` perde pedidos em andamento e relatórios prontos); um relatório de cada vez; os relatórios não expiram; cada mês custa cerca de 5,6 min e cerca de US$ 0,85 do teto da chave (ADR 0001). Cancelar a geração no provider e sobreviver a reinício estão fora do escopo do desafio.
- **A vigiar:** o primeiro trecho da F2 (limite de 1,5 s, margem de cerca de 0,4 s nesta máquina) e o único trabalhador da F3 (um relatório lento atrasa os seguintes).
- **Métrica:** o único componente novo é `jobs` (o adaptador da fila), importado só pelo `main`; as features não importam adaptadores.

## Evidência

Tudo pela borda (`localhost:8000`), com o stack no ar (`docker compose up -d --build --wait`). Só as respostas da F2 (streaming) pela porta 8000 sofrem o antivírus do host, que segura respostas *chunked* nessa porta (medido aqui). Essa espera acontece enquanto o modelo gera: o primeiro trecho muda cerca de 0,2 s e os cenários de timeout e `slow`, limitados pelos `stream_timeout`, não mudam; só uma resposta em streaming que falha rápido, antes do primeiro trecho, pode aparecer com até cerca de 1 s a mais. As respostas com `Content-Length` (F1, F4, `202` e status da F3) não carregam esse atraso. Preparação (funções usadas abaixo; o corpo de cada comando usa só ASCII, como no README):

```bash
TICKET='{"ticket_id": "TK-00042", "text": "Meu pedido #481516 ainda nao chegou, entrega atrasada, urgente"}'
H='Content-Type: application/json'
fail() { curl -s -o /dev/null -X POST localhost:8090/admin/failures -H "$H" -d "$1"; }
reset() { curl -s -o /dev/null -X POST localhost:8090/admin/reset; }
calls() { curl -s "localhost:8090/admin/calls?last=$1" | python -c 'import json,sys; [print(c["provider"], c["model"], c["task"], c["status"], c["duration_ms"]) for c in reversed(json.load(sys.stdin))]'; }
f2() {
  START=$(python -c 'import time; print(time.time())')
  curl -sN -X POST localhost:8000/tickets/reply-suggestion -H "$H" -d "$TICKET" | python -c '
import sys, time
t0 = float(sys.argv[1]); n = 0; first = None; events = []; last = ""
for line in sys.stdin:
    if line.startswith("data: {\"chunk\""):
        n += 1
        if first is None:
            first = time.time() - t0
    if line.startswith("event:"):
        events.append(line.strip())
        last = None
    elif events and line.startswith("data:") and last is None:
        last = line.strip()
print(f"1o trecho em {first if first is None else round(first, 2)} s; total {time.time() - t0:.2f} s; {n} trechos; eventos: {events}; dados do ultimo evento: {last}")' "$START"
}
```

**F1 e F4 síncronas.**

```bash
reset
curl -s -X POST localhost:8000/tickets/classification -H "$H" -d "$TICKET" -w '\nHTTP %{http_code} em %{time_total}s\n'
curl -s -X POST localhost:8000/tickets/extraction -H "$H" -d "$TICKET" -w '\nHTTP %{http_code} em %{time_total}s\n'
calls 2
```

Observado: `{"ticket_id":"TK-00042","category":"delivery","priority":"high"}` com `HTTP 200 em 1.137024s`; `{"ticket_id":"TK-00042","order_number":"#481516","product":null}` com `HTTP 200 em 1.115531s`; `/admin/calls` com uma chamada `openai gpt-fake-large classify 200` (1075 ms) e uma `extract 200` (1076 ms).

**F2 em streaming: primeiro trecho, total e headers.**

```bash
reset
f2
curl -s -D - -o /dev/null --max-time 3 -X POST localhost:8000/tickets/reply-suggestion -H "$H" -d "$TICKET"
reset
```

Observado: `1o trecho em 1.08 s; total 16.36 s; 602 trechos; eventos: ['event: end']; dados do ultimo evento: data: {"ticket_id": "TK-00042"}`. O primeiro trecho chega em cerca de 7% do tempo total (limite: antes da metade) e o texto continua até o `event: end`. Os headers (o `curl` sai por `--max-time`, com código 28, de propósito) mostram `HTTP/1.1 200 OK`, `Content-Type: text/event-stream; charset=utf-8`, `Transfer-Encoding: chunked`, `cache-control: no-cache` e nenhum `Content-Length`: a resposta não é acumulada.

**F2: falha antes do primeiro trecho (`200` com `event: error`).**

```bash
fail '{"provider":"openai","mode":"error_500"}'; fail '{"provider":"anthropic","mode":"error_500"}'
curl -sN -i -X POST localhost:8000/tickets/reply-suggestion -H "$H" -d "$TICKET" -w '\nem %{time_total}s\n'
calls 6
reset
```

Observado: `HTTP/1.1 200 OK`, `Content-Type: text/event-stream; charset=utf-8` e, no corpo, só `event: error` com `data: {"ticket_id": "TK-00042", "message": "Sugestão indisponível: nenhum modelo disponível no momento"}`, sem nenhum `chunk`, em 8,24 s nesta máquina (inclui cerca de 1 s que o antivírus acrescenta ao streaming). `/admin/calls` mostra 6 chamadas, todas `500`: 2 em `claude-fake-large`, 2 em `gpt-fake-large` e 2 em `gpt-fake-mini` (ADR 0005).

**F2: falha no meio (`midstream_error`).**

```bash
fail '{"provider":"anthropic","model":"claude-fake-large","mode":"midstream_error"}'
f2
calls 1
reset
```

Observado: `1o trecho em 1.09 s; total 4.76 s; 150 trechos; eventos: ['event: error']; dados do ultimo evento: data: {"ticket_id": "TK-00042", "message": "A geração foi interrompida"}`, e uma só chamada em `/admin/calls` (`anthropic claude-fake-large suggest 500`): não há troca de destino depois do primeiro trecho.

**F2: por que os headers saem na hora (medido nesta máquina).** A mesma borda, copiada para a porta 18000 (que o antivírus não inspeciona), contra a porta 8000. O nome da rede é o do projeto do compose; o `MSYS_NO_PATHCONV=1` só é necessário no Git Bash do Windows:

```bash
NET=$(docker inspect -f '{{range $k,$v := .NetworkSettings.Networks}}{{$k}}{{end}}' "$(docker compose ps -q edge)")
MSYS_NO_PATHCONV=1 docker run -d --rm --name edge-probe-18000 --network "$NET" -p 18000:80 \
  -v "$PWD/edge/nginx.conf:/etc/nginx/conf.d/default.conf:ro" nginx:1.27-alpine
reset
fail '{"provider":"openai","mode":"error_500"}'; fail '{"provider":"anthropic","mode":"error_500"}'
for P in 18000 8000; do
  curl -s -o /dev/null -w "porta $P: HTTP %{http_code}, 1o byte %{time_starttransfer}s, total %{time_total}s\n" \
    -X POST localhost:$P/tickets/reply-suggestion -H "$H" -d "$TICKET"
done
reset
docker stop edge-probe-18000
```

Observado: `porta 18000: HTTP 200, 1o byte 0.005664s, total 6.455342s` e `porta 8000: HTTP 200, 1o byte 7.553889s, total 7.555445s`. Sem inspeção, o `200` chega na hora, e só o `event: error` vem depois de cerca de 6,5 s; pela 8000 desta máquina o antivírus segura os headers até chegar o corpo. Num fluxo normal, a mesma comparação dá 1o byte de 0,0049 s (18000) contra 1,03 s (8000).

**F3 assíncrona: falha com fila, em menos de 60 s.** Dois pedidos de um dia com os dois providers em `error_500` (sem nenhum relatório em andamento ou na fila antes: o trabalhador é um só, e um relatório anterior atrasaria a medição):

```bash
reset
fail '{"provider":"openai","mode":"error_500"}'; fail '{"provider":"anthropic","mode":"error_500"}'
T0=$(date +%s)
LOC1=$(curl -s -i -X POST localhost:8000/reports/topics -H "$H" -d '{"start": "2026-08-01", "end": "2026-08-01"}' | tr -d '\r' | sed -n 's/^[Ll]ocation: //p')
LOC2=$(curl -s -i -X POST localhost:8000/reports/topics -H "$H" -d '{"start": "2026-08-01", "end": "2026-08-01"}' | tr -d '\r' | sed -n 's/^[Ll]ocation: //p')
for LOC in "$LOC1" "$LOC2"; do
  [ -n "$LOC" ] || { echo "sem Location na resposta do pedido"; continue; }
  while true; do
    RESP=$(curl -s -w ' HTTP %{http_code}' "localhost:8000$LOC")
    case "$RESP" in *failed*|*'HTTP 303'*|*'HTTP 000'*) break ;; esac
    sleep 1
  done
  echo "$RESP  (a $(( $(date +%s) - T0 )) s do primeiro pedido)"
done
calls 12
reset
```

Observado: os dois pedidos terminam em `{"state":"failed","reason":"Relatório indisponível: nenhum modelo disponível no momento"} HTTP 200`, ambos a 7 s do primeiro pedido (medição em segundos inteiros, nesta máquina; 7,2 s e 7,4 s numa medição anterior com leitura mais fina; a diferença vem do `sleep 1` do laço e de o `date +%s` contar segundos inteiros, não do antivírus). `/admin/calls` tem só 6 chamadas `topics`, todas `500` (2 por destino: `claude-fake-large`, `gpt-fake-large`, `gpt-fake-mini`): o pedido da fila falhou na hora, sem chamar o provider de novo.

**F3: o mês inteiro, de ponta a ponta.** Provider em modo normal; o `202` sai na hora e o relatório chega a `done` em cerca de 5,6 min:

```bash
reset
RESP=$(curl -s -i -X POST localhost:8000/reports/topics -H "$H" -d '{"start": "2026-08-01", "end": "2026-08-31"}' -w '\n202 em %{time_total}s\n')
echo "$RESP"
LOCATION=$(echo "$RESP" | tr -d '\r' | sed -n 's/^[Ll]ocation: //p')
while true; do
  RESP=$(curl -s -w ' HTTP %{http_code}' "localhost:8000$LOCATION")
  echo "$RESP"
  case "$RESP" in *'HTTP 303'*|*failed*) break ;; esac
  sleep 30
done
curl -s -i "localhost:8000$LOCATION" | tr -d '\r' | sed -n '1p;/^location/p'
ID=${LOCATION##*/}
curl -s "localhost:8000/reports/topics/$ID" | head -c 300; echo
curl -s "localhost:8090/admin/calls?last=5000" | python -c 'import json,sys; c=[x for x in json.load(sys.stdin) if x["task"]=="topics"]; print(len(c), sorted({(x["model"],x["status"]) for x in c}))'
```

Observado: `202 Accepted` em 0,016 s, com `location: /reports/topics/status/<id>` e `retry-after: 5` (a borda os devolve em minúsculas); o status começa em `{"state":"pending"}` (uma fração de segundo, enquanto os tickets são lidos) ou já em `{"state":"running","progress":"0/5000"} HTTP 200` e avança em múltiplos de 150 (um lote por vez, cerca de 10 s cada) até `4950/5000`; então `HTTP 303`, com `location: /reports/topics/<id>`. O resultado é `200` com `{"start":"2026-08-01","end":"2026-08-31","total_tickets":5000,"topics":[{"topic":"Atraso na entrega","count":570,...`. A última linha mostra `34 [('claude-fake-large', 200)]`: 34 chamadas `topics`, todas `claude-fake-large` com `200`. O relatório ficou pronto 362 s depois do pedido nesta rodada, que consultava o status a cada 30 s (com consulta a cada 5 s, a medição anterior deu cerca de 335 s), então o tempo medido tem esse passo de erro.

As rotas que implementam estes modos estão em `app/helpdesk/main.py`:

```bash
grep -nE '^@app\.(get|post)' app/helpdesk/main.py
```

Observado: `/tickets/classification` e `/tickets/extraction` (funções comuns que devolvem o modelo de resposta, síncronas), `/tickets/reply-suggestion` (devolve `StreamingResponse`), e `/reports/topics` (`status_code=202`), `/reports/topics/status/{job_id}` e `/reports/topics/{job_id}` (a F3).
