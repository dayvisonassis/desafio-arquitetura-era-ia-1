# 0001. Fixar um teto mensal de gasto com IA, imposto pelo gateway

- Status: aceita
- Data: 2026-11-30
- Nível: corporativa

## Contexto

Antes do gateway, nada limitava o que a aplicação gastava com modelos: qualquer laço ou pico de uso chegava direto à conta dos providers. A empresa precisa de um teto de gasto mensal com IA que não dependa de cada feature se comportar bem, e que valha para todas ao mesmo tempo, porque as quatro compartilham a mesma conta. O enunciado (requisito 5) exige que pelo menos uma chave tenha orçamento, que a requisição fora do limite seja recusada pelo gateway antes de chegar ao provider, e que isso se demonstre por `/admin/calls`.

Para dimensionar o teto é preciso saber o que a feature mais cara custa. A F3 (relatório de temas do mês inteiro, 5.000 tickets em lotes de 150) é a maior: no provider simulado, os preços por token são os do README dele, declarados em cada destino de `gateway/config.yaml` (ADR 0006). Medido com o ambiente no ar, em modo normal e com um único relatório na fila (o `/admin/calls` do provider e o `spend` da chave, nos dois casos):

| Medida | Valor |
|---|---|
| Chamadas `topics` do mês (`2026-08-01` a `2026-08-31`) | 34, todas em `claude-fake-large`, nenhuma cortada |
| Tokens | 222.114 de entrada e 12.162 de saída |
| Custo pelos tokens × preços (US$ 3,00 e US$ 15,00 por 1M) | US$ 0,8488 |
| Custo pelo `spend` da chave da aplicação (`/key/info`, antes e depois) | US$ 0,8488 (5,9278 para 6,7765 na última execução) |
| Tempo até `done` | 338 s |

Os dois métodos concordam. Uma classificação (F1) custa uma fração de centavo: a chamada de demonstração de orçamento mediu US$ 0,000132.

## Opções consideradas

1. **Sem teto, só acompanhando a conta.** Descobriria o excesso depois de gasto. Observabilidade além de logs está fora do escopo do desafio, e acompanhar não impede nada.
2. **Teto na aplicação** (um contador de tokens × preço dentro do `app`). A aplicação passaria a conhecer preços e modelos físicos, o que o ADR 0003 tira dela, e o contador teria de sobreviver a reinício e valer para todos os processos.
3. **Teto na chave virtual do gateway** (orçamento por janela de tempo). O gateway já mede o custo de cada chamada com os preços declarados e recusa a seguinte quando a chave estoura, antes de procurar um provider.
4. **Teto por feature.** Daria controle fino, mas as quatro features dividem uma chave só, e o requisito é um teto para a aplicação.

## Decisão

Opção 3. A chave virtual da aplicação (`HELPDESK_GATEWAY_KEY`, alias `helpdesk-app`) tem **teto de US$ 20 por janela de 30 dias** (`max_budget: 20`, `budget_duration: "30d"`). O teto vale para as quatro capacidades somadas, e a recusa vem do gateway, antes do provider: a chamada recusada não aparece em `/admin/calls`.

O número, US$ 20, é um valor fictício de um ambiente local contra um provider simulado, escolhido pela folga: cobre cerca de 23 relatórios do mês inteiro (20 ÷ 0,8488), a feature mais cara, e sobra para a suíte de testes e para as demais features, que custam frações de centavo por chamada. Um teto real teria de ser dimensionado com o volume de tickets da empresa.

**A janela é alinhada ao dia 1.** O LiteLLM calcula o fim de uma janela de `30d` como o dia 1 do mês seguinte (a data é sempre o dia 1 do mês seguinte ao da janela corrente: `2026-12-01T00:00:00+00:00` em novembro de 2026 e `2027-01-01T00:00:00+00:00` depois da virada para dezembro; o reset zera o `spend` e move a data alguns minutos depois da meia-noite UTC), então a primeira janela pode ser parcial. Depois do reset o gasto volta a zero.

**O teto é real porque o gasto sobrevive a `down` e `up`.** O gasto fica no banco do gateway, num volume nomeado (ADR 0008). Sem ele, cada `docker compose down` zeraria o contador e o "teto mensal" seria uma ficção.

**A condição da gravação em lote.** O proxy não grava o gasto no banco a cada chamada: ele acumula contadores e grava em lote, a cada 10 s (`PROXY_BATCH_WRITE_AT`, mais um atraso aleatório de até 5 s, segundo o código da imagem), e descarrega os contadores pendentes no desligamento normal (`flush_spend_counters_on_shutdown`, chamado ao parar o proxy, que é o processo principal do contêiner, então o `SIGTERM` do `docker compose down` chega a ele). Portanto um `down` comum não perde gasto. O que se pode perder é o gasto das últimas chamadas numa parada abrupta (queda do host, `kill -9`) dentro da janela de 10 a 15 s antes da gravação; nesse caso o teto pode ser ultrapassado por, no máximo, as chamadas feitas nessa janela.

## Consequências

