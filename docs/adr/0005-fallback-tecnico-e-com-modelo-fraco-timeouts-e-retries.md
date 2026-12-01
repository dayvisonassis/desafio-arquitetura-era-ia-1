# 0005. Definir fallback técnico e com modelo fraco, timeouts e retries por capacidade

- Status: aceita
- Data: 2026-11-30
- Nível: solução

## Contexto

Quando um provider cai ou trava, nenhuma feature pode ficar pendurada nem terminar em `504` da borda (30 s sem byte), e a F1 tem de responder em até 15 s mesmo com o primário em `timeout`. Três perguntas precisam de resposta, e cada uma tem um lugar onde pode morar, o gateway ou a aplicação:

1. Quanto esperar por uma tentativa (timeout) e quantas tentativas fazer (retry, com backoff), sem que as camadas se multipliquem?
2. Para onde ir quando o primário falha: o `large` equivalente do outro provider (fallback técnico)?
3. Quando nenhum `large` responde, a feature responde com um `mini` (modelo fraco) ou falha de forma explícita? Esta é uma decisão de produto, feita feature por feature: "uma resposta pior é melhor que nenhuma, para quem consome esta feature?"

O provider simulado dá a evidência para a terceira: os `large` dos dois providers são equivalentes, e os `mini` são mais rápidos, mais baratos e piores em pelo menos uma tarefa.

## Opções consideradas

1. **Tudo no gateway** (timeout, retry, backoff, fallback técnico e modelo fraco, como cadeia de grupos de modelo do LiteLLM). A política inteira fica num arquivo (`gateway/config.yaml`), trocar modelo e trocar política são a mesma operação, e a aplicação não escreve código de resiliência. Paga: a decisão de produto "a F4 não usa `mini`" mora na configuração, não no código da feature (este ADR a registra).
2. **Gateway faz o fallback técnico; a aplicação decide o modelo fraco.** A decisão de produto fica legível no código da feature, mas a política passa a morar em dois lugares, com mais código e testes, e os tempos das duas camadas se somam.
3. **Tudo na aplicação.** Desfaz o motivo do gateway: a aplicação voltaria a conhecer destinos e chaves de provider.
4. **Os dois providers num só grupo de modelo.** O LiteLLM dividiria o tráfego normal entre os dois, e não haveria primário.

## Decisão

Opção 1: tudo no gateway, com dois guardas na aplicação.

### Onde mora cada mecanismo

| Mecanismo | Onde | Como |
|---|---|---|
| Timeout por tentativa | Gateway | `timeout` por destino em `gateway/config.yaml`; `stream_timeout: 5` nos três grupos `helpdesk-suggest*` (tempo máximo sem receber nada, até o primeiro trecho e entre trechos) |
| Retry e backoff | Gateway | `router_settings.retry_policy`: 1 retry em erro 500, 503 e 429, nenhum em timeout e nos demais erros; backoff exponencial do LiteLLM, que respeita `Retry-After` |
| Fallback técnico | Gateway | `router_settings.fallbacks`: o grupo `helpdesk-<cap>-alt` é o `large` equivalente no outro provider |
| Fallback com modelo fraco | Gateway | o grupo `helpdesk-<cap>-weak` (o `mini`) existe só onde a política diz `mini`; a `helpdesk-extract` não o tem |
| Timeout de segurança | Aplicação (`app/helpdesk/gateway.py`) | 28 s por chamada, abaixo dos 30 s da borda; 50 s só para `helpdesk-topics`, que roda fora da conexão da borda |
| Retries | Só no gateway | o cliente da aplicação usa `max_retries=0`: retries em duas camadas se multiplicariam |
| Tradução do resultado | Aplicação | `LanguageModelUnavailable` com o motivo (sem modelo, ou limite de uso) vira `503`, `429`, `event: error` ou `failed` conforme a feature |

A decisão sobre o modelo fraco mora no gateway, mas o código da aplicação só vê nomes lógicos: `grep -rE "gpt-fake|claude-fake" app/` não devolve nada.

### Tentativas e timeouts por capacidade

