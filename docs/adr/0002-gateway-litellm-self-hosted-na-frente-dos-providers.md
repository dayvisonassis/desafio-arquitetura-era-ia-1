# 0002. Colocar um gateway LiteLLM self-hosted na frente dos providers

- Status: aceita
- Data: 2026-11-30
- Nível: solução

## Contexto

Na `v1-coupled` a aplicação chamava os providers direto: conhecia o nome do modelo físico, a URL e a chave de cada provider, e cada chamada tinha só os timeouts e retries padrão dos SDKs. Daí vieram as dores do diagnóstico: trocar o modelo exigia mudar código e reconstruir a aplicação, um provider travado parava parte do helpdesk, e nada limitava o gasto. O enunciado (requisito 5) pede um gateway que entregue cinco efeitos: capacidades lógicas, credenciais só no gateway, troca de modelo só por configuração, governança (orçamento e limite de requisições) e resiliência (timeout, retry com backoff e fallback). Ele tem de ser self-hosted, como serviço `gateway` do compose; gateway SaaS não é aceito, e o fluxo do corretor não pode depender de serviço externo além das imagens públicas do compose.

## Opções consideradas

1. **LiteLLM Proxy, self-hosted (`ghcr.io/berriai/litellm:v1.102.1`).** Traz nomes lógicos, chave virtual com orçamento e limite de requisições, timeout, retry e fallback, e expõe uma API compatível com a da OpenAI, então a aplicação usa um único SDK para os dois providers. O README do provider simulado diz que ele foi testado com esta imagem. Paga: chave virtual com orçamento exige um Postgres (ADR 0008) e um serviço que crie as chaves sem passo manual (ADR 0009); a imagem é grande (1,65 GB, `docker images ghcr.io/berriai/litellm`); por padrão ele baixa a tabela de preços da internet ao subir; e tem limitações próprias (a da F2 em streaming está no ADR 0005, com a resolução).
2. **Outro gateway self-hosted mais leve (Portkey OSS, Bifrost).** Imagem menor, mas não testado contra o provider simulado, e parte da governança pode ser paga, o que arriscaria o requisito 5.
3. **Gateway próprio em FastAPI.** Controle total, mas é muito código para justificar numa entrega que deve ser enxuta, e cada mecanismo (chave virtual, orçamento, fallback) teria de ser escrito e provado.
4. **Gateway SaaS.** Fora das regras do desafio.
5. **Continuar com os SDKs direto, só com configuração melhor.** Não entrega credenciais só no gateway, nem troca de modelo sem reconstruir a aplicação.

## Decisão

Opção 1. O LiteLLM roda como o serviço `gateway` do compose, com a configuração versionada em `gateway/config.yaml` (montada só para leitura) e o banco do ADR 0008.

**Posição.** O gateway fica entre a aplicação e os dois providers. Das peças do helpdesk, só a aplicação fala com ele, por um único componente (`app/helpdesk/gateway.py`, ADR 0003); o `gateway-keys` só administra as chaves, e o roteiro de governança chama o gateway de fora, pela porta 4000. A aplicação aponta para `HELPDESK_GATEWAY_URL` com a chave virtual `HELPDESK_GATEWAY_KEY` e usa só nomes lógicos (`helpdesk-classify` e semelhantes). Ela não conhece provider, modelo físico nem chave de provider: as chaves `FAKE_OPENAI_KEY` e `FAKE_ANTHROPIC_KEY` entram só no `gateway` (e no `provider-fake`, que as valida). O gateway publica a porta 4000 no host só para o roteiro de governança e para os testes; a aplicação o alcança por `http://gateway:4000/v1` na rede do compose.

**Onde mora cada efeito do requisito 5:**

| Efeito | Onde | ADR |
|---|---|---|
| Capacidades lógicas e troca de modelo | Gateway (`gateway/config.yaml`) | 0003 |
| Credenciais dos providers | Gateway (variáveis do serviço `gateway`) | este |
| Orçamento e limite de requisições | Gateway (chaves virtuais, criadas pelo `gateway-keys`) | 0006, 0009 |
| Timeout, retry, backoff, fallback técnico e com modelo fraco | Gateway, com dois guardas na aplicação | 0005 |

