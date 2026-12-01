# 0008. Manter o banco do gateway (`gateway-db`) com um volume nomeado

- Status: aceita
- Data: 2026-11-30
- Nível: solução

## Contexto

O serviço `gateway-db` (Postgres 17) é um serviço extra do compose, além de `provider-fake`, `edge`, `app` e `gateway`. Ele existe por causa de um requisito do R5: governança com chaves virtuais, com orçamento (budget) e limite de requisições. No LiteLLM, uma chave virtual, o gasto dela e a janela do orçamento vivem no banco de dados do proxy; sem `DATABASE_URL` não há chave virtual para criar. Por isso o `gateway` depende de `gateway-db` saudável (`condition: service_healthy`), e a tabela `LiteLLM_VerificationToken` guarda as três chaves do ADR 0006.

Faltava decidir onde o Postgres guarda os dados. A imagem `postgres:17` declara `/var/lib/postgresql/data` como volume: sem outra indicação, o Docker cria um **volume anônimo** para cada contêiner novo. A versão do compose anterior a esta decisão não declarava nenhum volume para o `gateway-db`. O efeito: cada `docker compose down` removia o contêiner, o volume anônimo ficava órfão e a subida seguinte começava com um banco novo. O gasto da chave da aplicação voltava a zero a cada `down`, e o "teto mensal" do ADR 0001 deixava de valer.

## Opções consideradas

1. **Volume anônimo** (o comportamento padrão da imagem). Sem configuração, mas o gasto zera a cada `down`, o teto mensal vira ficção, e cada subida deixa um volume órfão na máquina.
2. **Volume nomeado** (`gateway-db-data`). O gasto e as chaves sobrevivem a `down` e `up`, e o volume é um só. Paga: em desenvolvimento o gasto acumula entre rodadas, e zerar exige `docker compose down -v`; um clone novo começa do zero.
3. **`tmpfs`.** Nada acumula, mas o teto só vale dentro de uma subida, o que enfraquece o ADR corporativo.

## Decisão

Opção 2. O `compose.yaml` monta o volume nomeado `gateway-db-data` em `/var/lib/postgresql/data` e o declara em `volumes:`. No Docker ele aparece como `<projeto>_gateway-db-data` (aqui, `desafio-arquitetura-era-ia-1_gateway-db-data`).

O que o volume preserva e o que ele não preserva:

- **Preserva** o `spend` e o `budget_reset_at` da chave da aplicação, as chaves e a janela do orçamento, em `down` e `up`. A segunda subida seguida também preserva (ADR 0009).
- **A gravação em lote** do gasto (a cada 10 s, mais até 5 s) não é perdida num `down` normal, porque o proxy descarrega os contadores no desligamento; a perda possível é numa parada abrupta dentro da janela de 10 a 15 s (ADR 0001).
- **`docker compose down -v` apaga o volume** e zera gasto e chaves; o `gateway-keys` as recria na subida seguinte. Só é útil em desenvolvimento, para zerar um teto atingido.
- **Trocar uma chave no `.env` com o volume antigo falha na subida.** O LiteLLM exige alias único, e o `gateway-keys` encontra a chave nova inexistente, tenta criá-la com o alias `helpdesk-app` que já pertence à chave antiga e recebe `HTTP 400 Key with alias 'helpdesk-app' already exists`; o `up --wait` sai com código 1. A saída é `docker compose down -v`. O `.env.example` é fixo, então o fluxo do corretor não passa por isso.
- **A janela do orçamento (`budget_duration`).** Reenviar `budget_duration` no `/key/update` recalcula o `budget_reset_at` (não zera o gasto). Com `"30d"`, o cálculo dá o dia 1 do mês seguinte: reenviar dentro do mesmo mês dá a mesma data. O risco real é estreito: reenviar depois do dia 1 e antes de o job de reset rodar empurra o `budget_reset_at` um mês adiante sem zerar o gasto, e o reset daquele mês é pulado. Por isso o `create_keys.py` só reenvia `budget_duration` quando o valor guardado difere do desejado (ADR 0009).

## Consequências