Cada destino recebe até 2 tentativas em `500`, `503` e `429` (a original e 1 retry), e 1 em timeout. O número máximo de tentativas por destino é, portanto, 2; com a cadeia inteira falhando em `500` a F1 faz 6 chamadas (3 destinos) e a F4 faz 4 (2 destinos). O provider simulado nunca devolve `503`: o retry dele decorre da configuração (`gateway/config.yaml`) e não se observa; em `/admin/calls` aparecem os de `500` e de `429`.

| Capacidade | Timeout por tentativa | Cadeia |
|---|---|---|
| `helpdesk-classify` (F1) | 4,5 s | `gpt-fake-large` → `claude-fake-large` → `claude-fake-mini` |
| `helpdesk-suggest` (F2) | 5 s sem receber nada no streaming (`stream_timeout`); 25 s em chamada sem streaming | `claude-fake-large` → `gpt-fake-large` → `gpt-fake-mini` |
| `helpdesk-topics` (F3) | 15 s | `claude-fake-large` → `gpt-fake-large` → `gpt-fake-mini` |
| `helpdesk-extract` (F4) | 5 s | `gpt-fake-large` → `claude-fake-large`; sem modelo fraco |

O primário da F1 e da F4 é da OpenAI, o da F2 e da F3 é da Anthropic: o fallback técnico sempre cruza para o outro provider. O modelo fraco é o `mini` do provider da alternativa (se o provider do primário cair inteiro e o `large` da alternativa também falhar, o `mini` do provider que ainda responde é o que sobra).

**O valor que mudou: o timeout da F1, de 5 s para 4,5 s por tentativa.** A escolha inicial foi 5 s. A conta que o requisito pede: com a F1 inteira em `timeout` (os dois providers), a cadeia tem 3 destinos e cada um gasta uma tentativa inteira, sem retry em timeout. Com 5 s, só a espera das três tentativas já soma 15 s, e com o tempo de rede e de processamento a resposta passa de 15 s, o limite do requisito. Com 4,5 s a espera soma 13,5 s, e o medido pela borda foi 13,63 s (`503`). O custo da troca: uma classificação saudável que leve mais de 4,5 s é cortada e refeita no outro provider; a classificação normal leva cerca de 1,1 s, então a margem é de 4 vezes.

**O custo do `error_429`.** Um `429` do provider é repetido (1 retry), e o LiteLLM espera mais uma vez depois da última tentativa antes de passar ao destino seguinte: cada destino em `429` custa cerca de 4 a 5,5 s. A F1 com os dois providers em `429` leva cerca de 14 s até o `503` (13,7 a 15,1 s medidos, 14,18 s abaixo; em algumas rodadas passa de 15 s), no limite de 15 s, mas o requisito de 15 s é para `timeout`, e o `503` vem bem abaixo dos 28 s do cliente e dos 30 s da borda: nenhuma feature termina em `504`. A cadeia em `429` faz 2 tentativas por destino (6 na F1), sem multiplicação.

### Modelo fraco, feature por feature

A evidência vem de `tools/compare_models.py`, que chama o provider simulado direto, nos dois providers e nos dois tamanhos, com a mesma mensagem que a aplicação manda (`TASK: <tarefa>` na primeira linha). Amostra: classificação e extração nos 400 primeiros tickets, tópicos em 3 lotes de 150 (a partir dos tickets 0, 1500 e 3000), sugestão em 30 tickets. Os dois `large` dão a mesma saída em todas as tarefas (400/400, 400/400, 3/3 e 30/30), então o fallback técnico não muda o resultado. O provider é determinístico: a saída depende só do tamanho do modelo e do conteúdo. A amostra de 400 é representativa: nos 5.000 tickets, o `mini` difere em 1.533 (30,7%), erra o pedido em 717 (14,3%) e perde o produto em 953 (19,1%), contra 30,2%, 14,2% e 18,8% nos 400. Os números dos 5.000 tickets vêm do mesmo script com a amostra inteira (`python tools/compare_models.py --classify-sample 5000 --suggest-sample 1`, cerca de 31 minutos nesta máquina; o `--suggest-sample 1` só encurta a parte da sugestão, que é lenta): `classify` idêntico ao `large` em 5000/5000, e `extract` com `mini` diferente em 1533/5000 (30,7%), pedido errado em 717/5000 (14,3%, os 717 no formato `#NNNNNN`) e produto perdido em 953/5000 (19,1%), nos dois providers.

