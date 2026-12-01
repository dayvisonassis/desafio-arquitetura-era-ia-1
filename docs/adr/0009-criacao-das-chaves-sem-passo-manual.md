# 0009. Criar e convergir as chaves do gateway num serviço de execução única (`gateway-keys`)

- Status: aceita
- Data: 2026-11-30
- Nível: software

## Contexto

O `gateway-keys` é um serviço extra do compose, além de `provider-fake`, `edge`, `app` e `gateway`. Ele existe por causa do requisito 5: as chaves com orçamento e limite de requisições têm de ser criadas **sem passo manual** (o fluxo do corretor é `cp .env.example .env && docker compose up -d --build --wait`, e depois o roteiro de governança). As chaves virtuais do LiteLLM ficam no banco (ADR 0008) e se criam pela API administrativa (`/key/generate`), com a chave mestra; a configuração `gateway/config.yaml` só declara os modelos e o roteador.

Três exigências moldam o serviço:

- **A chave da aplicação tem de existir antes da primeira chamada do `app`**, que não faz retry de conexão.
- **O gasto da chave da aplicação tem de sobreviver às subidas** (ADR 0001 e 0008): o serviço roda a cada `docker compose up`, com o volume já cheio, e não pode recriar a chave nem reiniciar a janela do orçamento.
- **A subida não pode deixar erro no log do gateway nem sair com código diferente de zero** numa subida limpa e numa segunda subida seguida.

## Opções consideradas

1. **Um passo manual** (`curl` documentado no README). Falha o requisito: "sem passo manual".
2. **O `app` cria as chaves ao subir.** Daria à aplicação a chave mestra do gateway, o que desfaz a separação (a aplicação só conhece a chave dela).
3. **Um script dentro do serviço `gateway`** (por exemplo, um comando de entrada que sobe o proxy e cria as chaves). Mistura o ciclo de vida do proxy com o de criação, e complica o healthcheck.
4. **Um serviço de execução única, `gateway-keys`**, que espera o gateway saudável, converge as chaves e termina; o `app` só sobe depois que ele termina com sucesso.

## Decisão

Opção 4. O serviço usa a mesma imagem do gateway (que já tem o Python), com `entrypoint: ["python", "/gateway/create_keys.py"]`, `restart: "no"`, e `depends_on: gateway: condition: service_healthy`. O `app` declara `depends_on: gateway-keys: condition: service_completed_successfully`: a aplicação só sobe com as chaves prontas, e uma falha do serviço (por exemplo, o alias duplicado do ADR 0008) interrompe a subida com código diferente de zero em vez de deixar uma aplicação sem chave. Esse `depends_on` também é o que mantém `docker compose up --wait` em código 0: sem outro serviço que dependa dele, um serviço de execução única que termina faz o `--wait` sair com 1.

O script (`gateway/create_keys.py`, só biblioteca padrão) **converge** as três chaves. "Converge" significa que o resultado final é o mesmo seja qual for o estado anterior:

| Chave | Se não existe | Se já existe |
|---|---|---|
| Aplicação (`helpdesk-app`) | `/key/generate` com orçamento (US$ 20, `30d`), limite (120 por minuto) e as quatro capacidades | `/key/update` com os mesmos limites; **o gasto e a janela são preservados**. O `budget_duration` só é reenviado quando o valor guardado difere do desejado (ADR 0008) |
| Demonstração de orçamento (`demo-orcamento`) | `/key/generate` | `/key/delete`, `/key/generate` e `/key/<chave>/reset_spend` com 0: **recriada com gasto zerado** |
| Demonstração de limite (`demo-limite`) | `/key/generate` | idem |

A diferença entre a chave da aplicação e as de demonstração é proposital: a da aplicação é o teto real e mantém o gasto; as de demonstração existem para o roteiro do README e voltam a zero a cada execução. O `reset_spend` é explícito porque apagar uma chave não limpa o contador de gasto em memória do gateway: a mesma chave voltaria com o gasto antigo.

**Como o script sabe se a chave existe.** Pelo hash: `GET /key/list?key_hash=<sha256 da chave>&return_full_object=true` responde `200` com uma lista vazia quando ela não existe e com a chave quando existe. Qualquer outra resposta (status diferente de 200, corpo fora do formato, mais de uma chave) é falha com mensagem em português. A primeira versão usava `/key/info`, que para uma chave inexistente deixa traceback no log do gateway a cada subida limpa; o `/key/list` com filtro não deixa.

**É idempotente.** Executá-lo de novo, na mesma subida ou numa seguinte, reproduz o mesmo estado: a chave da aplicação é atualizada com os mesmos valores, e as de demonstração são recriadas. A segunda subida seguida (`docker compose up -d --wait` duas vezes) sai com código 0 nas duas, e o `docker compose run --rm gateway-keys` do README refaz o roteiro de governança do zero.

## Consequências

- **Melhor:** um `up` entrega o ambiente pronto, com as chaves, sem passo manual e sem erro no log; o teto da aplicação sobrevive a subidas, e as chaves de demonstração estão sempre prontas.
- **Pior:** mais um serviço e uma imagem reutilizada só por causa do Python; a mestra do gateway chega a este serviço (e só a ele, além do próprio gateway: nunca ao `app`); o serviço roda a cada `up`, então recria as chaves de demonstração mesmo que o roteiro já as tenha usado (é intencional). Trocar a chave da aplicação no `.env` com o volume antigo falha (ADR 0008).
- **A vigiar:** o formato da resposta do `/key/list` na versão da imagem (fixa em `v1.102.1`); o script confia na mestra do `.env`.