**A tabela de preços.** Sem os preços do modelo o custo sai zero e o orçamento nunca estoura, então cada destino declara `input_cost_per_token` e `output_cost_per_token` (os valores do README do provider). O LiteLLM, por padrão, também baixa de um repositório público na internet a tabela de preços dos modelos comerciais ao subir. O compose define `LITELLM_LOCAL_MODEL_COST_MAP: "True"` no `gateway`, e com essa variável o LiteLLM usa a tabela que vem dentro da imagem em vez de baixá-la (o endpoint `/model/cost_map/source` mostra `source` `local` e `is_env_forced` `true`). O que isso garante é só isto: a subida do gateway não depende de baixar a tabela. Os destinos são todos do `provider-fake`, na rede do compose (as linhas `api_base` do `config.yaml`), e o preço deles vem da configuração, não da tabela.

## Consequências

- **Melhor:** a aplicação deixa de conhecer provider, modelo e chave. Trocar o modelo, o timeout, a cadeia de fallback ou os limites de uso é mexer em `gateway/config.yaml` ou nas chaves, sem reconstruir a aplicação. A política de resiliência e de gasto vive num lugar só.
- **Pior:** mais dois serviços (`gateway-db`, `gateway-keys`) e uma imagem grande; um salto de rede a mais em toda chamada (a F1 mede cerca de 1,1 s contra cerca de 1,07 s no provider, medido aqui); o gateway virou ponto único de falha: se ele cair, nenhuma feature responde (a aplicação traduz isso em `503` na F1 e na F4, em `event: error` na F2 e em `failed` na F3, como quando nenhum modelo responde: `app/helpdesk/main.py` e `report.py`). A aplicação não faz retry de conexão, então uma chamada feita durante o reinício do gateway falha.
- **A vigiar:** a versão da imagem está fixa (`v1.102.1`); as limitações do LiteLLM que surgirem se registram no ADR da decisão afetada, com a resolução na configuração ou na aplicação (o caso da F2 em streaming está no ADR 0005).

## Evidência

Com o stack no ar (`docker compose up -d --build --wait`), na raiz do repositório.

**A aplicação não conhece provider, modelo nem chave de provider.**

```bash
grep -rE "gpt-fake|claude-fake" app/; echo "grep de modelos: código $?"
grep -rE "FAKE_OPENAI_KEY|FAKE_ANTHROPIC_KEY|sk-fake-openai|sk-ant-fake" app/; echo "grep de chaves: código $?"
docker compose exec -T app env </dev/null | grep -E "FAKE|HELPDESK|sk-"
docker compose config --format json | python -c '
import json, sys
for name, svc in json.load(sys.stdin)["services"].items():
    print(name, sorted(k for k in svc.get("environment", {}) if "FAKE" in k))'
```

Observado: os dois `grep` não imprimem nada e saem com código 1; o ambiente do `app` mostra só `HELPDESK_GATEWAY_KEY=sk-helpdesk-app-0001` e `HELPDESK_GATEWAY_URL=http://gateway:4000/v1`; e `docker compose config` lista as chaves `FAKE_*` só em `gateway` e `provider-fake` (`app`, `edge`, `gateway-db` e `gateway-keys` mostram `[]`).

**A subida não baixa a tabela de preços.**

```bash
docker compose exec -T gateway printenv LITELLM_LOCAL_MODEL_COST_MAP </dev/null
curl -s localhost:4000/model/cost_map/source -H "Authorization: Bearer sk-gateway-master-0001"
```

Observado: `True`, e o gateway informa a origem da tabela que carregou: `{"source":"local","url":null,"is_env_forced":true,"fallback_reason":null,...}` (`local`, sem URL, e a origem forçada pela variável).

**Quem fala com o gateway.** `grep -nE "^(from|import) .*gateway|from \.gateway" app/helpdesk/*.py` mostra um único import, em `app/helpdesk/main.py` (`from .gateway import GatewayLanguageModel`); ver o ADR 0003.