| Feature | Evidência `mini` × `large` (provider simulado) | A pergunta: uma resposta pior é melhor que nenhuma? | Sem nenhum `large` |
|---|---|---|---|
| F1 classificar | Idêntico ao `large` em 400/400 tickets, nos dois providers | Sim: a resposta do `mini` é a mesma | Responde com `claude-fake-mini` |
| F2 sugerir resposta | O `mini` tem 44% do tamanho do `large` (1.064 contra 2.429 caracteres, média de 30 tickets); difere em 30/30 | Sim: o atendente lê e edita o texto antes de enviar; uma sugestão menor ainda poupa o começo do zero | Responde com `gpt-fake-mini` |
| F3 relatório | Idêntico ao `large` em 3/3 lotes de 150, nos dois providers | Sim: o relatório sai igual nos lotes medidos, e a alternativa é nenhum relatório | Responde com `gpt-fake-mini` |
| F4 extrair dados | Difere em 121/400 (30,2%); pedido errado em 57/400 (14,2%), todos no formato `#NNNNNN`; produto perdido (nulo) em 75/400 (18,8%) | Não: a saída alimenta uma automação sem revisão humana, e um pedido errado e bem formatado passa na validação e gera uma troca errada, com frete, estoque e cliente | Falha: `503` explícito, sem modelo fraco |

Cada feature, em detalhe:

#### F1 Classificar ticket

- **Decisão:** responde com o `claude-fake-mini` quando nenhum `large` responde.
- **A pergunta** ("uma resposta pior é melhor que nenhuma, para quem consome?"): sim, porque a resposta do `mini` não é pior. O cliente espera a confirmação na tela, e a saída é curta e de valores fixos.
- **Evidência:** o `mini` é idêntico ao `large` em 400/400 tickets, nos dois providers.

#### F2 Sugerir resposta

- **Decisão:** responde com o `gpt-fake-mini` quando nenhum `large` responde.
- **A pergunta:** sim. O atendente lê e edita o texto antes de enviar, e uma sugestão menor ainda poupa o começo do zero. A decisão é por tolerância do consumidor, não por equivalência provada.
- **Evidência:** o `mini` tem 44% do tamanho do `large` (1.064 contra 2.429 caracteres, média de 30 tickets) e difere em 30/30. A medida é de tamanho, não de qualidade do texto (fora de escopo do desafio).

#### F3 Relatório de temas

- **Decisão:** responde com o `gpt-fake-mini` quando nenhum `large` responde.
- **A pergunta:** sim. O relatório sai igual nos lotes medidos, e a alternativa é nenhum relatório para o painel interno. A decisão também é por tolerância do consumidor.
- **Evidência:** o `mini` é idêntico ao `large` em 3/3 lotes de 150, nos dois providers. A medida cobre 3 lotes dos 34 do mês, não os 34.

#### F4 Extrair dados do pedido

- **Decisão:** falha de forma explícita (`503`), sem modelo fraco.
- **A pergunta:** não. A saída alimenta uma automação sem revisão humana, e um pedido errado e bem formatado passa na validação e gera uma troca errada, com frete, estoque e cliente.
- **Evidência:** o `mini` difere em 121/400 (30,2%), erra o pedido em 57/400 (14,2%, todos no formato `#NNNNNN`) e perde o produto (nulo) em 75/400 (18,8%). Nos 57 casos de pedido errado, o `large` achou o pedido e o `mini` devolveu outro número (o da nota fiscal), então a validação de formato da aplicação não os pega. Por isso a defesa da F4 é não chamar o `mini`, e não validar depois.

