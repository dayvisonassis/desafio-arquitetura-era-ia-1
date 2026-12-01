# 0006. Governar o uso de IA com chaves virtuais, orçamentos e limites no gateway

- Status: aceita
- Data: 2026-11-30
- Nível: solução

## Contexto

O requisito 5 pede governança no gateway: pelo menos uma chave com orçamento e uma com limite de requisições, criadas sem passo manual, e a requisição fora do limite recusada pelo gateway antes de chegar ao provider, de modo que o número de chamadas em `/admin/calls` não aumente com as recusadas. O teto de gasto da aplicação é uma decisão corporativa (ADR 0001); este ADR decide como ele e o limite de requisições são impostos, como a aplicação reconhece a recusa e o que cada feature devolve ao cliente quando acontece.

Dois fatos pesam:

- O orçamento só funciona se o gateway souber o preço do modelo. Sem preço o custo sai zero e o orçamento nunca estoura.
- A chave da aplicação pode receber `429` por dois motivos diferentes: o gateway recusou a chave (orçamento ou limite de requisições), ou o provider devolveu `429` e a cadeia inteira se esgotou. O primeiro é "limite de uso" (a resposta certa é `429`), o segundo é "sem modelo" (`503`; ADR 0005).

## Opções consideradas

1. **Chaves virtuais no gateway** (orçamento, janela de tempo e limite de requisições por minuto na própria chave), com os preços declarados em cada destino. A recusa acontece antes de qualquer provider ser chamado. Paga: o LiteLLM precisa de um banco (ADR 0008) e de um serviço que crie as chaves (ADR 0009).
2. **Limites na aplicação** (contador de gasto e de requisições no `app`). A aplicação passaria a conhecer preços e a manter estado que sobrevive a reinício, e a recusa só valeria para quem passa por ela.
3. **Uma chave por feature, cada uma com seu orçamento.** Controle mais fino, mas as quatro features dividem um teto só (ADR 0001) e o desafio pede o teto da aplicação.

Para a aplicação reconhecer a recusa da própria chave:

- **a.** Pelo status `429` sozinho. Errado: o provider em `error_429` também termina em `429`.
- **b.** Pelo `error.type` sozinho. Errado: com os destinos todos em `429` o gateway devolve `429` com `type` `throttling_error`, o mesmo da recusa por limite de requisições.
- **c.** Pelo `error.type` mais o prefixo da mensagem. Os dois casos têm mensagens diferentes (abaixo), e o teste da suíte de resiliência cobre os dois.

## Decisão

Opção 1, com o reconhecimento pela opção c. Cada mecanismo e onde mora:

| Mecanismo | Onde | Como |
|---|---|---|
| Orçamento e limite de requisições | Gateway | Chaves virtuais criadas pelo `gateway-keys` (ADR 0009) |
| Preços | Gateway | `input_cost_per_token` e `output_cost_per_token` em cada destino de `gateway/config.yaml`, com os valores do README do provider simulado |
| Reconhecer a recusa da própria chave | Aplicação (`app/helpdesk/gateway.py`, `_is_key_refusal`) | `429` e (`type` `budget_exceeded`, ou `type` `throttling_error` com a mensagem começando em `Rate limit exceeded for api_key`) |
| O que o cliente recebe | Aplicação (`main.py` e as features) | `LanguageModelUnavailable` com o motivo `usage_limit` |

**As três chaves** (todas restritas por capacidade; a aplicação nunca vê as de demonstração):

| Chave | Valor (`.env.example`) | Capacidades | Orçamento | Limite |
|---|---|---|---|---|
| Aplicação (`helpdesk-app`) | `HELPDESK_GATEWAY_KEY` | as quatro (`helpdesk-classify`, `-suggest`, `-topics`, `-extract`) | US$ 20 por 30 dias (ADR 0001) | 120 requisições por minuto |
| Demonstração de orçamento (`demo-orcamento`) | `GOVERNANCE_BUDGET_KEY` | `helpdesk-classify` | US$ 0,0001: a primeira chamada passa e a seguinte é recusada | nenhum |
| Demonstração de limite (`demo-limite`) | `GOVERNANCE_RPM_KEY` | `helpdesk-classify` | nenhum | 1 requisição por minuto |