- **Melhor:** o gasto da aplicação tem um teto imposto num ponto só, que nenhuma feature contorna (a última chamada aceita antes do teto pode passá-lo um pouco, e o gasto é gravado em lote, como descrito acima), e o limite aparece observável: uma recusa por orçamento não gera chamada nova no provider.
- **Pior:** quando o teto estoura, toda a aplicação perde o acesso a modelos até a janela virar: F1 e F4 respondem `429`, a F2 responde `200` com `event: error` e a F3 chega a `failed` com o motivo (ADR 0006). Não há degradação gradual. Um relatório do mês consome cerca de 4% do teto; 23 relatórios em 30 dias o esgotam sozinhos.
- **Em desenvolvimento:** o gasto acumula entre rodadas (volume nomeado), e um teto atingido só se zera com o reset da janela ou com `docker compose down -v`, que também apaga as chaves e as recria na subida seguinte.
- **A vigiar:** o gasto da chave (`/key/info`); a perda possível em parada abrupta, descrita acima; o valor de US$ 20, que não foi derivado de uma carga real.

## Evidência

Com o stack no ar, na raiz do repositório. A chave mestra e a da aplicação são as do `.env.example`.

**O teto na chave da aplicação.**

```bash
curl -s -G localhost:4000/key/info --data-urlencode "key=sk-helpdesk-app-0001" -H "Authorization: Bearer sk-gateway-master-0001" \
  | python -c 'import json,sys; i=json.load(sys.stdin)["info"]; print({k:i[k] for k in ("key_alias","max_budget","budget_duration","rpm_limit","spend","budget_reset_at")})'
```

Observado: `max_budget` 20.0, `budget_duration` `'30d'`, `rpm_limit` 120 e `budget_reset_at` `'2027-01-01T00:00:00+00:00'` (o dia 1 do mês seguinte, medido em dezembro de 2026; em novembro era `'2026-12-01T00:00:00+00:00'`, e muda a cada janela); o `spend` é o acumulado da janela nesta máquina (0,0 logo depois do reset de dezembro; 5,93 numa execução de novembro e 6,78 depois do relatório do mês, acumulado das medições e dos testes) e varia de máquina para máquina.

**Como o custo do relatório do mês foi medido** (leva cerca de 6 minutos; um relatório só, sem outra suíte rodando, porque há um trabalhador e dois relatórios somariam):

```bash
H='Content-Type: application/json'
spend() { curl -s -G localhost:4000/key/info --data-urlencode "key=sk-helpdesk-app-0001" -H "Authorization: Bearer sk-gateway-master-0001" | python -c 'import json,sys; print(json.load(sys.stdin)["info"]["spend"])'; }
sleep 20
curl -s -X POST localhost:8090/admin/reset -o /dev/null
echo "spend antes: $(spend)"
LOC=$(curl -s -i -X POST localhost:8000/reports/topics -H "$H" -d '{"start": "2026-08-01", "end": "2026-08-31"}' | tr -d '\r' | sed -n 's/^[Ll]ocation: //p')
while true; do
  RESP=$(curl -s -w ' HTTP %{http_code}' "localhost:8000$LOC")
  case "$RESP" in *'HTTP 303'*|*failed*) break ;; esac
  sleep 5
done
echo "fim: $RESP"
sleep 25
echo "spend depois: $(spend)"
curl -s "localhost:8090/admin/calls?last=5000" | python -c '
import json, sys
calls = [c for c in json.load(sys.stdin) if c["task"] == "topics"]
price = {"claude-fake-large": (3.00, 15.00), "gpt-fake-large": (2.50, 10.00), "gpt-fake-mini": (0.15, 0.60), "claude-fake-mini": (0.80, 4.00)}
cost = sum(c["input_tokens"] * price[c["model"]][0] / 1e6 + c["output_tokens"] * price[c["model"]][1] / 1e6 for c in calls)
print(len(calls), "chamadas topics;", sum(c["input_tokens"] for c in calls), "tokens de entrada;", sum(c["output_tokens"] for c in calls), "de saida; US$ %.4f" % cost)'
curl -s -X POST localhost:8090/admin/reset -o /dev/null
```

Observado: `fim:  HTTP 303`, `spend antes: 5.9277658` e `spend depois: 6.7765378` (diferença de 0,8488), e `34 chamadas topics; 222114 tokens de entrada; 12162 de saida; US$ 0.8488`. O `sleep 25` depois do relatório cobre a janela de gravação em lote. O valor exato de tokens vem do conteúdo dos tickets e se repete; o `spend` antes e depois depende do que a chave já gastou.

**A recusa por orçamento, antes do provider.** O roteiro do README ("Roteiro de governança") usa uma chave de demonstração com orçamento de US$ 0,0001, para não gastar o teto real. O bloco de recusa por orçamento, o mesmo do roteiro do README:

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
```

Observado: `chamadas no inicio: 0`; a 1a chamada devolve `HTTP 200` e o total passa a 1; a 2a devolve `HTTP 429` com `{"error":{"message":"Budget has been exceeded! Key=demo-orcamento (sk-...0001) Current cost: 0.00013249999999998896, Max budget: 0.0001","type":"budget_exceeded",...}}`, e o total continua em 1: o provider não recebeu a chamada recusada.
