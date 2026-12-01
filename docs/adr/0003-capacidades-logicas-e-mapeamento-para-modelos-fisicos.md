# 0003. Nomear capacidades lógicas e mapeá-las para modelos físicos no gateway

- Status: aceita
- Data: 2026-11-30
- Nível: solução

## Contexto

O requisito 5 pede que a aplicação conheça só nomes lógicos: `grep -rE "gpt-fake|claude-fake" app/` não pode devolver nada, e trocar o modelo físico de uma capacidade tem de exigir só a configuração do gateway e o reinício do serviço `gateway`, sem reconstruir nem reiniciar o `app`. Duas coisas pesam no desenho dos nomes:

- A política de modelo fraco é decidida feature por feature (ADR 0005): a F1, a F2 e a F3 aceitam um `mini` quando nenhum `large` responde, a F4 não. A fronteira da política precisa coincidir com a fronteira do nome.
- Os dois `large` são equivalentes e os `mini` são piores em pelo menos uma tarefa, então o mapeamento de cada capacidade pode usar qualquer `large`. Para não mudar nada além do necessário, cada capacidade ficou com o mesmo `large` que a `v1-coupled` usava: OpenAI na F1 e na F4, Anthropic na F2 e na F3.

## Opções consideradas

1. **Uma capacidade por feature** (`helpdesk-classify`, `helpdesk-suggest`, `helpdesk-topics`, `helpdesk-extract`), cada uma com sua cadeia de destinos. A fronteira do nome é a da política; trocar o modelo de uma feature não mexe nas outras. Paga: quatro blocos de configuração em vez de dois.
2. **Uma capacidade por tamanho** (`large` e `mini`), compartilhada por todas as features. Menos configuração, mas a F4 usaria o mesmo nome das outras, e a decisão "sem modelo fraco" teria de voltar para a aplicação, que passaria a conhecer o que há por trás do nome.
3. **Nomes físicos na aplicação, escolhidos por variável de ambiente.** Trocar o modelo exigiria recriar o `app`, e a aplicação voltaria a conhecer o provider. É a dor 4 do diagnóstico.
4. **Um grupo com os dois providers.** O LiteLLM dividiria o tráfego normal entre eles e não haveria primário (descartada também no ADR 0005).

## Decisão

Opção 1. Cada capacidade é um grupo de modelo do LiteLLM com até três nomes, em `gateway/config.yaml`:

- `helpdesk-<cap>`: o primário (`large`);
- `helpdesk-<cap>-alt`: o `large` equivalente, no outro provider (fallback técnico);
- `helpdesk-<cap>-weak`: o `mini` (modelo fraco), que só existe onde a política o aceita.

| Capacidade | Feature | Primário | `-alt` | `-weak` |
|---|---|---|---|---|
| `helpdesk-classify` | F1 | `gpt-fake-large` | `claude-fake-large` | `claude-fake-mini` |
| `helpdesk-suggest` | F2 | `claude-fake-large` | `gpt-fake-large` | `gpt-fake-mini` |
| `helpdesk-topics` | F3 | `claude-fake-large` | `gpt-fake-large` | `gpt-fake-mini` |
| `helpdesk-extract` | F4 | `gpt-fake-large` | `claude-fake-large` | não existe |

**A cadeia.** O primário vai para o `-alt` e este para o `-weak`, em `router_settings.fallbacks`. Nas capacidades F1 e F3 a cadeia é uma lista (`[alt, weak]`); na F2 ela é **encadeada**, um passo por grupo (`helpdesk-suggest: [helpdesk-suggest-alt]` e `helpdesk-suggest-alt: [helpdesk-suggest-weak]`), porque em streaming o LiteLLM v1.102.1 avança um único destino da lista de fallbacks quando o destino falha antes do primeiro trecho (o experimento e o motivo estão no ADR 0005). A F4 termina no `-alt`: sem `-weak`, e a feature falha de forma explícita.

**A chave da aplicação conhece só os quatro nomes principais.** A chave virtual `HELPDESK_GATEWAY_KEY` é autorizada a `helpdesk-classify`, `helpdesk-suggest`, `helpdesk-topics` e `helpdesk-extract` (ADR 0006). Os grupos `-alt` e `-weak` são destinos de fallback do roteador: a aplicação nunca os pede, e a cadeia funciona sem que a chave os liste (as evidências do ADR 0005 passam com a chave da aplicação).

**O componente que chama o gateway é `app/helpdesk/gateway.py`** (`GatewayLanguageModel`, que implementa a porta `LanguageModel` de `ports.py`). É o único módulo de `app/` que importa o SDK `openai` e o único que conhece a URL e a chave do gateway; as features (`classification`, `suggestion`, `report`, `extraction`) recebem a porta, declaram só o nome da própria capacidade (`CAPABILITY`) e nunca importam `gateway`. Só o ponto de composição, `main.py`, o importa.

**Troca de modelo.** O roteiro do README ("Troca de modelo") altera o `model` do destino em `gateway/config.yaml` (e `api_base` e `api_key`, se mudar de provider) e reinicia só o `gateway`. Os preços do bloco (`input_cost_per_token` e `output_cost_per_token`) trocam junto: sem isso o orçamento das chaves seria cobrado pelo preço do modelo antigo (ADR 0006).

## Consequências