Limites da evidência: a F3 foi medida em 3 lotes dos 34 do mês, não nos 34, e a F2 foi medida em tamanho, não em qualidade do texto (que o desafio põe fora de escopo). A decisão de F2 e F3 é por tolerância do consumidor, não por equivalência provada.

### A cadeia da F2, encadeada

O LiteLLM v1.102.1 tem uma limitação em streaming: quando o destino falha na leitura do stream, antes do primeiro trecho, o roteador avança um único destino da lista de fallbacks. Isso acontece quando o provider manda o `200` na hora e só atrasa os trechos (`slow`): o `stream_timeout` estoura durante a leitura. Com a cadeia declarada como uma lista (`helpdesk-suggest: [helpdesk-suggest-alt, helpdesk-suggest-weak]`), se o segundo destino também falha na leitura o roteador desiste em vez de ir ao `mini`.

O experimento (repetido ao escrever este ADR, com os dois `large` em `slow`, pela borda) reproduziu a limitação: a F2 respondeu `200` só com `event: error` em 10,5 s, e o `/admin/calls` mostrou apenas as chamadas aos dois `large`, cortadas aos 5 s, sem nenhuma chamada ao `mini`.

A resolução está na configuração do gateway, sem código novo: encadear a cadeia um passo por grupo, `helpdesk-suggest: [helpdesk-suggest-alt]` e `helpdesk-suggest-alt: [helpdesk-suggest-weak]`. Cada falha avança um destino, e o mesmo experimento passa a terminar no `mini`. A mudança não multiplica tentativas (a F2 com tudo em `429` continua em 6 chamadas) e não muda a ordem em nenhum outro modo de falha. As cadeias de F1, F3 e F4 não precisaram dela: o limite é do streaming, e as outras três chamam sem streaming.

O efeito "os dois `large` fora, então o `mini`" vale também para provider lento, e foi medido nas quatro features, com os dois `large` em `slow` (pela borda):

| Feature | Com os dois `large` lentos |
|---|---|
| F1 | `200` em 9,46 s, respondida pelo `claude-fake-mini` |
| F2 | `200`, primeiro trecho em 10,48 s, total 12,46 s, termina em `event: end`, respondida pelo `gpt-fake-mini` |
| F3 (um dia) | `303` (pronto) em cerca de 34 s, pelo `gpt-fake-mini` |
| F4 | `503` em 10,11 s: a F4 não tem modelo fraco, e as chamadas aos dois `large` aparecem sem status nem duração, cortadas pelo gateway no timeout |

Nenhuma terminou em `504`.

### O contrato da F2 antes do primeiro trecho

A rota devolve o `200` antes de o modelo gerar o primeiro trecho (ADR 0004). Por isso, quando nenhum modelo responde ou a chave da aplicação é recusada antes do primeiro trecho, a F2 não devolve `503` nem `429`: devolve `200` com `Content-Type: text/event-stream` e só um `event: error` com `message` (`Sugestão indisponível: nenhum modelo disponível no momento`, ou `Limite de uso de IA da aplicação atingido`), sem nenhum `chunk`. Nas outras features o contrato não mudou: `503` (F1 e F4), `failed` com `reason` (F3), `429` para o limite de uso (na F1 e na F4).

## Consequências

- **Melhor:** um lugar só para política (`gateway/config.yaml`); trocar modelo e trocar política são a mesma operação; a aplicação não conhece destinos nem chaves; nenhuma feature fica pendurada nem termina em `504`; a F1 sai da falha total em 13,6 s.
- **Pior:** a decisão de produto "a F4 não usa `mini`" fica na configuração, não no código da feature; mexer na cadeia da F4 exige reler este ADR. A F2 tem duas entradas de fallback encadeadas em vez de uma lista, e quem reverter para a lista reintroduz a limitação do streaming (o comentário no `gateway/config.yaml` diz por quê).
- **A vigiar:** o timeout da F1 (4,5 s) é uma escolha que casa com o provider simulado, que responde em cerca de 1,1 s; um provider real mais lento pede reler a conta dos 15 s. O custo do `429` (cerca de 4 a 5,5 s por destino) vale para qualquer capacidade com a cadeia inteira em `429`.
- **Se o provider real mudar:** a política com modelo fraco deve ser reavaliada com `tools/compare_models.py` contra os modelos novos; ele só prova o que o provider simulado faz.