## Evidência

Com o stack no ar, na raiz do repositório.

**O serviço de execução única e a ordem de subida.**

```bash
docker compose config --format json | python -c '
import json, sys
s = json.load(sys.stdin)["services"]
print("gateway-keys:", s["gateway-keys"]["depends_on"], "restart:", s["gateway-keys"].get("restart"))
print("app:", s["app"]["depends_on"])'
```

Observado: `gateway-keys: {'gateway': {'condition': 'service_healthy', 'required': True}} restart: no` e `app: {'gateway-keys': {'condition': 'service_completed_successfully', 'required': True}}`.

**Duas subidas seguidas saem com código 0, o serviço termina com sucesso e o log do gateway não tem traceback.** Começa de um `down` sem `-v`, para que o gateway tenha um log novo e o volume (com as chaves) continue:

```bash
docker compose down
docker compose up -d --wait; echo "up 1: código $?"
docker compose up -d --wait; echo "up 2: código $?"
docker compose ps -a gateway-keys --format '{{.Service}} {{.Status}}'
docker compose logs gateway-keys | tail -3
echo "tracebacks no gateway: $(docker compose logs gateway 2>&1 | grep -c Traceback)"
```

Observado: `up 1: código 0`, `up 2: código 0`, `gateway-keys Exited (0) 1 second ago`, o log do `gateway-keys` termina com `Chave da aplicação já existia: limites atualizados, gasto preservado.` e as duas linhas `Chave de demonstração ... recriada com gasto zerado.`, e `tracebacks no gateway: 0`. (O `down` sem `-v` mantém o volume, então as chaves já existem; num volume novo as três linhas dizem `criada`.)

**A chave da aplicação converge e mantém o gasto.** O bloco desvia o limite de requisições da chave (de 120 para 5), roda o `gateway-keys` e confere que o limite voltou, com o mesmo `spend` e a mesma janela:

```bash
M='Authorization: Bearer sk-gateway-master-0001'; H='Content-Type: application/json'
info() { curl -s -G localhost:4000/key/info --data-urlencode "key=sk-helpdesk-app-0001" -H "$M" | python -c 'import json,sys; i=json.load(sys.stdin)["info"]; print({k:i[k] for k in ("rpm_limit","max_budget","spend","budget_reset_at")})'; }
info
curl -s -o /dev/null -w "update: HTTP %{http_code}\n" localhost:4000/key/update -H "$M" -H "$H" -d '{"key": "sk-helpdesk-app-0001", "rpm_limit": 5}'
info
docker compose run --rm -T gateway-keys </dev/null
info
```

Observado (`spend` acumulado na janela corrente desta máquina): `{'rpm_limit': 120, 'max_budget': 20.0, 'spend': 0.00032, 'budget_reset_at': '2027-01-01T00:00:00+00:00'}`, depois `rpm_limit` 5 com o mesmo `spend` e a mesma janela, e, depois do `gateway-keys` (`Chave da aplicação já existia: limites atualizados, gasto preservado.`), `rpm_limit` 120 de novo, com o mesmo `spend` e o mesmo `budget_reset_at`.

**As chaves de demonstração voltam a zero a cada execução.**

```bash
H='Content-Type: application/json'
BODY='{"model": "helpdesk-classify", "messages": [{"role": "user", "content": "TASK: classify\nMeu pedido atrasou."}]}'
curl -s -o /dev/null -w "chamada com a chave de orcamento: HTTP %{http_code}\n" localhost:4000/v1/chat/completions -H "Authorization: Bearer sk-demo-budget-0001" -H "$H" -d "$BODY"
sleep 20
docker compose exec -T gateway-db psql -U litellm -d litellm -tc "select key_alias, spend from \"LiteLLM_VerificationToken\" where key_alias = 'demo-orcamento'" </dev/null
docker compose run --rm -T gateway-keys </dev/null
docker compose exec -T gateway-db psql -U litellm -d litellm -tc "select key_alias, spend from \"LiteLLM_VerificationToken\" where key_alias = 'demo-orcamento'" </dev/null
curl -s -X POST localhost:8090/admin/reset -o /dev/null
```

Observado: a chamada devolve `HTTP 200`; o `spend` de `demo-orcamento` no banco é `0.0001325` (o `sleep 20` espera a gravação em lote) e, depois do `gateway-keys` (`Chave de demonstração 'demo-orcamento' recriada com gasto zerado.`), é `0`. O `reset` final zera o registro do provider.

**Como a existência é conferida, sem erro.**

```bash
KH=$(python -c 'import hashlib; print(hashlib.sha256(b"sk-helpdesk-app-0001").hexdigest())')
curl -s "localhost:4000/key/list?key_hash=$KH&return_full_object=true" -H "Authorization: Bearer sk-gateway-master-0001" | python -c 'import json,sys; d=json.load(sys.stdin); print(len(d["keys"]), d["keys"][0]["key_alias"])'
KH=$(python -c 'import hashlib; print(hashlib.sha256(b"sk-nao-existe").hexdigest())')
curl -s -w ' HTTP %{http_code}\n' "localhost:4000/key/list?key_hash=$KH&return_full_object=true" -H "Authorization: Bearer sk-gateway-master-0001"
```

Observado: `1 helpdesk-app` e `{"keys":[],"total_count":0,"current_page":1,"total_pages":0} HTTP 200`.