- **Melhor:** o teto mensal do ADR 0001 vale de verdade, sem volume órfão a cada subida, e o gasto da chave aparece igual depois de `down` e `up`.
- **Pior:** mais um serviço (Postgres) e um volume para operar; em desenvolvimento o gasto acumula entre rodadas e uma chave trocada no `.env` exige `down -v`; um clone novo começa com gasto zero, e o `gateway-keys` cria as chaves.
- **A vigiar:** o tamanho do volume (um Postgres só com chaves e o log de gasto, pequeno); a senha `GATEWAY_DB_PASSWORD` do `.env.example`, fictícia como as outras chaves.

## Evidência

Com o stack no ar, na raiz do repositório. Os blocos de `down` e `up` preservam o volume; `down -v` não é usado.

**Por que o serviço existe: as chaves vivem no banco.**

```bash
docker compose exec -T gateway-db psql -U litellm -d litellm -c 'select key_alias, max_budget, rpm_limit, spend from "LiteLLM_VerificationToken" order by key_alias' </dev/null
```

Observado: três linhas, `demo-limite` (limite 1), `demo-orcamento` (orçamento 0,0001) e `helpdesk-app` (orçamento 20, limite 120, e o `spend` acumulado).

**O volume nomeado, e o que havia antes.**

```bash
docker image inspect postgres:17 --format '{{.Config.Volumes}}'
git show 1360032^:compose.yaml | grep -c "gateway-db-data"
docker volume ls --filter name=gateway-db-data --format '{{.Name}}'
docker inspect "$(docker compose ps -q gateway-db)" --format '{{range .Mounts}}{{.Type}} {{.Name}} -> {{.Destination}}{{"\n"}}{{end}}'
```

Observado: `map[/var/lib/postgresql/data:{}]` (a imagem declara o volume, então sem o volume nomeado ele seria anônimo); `0` (o `compose.yaml` de antes da decisão não tinha o volume nomeado); `desafio-arquitetura-era-ia-1_gateway-db-data`; e `volume desafio-arquitetura-era-ia-1_gateway-db-data -> /var/lib/postgresql/data`.

**O gasto e a janela sobrevivem a `down` e `up`, e a uma segunda subida seguida.**

```bash
info() { curl -s -G localhost:4000/key/info --data-urlencode "key=sk-helpdesk-app-0001" -H "Authorization: Bearer sk-gateway-master-0001" | python -c 'import json,sys; i=json.load(sys.stdin)["info"]; print({k:i[k] for k in ("key_alias","spend","budget_reset_at","max_budget")})'; }
info
sleep 25
docker compose down
docker volume ls --filter name=gateway-db-data --format '{{.Name}}'
docker compose up -d --wait; echo "up 1: código $?"
info
docker compose up -d --wait; echo "up 2: código $?"
info
```

Observado (nesta máquina, `spend` acumulado na janela corrente, logo depois da virada do mês): as três chamadas de `info` imprimem o mesmo `{'key_alias': 'helpdesk-app', 'spend': 0.00032, 'budget_reset_at': '2027-01-01T00:00:00+00:00', 'max_budget': 20.0}`; o volume continua listado depois do `down`; as duas subidas saem com código 0. O `sleep 25` antes do `down` espera a gravação em lote, por segurança; o desligamento normal já descarrega os contadores.

**Trocar a chave da aplicação com o volume antigo falha.** Simula o `.env` com outra `HELPDESK_GATEWAY_KEY`, só para esta execução (nada é gravado: a criação falha na primeira chave, antes de tocar nas demais):

```bash
docker compose run --rm -T -e HELPDESK_GATEWAY_KEY=sk-helpdesk-app-outra gateway-keys </dev/null; echo "código $?"
docker compose exec -T gateway-db psql -U litellm -d litellm -tc 'select count(*) from "LiteLLM_VerificationToken"' </dev/null
```

Observado: `Falha ao criar a chave 'helpdesk-app' (HTTP 400): {"error":{"message":"Key with alias 'helpdesk-app' already exists. Unique key aliases across all keys are required.",...}}`, `código 1`, e o banco continua com as 3 chaves. A saída é `docker compose down -v` (que apaga o volume) e uma nova subida.