## Evidência

O provider simulado em modo normal no começo e no fim de cada bloco. O antivírus do host segura respostas *chunked* na porta 8000 (medido aqui). Essa espera acontece enquanto o modelo gera: o primeiro trecho da F2 muda cerca de 0,2 s (1,08 s contra 0,90 s noutra porta) e os cenários limitados pelo `stream_timeout` não mudam; só uma resposta em streaming que falha antes do primeiro trecho pode aparecer com até cerca de 1 s a mais. As respostas com `Content-Length` (F1, F4, F3) não são atrasadas. Preparação (a mesma do ADR 0004; o `f2` é o da evidência dela):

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

**Onde moram os mecanismos.**

```bash
grep -nE "^ +(timeout|stream_timeout):|Retries:|num_retries|^    - helpdesk" gateway/config.yaml
grep -n "max_retries" app/helpdesk/gateway.py
grep -rE "gpt-fake|claude-fake|FAKE_OPENAI_KEY|FAKE_ANTHROPIC_KEY" app/ | wc -l
```

Observado: `timeout: 4.5` nos três grupos `helpdesk-classify*`; `timeout: 25` com `stream_timeout: 5` nos três `helpdesk-suggest*`; `timeout: 15` nos `helpdesk-topics*`; `timeout: 5` nos dois `helpdesk-extract*`; `num_retries: 0`; `InternalServerErrorRetries`, `ServiceUnavailableErrorRetries` e `RateLimitErrorRetries` em 1, `TimeoutErrorRetries` em 0; as quatro cadeias de `fallbacks` (a da F2 em duas entradas); `max_retries=0` no cliente da aplicação; e `0` na contagem de nomes de modelo e chaves em `app/`.

**Modelo fraco: a comparação `large` × `mini`.** Chama o provider simulado direto, com as chaves `FAKE_*` do `.env` (nunca impressas); leva cerca de 4 minutos:

```bash
curl -s -o /dev/null -X POST localhost:8090/admin/reset && python tools/compare_models.py
```

Observado (227 s):

```
== classify (classificação) ==
  amostra: 400 tickets
  openai: mini difere do large em 0/400 (0.0%)
  anthropic: mini difere do large em 0/400 (0.0%)
  os dois large dão a mesma saída: 400/400 (100.0%)

== extract (extração do pedido) ==
  amostra: 400 tickets
  openai: mini difere do large em 121/400 (30.2%)
    pedido errado (mini com número diferente do large): 57/400 (14.2%); no formato '#' + 6 dígitos: 57/57
    pedido perdido (large com número, mini nulo): 0/400 (0.0%)
    produto perdido (large com produto, mini nulo): 75/400 (18.8%)
  anthropic: (os mesmos números)
  os dois large dão a mesma saída: 400/400 (100.0%)

== topics (relatório de temas), lotes de 150 a partir dos tickets 0, 1500, 3000 ==
  amostra: 3 lotes
  openai: mini difere do large em 0/3 (0.0%)
  anthropic: mini difere do large em 0/3 (0.0%)
  os dois large dão a mesma saída: 3/3 (100.0%)

== suggest (sugestão de resposta) ==
  amostra: 30 tickets
  openai: mini difere do large em 30/30 (100.0%)
    tamanho médio: large 2429 caracteres, mini 1064 caracteres (44% do large)
  anthropic: (os mesmos números)
  os dois large dão a mesma saída: 30/30 (100.0%)
```

(A saída real imprime o bloco do `anthropic` por extenso, idêntico ao do `openai`; está resumido aqui só para encurtar o ADR.)

**F1 e F4 sem nenhum `large` (os dois em `error_500`).**