O limite de 120 requisições por minuto é um valor de proteção, bem acima do uso normal (a F3 faz uma chamada por lote, em sequência, cerca de 6 por minuto), e não foi derivado de uma carga real. As chaves de demonstração existem só para o roteiro do README: elas esgotam em segundos, sem gastar o teto real da aplicação, e chamam o gateway direto na porta 4000.

**Preços declarados.** Por 1M de tokens, entrada e saída (US$): `gpt-fake-large` 2,50 e 10,00; `gpt-fake-mini` 0,15 e 0,60; `claude-fake-large` 3,00 e 15,00; `claude-fake-mini` 0,80 e 4,00, cada um no bloco do destino. Trocar o modelo de um destino exige trocar também o preço (ADR 0003).

**A janela.** `budget_duration: "30d"` na chave da aplicação. O LiteLLM alinha o fim da janela ao dia 1 do mês seguinte, então o primeiro `budget_reset_at` pode estar a menos de 30 dias. Atualizar a chave não zera o gasto nem a janela (ADR 0009).

**A recusa não chega ao provider.** O gateway confere orçamento e limite antes de escolher um destino. Por isso a chamada recusada não aparece em `/admin/calls`.

**Como a aplicação distingue as recusas.** Mensagens observadas no gateway (v1.102.1):

- orçamento: `429`, `type` `budget_exceeded`, mensagem `Budget has been exceeded! Key=...`;
- limite de requisições: `429`, `type` `throttling_error`, mensagem `Rate limit exceeded for api_key: ...`, e o header `retry-after: 60`;
- provider em `429` em todos os destinos: `429` com `type` `throttling_error`, mas com mensagem `litellm.RateLimitError ...`. Para a aplicação isso é falta de modelo, não recusa da chave.

**O que cada feature devolve quando a chave da aplicação é recusada:**

| Feature | Resposta pela borda |
|---|---|
| F1 Classificar | `429` `{"detail": "Limite de uso de IA da aplicação atingido"}` |
| F2 Sugerir resposta | `200` `text/event-stream` só com `event: error` e `message` `Limite de uso de IA da aplicação atingido` (o `200` já saiu quando a recusa chega; ADR 0004), sem nenhum `chunk` |
| F3 Relatório de temas | `202` no pedido; o status chega a `{"state": "failed", "reason": "Limite de uso de IA da aplicação atingido"}` na hora |
| F4 Extrair dados | `429` `{"detail": "Limite de uso de IA da aplicação atingido"}` |

Outros `4xx` do gateway (por exemplo, uma chave inválida) são defeito, não indisponibilidade: na F1 e na F4 continuam saindo como `500`; na F2 a exceção é capturada dentro do stream e vira `200` com `event: error` `A geração foi interrompida` (`app/helpdesk/main.py`); na F3 o pedido chega a `failed` com `Falha interna ao gerar o relatório` (`app/helpdesk/report.py`).

## Consequências

- **Melhor:** o limite vale para qualquer cliente do gateway e não depende de a aplicação funcionar; as recusas são baratas (nenhuma chamada ao provider) e demonstráveis; a aplicação traduz a recusa num contrato por feature, sem importar o gateway.
- **Pior:** o reconhecimento depende do texto de uma mensagem (`Rate limit exceeded for api_key`) e do `type` do LiteLLM; uma versão nova da imagem pode mudá-los. Isso é contido por dois fatos: a imagem está fixa em `v1.102.1` e o teste de resiliência do `429` cobre os dois casos, então uma mudança aparece como teste vermelho, e não como `503` no lugar de `429`. A F2 troca o `429` em JSON por `200` com `event: error` (ADR 0004). O limite é por chave, não por usuário do helpdesk (autenticação de usuários está fora do escopo).
- **A vigiar:** o preço no `config.yaml` de cada destino (sem ele, o gasto sai zero); a janela de 30 dias; o primeiro `budget_reset_at`, que pode vir antes de 30 dias.

## Evidência