- **Melhor:** nenhum nome de modelo físico em `app/`. A troca de modelo é uma edição de configuração e um `restart` do gateway. A decisão sobre o modelo fraco fica na fronteira do nome: a F4 simplesmente não tem `-weak`.
- **Pior:** quatro capacidades, onze grupos de modelo e preços repetidos em cada bloco, e quem troca um modelo tem de lembrar de trocar também o preço. A decisão "a F4 não usa `mini`" mora na configuração, não no código da feature (por isso está registrada no ADR 0005).
- **A vigiar:** a aplicação não faz retry de conexão, então uma chamada feita durante o reinício do gateway falha; a troca de modelo deve ser feita fora de uma rajada de chamadas.

## Evidência

Com o stack no ar, na raiz do repositório.

**O mapeamento e a cadeia.**

```bash
grep -nE "model_name:|^      model:" gateway/config.yaml
sed -n '/^  fallbacks:/,/^general_settings:/p' gateway/config.yaml
```

Observado: onze grupos (`helpdesk-classify`, `-alt` e `-weak`; o mesmo para `helpdesk-suggest` e `helpdesk-topics`; `helpdesk-extract` e `helpdesk-extract-alt`), cada um com o `model` da tabela acima, e as cinco entradas de `fallbacks`: F1 e F3 em lista, F2 em duas entradas encadeadas, F4 só com o `-alt`.

**A aplicação só conhece os nomes lógicos, e só `main` importa o gateway.**

```bash
grep -rE "gpt-fake|claude-fake" app/; echo "código $?"
grep -nE "^(from|import) .*gateway|from \.gateway" app/helpdesk/*.py
grep -nE "CAPABILITY *=" app/helpdesk/*.py
```

Observado: o primeiro `grep` não imprime nada (código 1); o segundo mostra um único import, `app/helpdesk/main.py:10:from .gateway import GatewayLanguageModel`; o terceiro mostra as quatro constantes (`helpdesk-classify`, `helpdesk-extract`, `helpdesk-topics` e `helpdesk-suggest`, uma em cada feature).

**A chave da aplicação.**

```bash
curl -s -G localhost:4000/key/info --data-urlencode "key=sk-helpdesk-app-0001" -H "Authorization: Bearer sk-gateway-master-0001" \
  | python -c 'import json,sys; i=json.load(sys.stdin)["info"]; print(i["key_alias"], i["models"])'
```

Observado: `helpdesk-app ['helpdesk-classify', 'helpdesk-suggest', 'helpdesk-topics', 'helpdesk-extract']`.

**A troca de modelo, executada como no README (F1, de `gpt-fake-large` para `gpt-fake-mini`), com o `app` intocado e a restauração no fim do mesmo bloco.**

```bash
H='Content-Type: application/json'
TICKET='{"ticket_id": "TK-00042", "text": "Meu pedido #481516 ainda nao chegou, entrega atrasada, urgente"}'
curl -s -o /dev/null -X POST localhost:8090/admin/reset
docker compose ps app --format '{{.Status}}'
curl -s -X POST localhost:8000/tickets/classification -H "$H" -d "$TICKET"; echo
curl -s "localhost:8090/admin/calls?last=1" | python -c 'import json,sys; [print(c["provider"], c["model"], c["task"], c["status"]) for c in json.load(sys.stdin)]'

# troca: o bloco de helpdesk-classify passa para o gpt-fake-mini, com os preços dele
python - <<'EOF'
import pathlib, re
p = pathlib.Path("gateway/config.yaml")
t = p.read_text(encoding="utf-8")
pattern = re.compile(r"(- model_name: helpdesk-classify\n.*?model: )openai/gpt-fake-large(.*?input_cost_per_token: )0\.0000025(\n\s+output_cost_per_token: )0\.00001\n", re.S)
new, n = pattern.subn(r"\g<1>openai/gpt-fake-mini\g<2>0.00000015\g<3>0.0000006\n", t, count=1)
assert n == 1
p.write_text(new, encoding="utf-8", newline="\n")
EOF
docker compose restart gateway
until docker compose ps gateway --format '{{.Status}}' | grep -q healthy; do sleep 3; done

curl -s -X POST localhost:8000/tickets/classification -H "$H" -d "$TICKET"; echo
curl -s "localhost:8090/admin/calls?last=1" | python -c 'import json,sys; [print(c["provider"], c["model"], c["task"], c["status"]) for c in json.load(sys.stdin)]'
docker compose ps app --format '{{.Status}}'

# restauração (a troca acima é só para a demonstração)
git checkout -- gateway/config.yaml
docker compose restart gateway
until docker compose ps gateway --format '{{.Status}}' | grep -q healthy; do sleep 3; done
curl -s -X POST localhost:8000/tickets/classification -H "$H" -d "$TICKET"; echo
curl -s "localhost:8090/admin/calls?last=1" | python -c 'import json,sys; [print(c["provider"], c["model"], c["task"], c["status"]) for c in json.load(sys.stdin)]'
curl -s -o /dev/null -X POST localhost:8090/admin/reset
git status --short gateway/
```

Observado (nesta máquina): o `app` mostra `Up 43 seconds (healthy)` antes e `Up About a minute (healthy)` depois, o mesmo contêiner (o tempo de vida só cresce, sem reinício; o valor varia); a chamada antes da troca sai em `openai gpt-fake-large classify 200`; depois do `restart` do gateway (cerca de 20 s até voltar a `healthy`), a mesma chamada sai em `openai gpt-fake-mini classify 200`, sem reconstruir nem reiniciar o `app`; depois do `git checkout` e de outro `restart`, volta a `gpt-fake-large`, e o `git status --short gateway/` não mostra nada.