```bash
reset
fail '{"provider":"openai","model":"gpt-fake-large","mode":"error_500"}'
fail '{"provider":"anthropic","model":"claude-fake-large","mode":"error_500"}'
curl -s -X POST localhost:8000/tickets/classification -H "$H" -d "$TICKET" -w '\nF1 HTTP %{http_code} em %{time_total}s\n'
calls 5
reset
fail '{"provider":"openai","model":"gpt-fake-large","mode":"error_500"}'
fail '{"provider":"anthropic","model":"claude-fake-large","mode":"error_500"}'
curl -s -X POST localhost:8000/tickets/extraction -H "$H" -d "$TICKET" -w '\nF4 HTTP %{http_code} em %{time_total}s\n'
calls 4
reset
```

Observado: F1 `200` com `{"ticket_id":"TK-00042","category":"delivery","priority":"high"}` em 5,24 s; `/admin/calls` mostra `gpt-fake-large` 500 duas vezes, `claude-fake-large` 500 duas vezes e `claude-fake-mini` 200: 2 tentativas por destino e a resposta do `mini`. F4 `503` com `Extração indisponível: nenhum modelo com a precisão exigida está disponível` em 4,44 s; `/admin/calls` mostra só 4 chamadas, 2 em cada `large`, todas `500`, e nenhuma ao `mini`.

**Primário em `timeout` (F1): fallback técnico, 1 tentativa por timeout.**

```bash
fail '{"provider":"openai","model":"gpt-fake-large","mode":"timeout"}'
curl -s -X POST localhost:8000/tickets/classification -H "$H" -d "$TICKET" -w '\nF1 HTTP %{http_code} em %{time_total}s\n'
calls 2
reset
```

Observado: `200` em 5,63 s; `/admin/calls`: `gpt-fake-large` com status `504` (1 tentativa, cortada) e `claude-fake-large` `200`. 4,5 s de timeout mais cerca de 1,1 s no outro provider.

**F1 com tudo em `timeout`: o valor de 4,5 s.**

```bash
fail '{"provider":"openai","mode":"timeout"}'; fail '{"provider":"anthropic","mode":"timeout"}'
curl -s -X POST localhost:8000/tickets/classification -H "$H" -d "$TICKET" -w '\nF1 HTTP %{http_code} em %{time_total}s\n'
calls 3
reset
```

Observado: `503` com `Classificação indisponível: nenhum modelo disponível no momento` em 13,63 s (3 tentativas de 4,5 s, mais cerca de 0,1 s de processamento), abaixo dos 15 s; uma chamada em cada um de `gpt-fake-large`, `claude-fake-large` e `claude-fake-mini`, todas `504`. Com 5 s por tentativa seriam 15 s só de espera.

**O custo do `error_429` (F1 com os dois providers em `429`).**

```bash
fail '{"provider":"openai","mode":"error_429"}'; fail '{"provider":"anthropic","mode":"error_429"}'
curl -s -X POST localhost:8000/tickets/classification -H "$H" -d "$TICKET" -w '\nF1 HTTP %{http_code} em %{time_total}s\n'
calls 8
reset
```

Observado: `503` com a mesma mensagem de falta de modelo em 14,18 s (outra rodada deu 15,05 s: o tempo varia de 13,7 a 15,1 s; algumas rodadas passam de 15 s, e o requisito de 15 s é para `timeout`); `/admin/calls` mostra 6 chamadas `429` (2 em cada destino: `gpt-fake-large`, `claude-fake-large`, `claude-fake-mini`), cerca de 4,7 s por destino.

**F2 com os dois `large` lentos: a cadeia encadeada chega ao `mini`.**

```bash
reset
fail '{"provider":"openai","model":"gpt-fake-large","mode":"slow"}'
fail '{"provider":"anthropic","model":"claude-fake-large","mode":"slow"}'
f2
calls 3
reset
```

Observado: `1o trecho em 10.77 s; total 12.77 s; 267 trechos; eventos: ['event: end']`, e em `/admin/calls`: `anthropic claude-fake-large suggest 200 5021`, `openai gpt-fake-large suggest 200 5010` (as duas cortadas aos cerca de 5 s) e `openai gpt-fake-mini suggest 200 2284`.