Com o stack no ar, na raiz do repositório. Os blocos de recusa seguem o roteiro do README ("Roteiro de governança"); este ADR acrescenta a chave da aplicação e o contraste com o `429` do provider.

**As chaves.**

```bash
docker compose exec -T gateway-db psql -U litellm -d litellm -c 'select key_alias, models, max_budget, budget_duration, rpm_limit from "LiteLLM_VerificationToken" order by key_alias' </dev/null
```

Observado: `demo-limite` com `{helpdesk-classify}` e `rpm_limit` 1; `demo-orcamento` com `{helpdesk-classify}` e `max_budget` 0,0001; `helpdesk-app` com as quatro capacidades, `max_budget` 20, `budget_duration` `30d` e `rpm_limit` 120.

**Recusa por orçamento e por limite de requisições, sem chamada nova no provider.**

```bash
contar() { curl -s "localhost:8090/admin/calls?last=5000" | grep -o '"ts"' | wc -l; }
docker compose run --rm -T gateway-keys </dev/null
curl -s -X POST localhost:8090/admin/reset -o /dev/null
echo "chamadas no inicio: $(contar)"
BODY='{"model": "helpdesk-classify", "messages": [{"role": "user", "content": "TASK: classify\nMeu pedido atrasou."}]}'
curl -s -o /dev/null -w "1a chamada: HTTP %{http_code}\n" localhost:4000/v1/chat/completions -H "Authorization: Bearer sk-demo-budget-0001" -H "Content-Type: application/json" -d "$BODY"
echo "chamadas depois da 1a: $(contar)"
curl -s -w "\n2a chamada: HTTP %{http_code}\n" localhost:4000/v1/chat/completions -H "Authorization: Bearer sk-demo-budget-0001" -H "Content-Type: application/json" -d "$BODY"
echo "chamadas depois da recusa: $(contar)"
curl -s -o /dev/null -w "1a chamada: HTTP %{http_code}\n" localhost:4000/v1/chat/completions -H "Authorization: Bearer sk-demo-rpm-0001" -H "Content-Type: application/json" -d "$BODY"
echo "chamadas depois da 1a: $(contar)"
curl -s -i localhost:4000/v1/chat/completions -H "Authorization: Bearer sk-demo-rpm-0001" -H "Content-Type: application/json" -d "$BODY" | tr -d '\r' | grep -iE "^HTTP|retry-after|^\{"
echo "chamadas depois da recusa: $(contar)"
```

Observado: `chamadas no inicio: 0`; na recusa por orçamento, a 1a chamada devolve `200` (total 1) e a 2a devolve `429` com `"type":"budget_exceeded"` e `Current cost: 0.00013249999999998896, Max budget: 0.0001` (total continua 1); na recusa por limite, a 1a chamada devolve `200` (total 2) e a 2a devolve `HTTP/1.1 429 Too Many Requests` com `retry-after: 60` e `"message":"Rate limit exceeded for api_key: ... Limit type: requests. Current limit: 1, Remaining: 0 ..."`, `"type":"throttling_error"` (total continua 2). A janela do limite não é zerada ao recriar a chave: se a chave `sk-demo-rpm-0001` foi usada no último minuto, espere 1 minuto antes do bloco.

**O que cada feature devolve quando a chave da aplicação é recusada.** O bloco primeiro faz uma chamada da F1 (para a chave ter gasto: o LiteLLM recusa quando o gasto alcança o teto, e numa chave nova o gasto é zero), depois baixa o teto da chave da aplicação para US$ 0,0001, chama as quatro features pela borda e restaura a chave com o `gateway-keys` no fim do mesmo bloco. Por raciocínio (o bloco não imprime isso), ele vale também numa chave nova, com gasto zero: o provider conta `ceil(caracteres / 4)` sobre `TASK: classify` e o texto do ticket (77 caracteres, 20 tokens de entrada) e a saída tem 11 tokens, o que custa cerca de US$ 0,00016 nos preços do `gpt-fake-large`, acima do teto de US$ 0,0001:

```bash
H='Content-Type: application/json'
TICKET='{"ticket_id": "TK-00042", "text": "Meu pedido #481516 ainda nao chegou, entrega atrasada, urgente"}'
contar() { curl -s "localhost:8090/admin/calls?last=5000" | grep -o '"ts"' | wc -l; }
curl -s -o /dev/null -X POST localhost:8000/tickets/classification -H "$H" -d "$TICKET"
sleep 20
curl -s -X POST localhost:8090/admin/reset -o /dev/null
curl -s -o /dev/null -w "update: HTTP %{http_code}\n" localhost:4000/key/update -H "Authorization: Bearer sk-gateway-master-0001" -H "$H" -d '{"key": "sk-helpdesk-app-0001", "max_budget": 0.0001}'
curl -s -X POST localhost:8000/tickets/classification -H "$H" -d "$TICKET" -w '\nF1 HTTP %{http_code}\n'
curl -s -X POST localhost:8000/tickets/extraction -H "$H" -d "$TICKET" -w '\nF4 HTTP %{http_code}\n'
curl -sN -i -X POST localhost:8000/tickets/reply-suggestion -H "$H" -d "$TICKET" | tr -d '\r'
LOC=$(curl -s -i -X POST localhost:8000/reports/topics -H "$H" -d '{"start": "2026-08-01", "end": "2026-08-01"}' | tr -d '\r' | sed -n 's/^[Ll]ocation: //p')
sleep 3; curl -s "localhost:8000$LOC" -w '\nF3 HTTP %{http_code}\n'
echo "chamadas no provider: $(contar)"
# restauração: o gateway-keys converge a chave da aplicação para os valores do ADR 0001, mantendo o gasto
docker compose run --rm -T gateway-keys </dev/null
curl -s -X POST localhost:8000/tickets/classification -H "$H" -d "$TICKET" -w '\nF1 HTTP %{http_code}\n'
curl -s -X POST localhost:8090/admin/reset -o /dev/null
```

Observado: `update: HTTP 200`; F1 e F4 devolvem `{"detail":"Limite de uso de IA da aplicação atingido"}` com `HTTP 429`; a F2 devolve `HTTP/1.1 200 OK`, `Content-Type: text/event-stream` e só `event: error` com `data: {"ticket_id": "TK-00042", "message": "Limite de uso de IA da aplicação atingido"}`; a F3 aceita o pedido e o status devolve `{"state":"failed","reason":"Limite de uso de IA da aplicação atingido"}` com `HTTP 200`; `chamadas no provider: 0`; depois do `gateway-keys` (`Chave da aplicação já existia: limites atualizados, gasto preservado.`), a F1 volta a `HTTP 200`.

**Um `429` do provider não é recusa da chave.** Com os dois providers em `error_429`, a F1 devolve `503`, não `429`:

```bash
H='Content-Type: application/json'
TICKET='{"ticket_id": "TK-00042", "text": "Meu pedido #481516 ainda nao chegou, entrega atrasada, urgente"}'
fail() { curl -s -o /dev/null -X POST localhost:8090/admin/failures -H "$H" -d "$1"; }
curl -s -X POST localhost:8090/admin/reset -o /dev/null
fail '{"provider":"openai","mode":"error_429"}'; fail '{"provider":"anthropic","mode":"error_429"}'
curl -s -X POST localhost:8000/tickets/classification -H "$H" -d "$TICKET" -w '\nF1 HTTP %{http_code} em %{time_total}s\n'
curl -s "localhost:8090/admin/calls?last=6" | python -c 'import json,sys; [print(c["provider"], c["model"], c["task"], c["status"]) for c in reversed(json.load(sys.stdin))]'
curl -s -X POST localhost:8090/admin/reset -o /dev/null
```

Observado: `{"detail":"Classificação indisponível: nenhum modelo disponível no momento"}` com `HTTP 503` em 13,69 s na execução do bloco (15,05 s em outra rodada; o `429` custa cerca de 4 a 5,5 s por destino e o total varia entre rodadas; ADR 0005), e seis chamadas `429` em `/admin/calls`: duas em cada destino da F1 (`gpt-fake-large`, `claude-fake-large`, `claude-fake-mini`).