**F2 com os dois `large` lentos: a limitação do LiteLLM, reproduzida com a cadeia numa lista só (opcional).** Em `gateway/config.yaml`, troque as duas linhas de `helpdesk-suggest` e `helpdesk-suggest-alt` por `- helpdesk-suggest: [helpdesk-suggest-alt, helpdesk-suggest-weak]` e reinicie só o gateway:

```bash
docker compose restart gateway && docker compose up -d --wait gateway
reset
fail '{"provider":"openai","model":"gpt-fake-large","mode":"slow"}'
fail '{"provider":"anthropic","model":"claude-fake-large","mode":"slow"}'
curl -sN -i -X POST localhost:8000/tickets/reply-suggestion -H "$H" -d "$TICKET" -w '\nem %{time_total}s\n'
calls 4
reset
git checkout -- gateway/config.yaml
docker compose restart gateway && docker compose up -d --wait gateway
```

Observado (com a lista): `HTTP/1.1 200 OK` e só `event: error` com `Sugestão indisponível: nenhum modelo disponível no momento` em 10,52 s (com até cerca de 1 s do antivírus do host, por falhar antes do primeiro trecho); `/admin/calls` com as duas chamadas aos `large` (cada uma `200`, cortada aos cerca de 5 s) e nenhuma ao `mini`. Depois do `git checkout`, o bloco anterior volta a terminar no `mini`.

**F1, F4 e F3 com os dois `large` lentos.**

```bash
slowboth() { reset; fail '{"provider":"openai","model":"gpt-fake-large","mode":"slow"}'; fail '{"provider":"anthropic","model":"claude-fake-large","mode":"slow"}'; }
slowboth
curl -s -X POST localhost:8000/tickets/classification -H "$H" -d "$TICKET" -w '\nF1 HTTP %{http_code} em %{time_total}s\n'
calls 3
slowboth
curl -s -X POST localhost:8000/tickets/extraction -H "$H" -d "$TICKET" -w '\nF4 HTTP %{http_code} em %{time_total}s\n'
calls 2
slowboth
T0=$(date +%s)
LOC=$(curl -s -i -X POST localhost:8000/reports/topics -H "$H" -d '{"start": "2026-08-01", "end": "2026-08-01"}' | tr -d '\r' | sed -n 's/^[Ll]ocation: //p')
while true; do
  RESP=$(curl -s -w ' HTTP %{http_code}' "localhost:8000$LOC")
  case "$RESP" in *'HTTP 303'*|*failed*) break ;; esac
  sleep 2
done
echo "F3: $RESP (a $(( $(date +%s) - T0 )) s)"
calls 3
reset
```

Observado: F1 `200` em 9,46 s, com `claude-fake-mini` `200` depois de uma chamada sem resposta a cada `large`; F4 `503` em 10,11 s, com as duas chamadas aos `large` sem status nem duração (cortadas pelo gateway) e nenhuma ao `mini`; F3 `HTTP 303` a 34 s, com `/admin/calls` mostrando uma chamada sem resposta a cada `large` e `openai gpt-fake-mini topics 200` (2703 ms).

**F2 com tudo em `error_429`: a cadeia encadeada não multiplica tentativas.**

```bash
reset
fail '{"provider":"openai","mode":"error_429"}'; fail '{"provider":"anthropic","mode":"error_429"}'
curl -sN -X POST localhost:8000/tickets/reply-suggestion -H "$H" -d "$TICKET" -w '\nem %{time_total}s\n'
calls 6
reset
```

Observado: `200` só com `event: error` e `Sugestão indisponível: nenhum modelo disponível no momento`, em 15,19 s (cerca de 5 s por destino: 15,19 s ÷ 3 destinos, com até cerca de 1 s do antivírus do host, porque a resposta falha antes do primeiro trecho; a F1, sem esse atraso, deu cerca de 4,7 s). `/admin/calls` mostra 6 chamadas `429`: 2 em `claude-fake-large`, 2 em `gpt-fake-large` e 2 em `gpt-fake-mini`. São as mesmas 6 que a cadeia em lista fazia (medido antes da mudança): a cadeia encadeada não multiplica tentativas.
