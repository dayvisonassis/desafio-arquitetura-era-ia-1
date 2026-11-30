"""Compara os modelos `large` e `mini` do provider simulado nas quatro tarefas do helpdesk.

Evidência reproduzível para a decisão de fallback com modelo fraco. Chama o provider direto
(fora de `app/`), nos dois providers e nos dois tamanhos, com a mesma mensagem que a aplicação
manda (`TASK: <tarefa>` na primeira linha, o conteúdo depois). Só biblioteca padrão.

    curl -s -o /dev/null -X POST localhost:8090/admin/reset && python tools/compare_models.py

As chaves vêm de FAKE_OPENAI_KEY / FAKE_ANTHROPIC_KEY (ambiente, ou `.env` da raiz) e nunca são impressas.
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS = {
    "openai": {"large": "gpt-fake-large", "mini": "gpt-fake-mini"},
    "anthropic": {"large": "claude-fake-large", "mini": "claude-fake-mini"},
}
ORDER_FORMAT = re.compile(r"^#\d{6}$")
TOPICS_STARTS = (0, 1500, 3000)
TOPICS_BATCH = 150


def load_keys() -> dict[str, str]:
    values = {}
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                name, _, value = line.partition("=")
                values[name.strip()] = value.strip()
    keys = {}
    for provider, name in (("openai", "FAKE_OPENAI_KEY"), ("anthropic", "FAKE_ANTHROPIC_KEY")):
        keys[provider] = os.environ.get(name) or values.get(name)
        if not keys[provider]:
            sys.exit(f"{name} não encontrada no ambiente nem em {env_file}")
    return keys


def post(url: str, headers: dict, body: dict) -> dict:
    request = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(request, timeout=300) as response:
        return json.loads(response.read())


def make_caller(base: str, keys: dict):
    def call(provider: str, size: str, task: str, content: str) -> str:
        message = f"TASK: {task}\n{content}"
        model = MODELS[provider][size]
        if provider == "openai":
            data = post(f"{base}/openai/v1/chat/completions", {"Authorization": f"Bearer {keys['openai']}"},
                        {"model": model, "max_tokens": 2000, "messages": [{"role": "user", "content": message}]})
            return data["choices"][0]["message"]["content"]
        data = post(f"{base}/anthropic/v1/messages",
                    {"x-api-key": keys["anthropic"], "anthropic-version": "2023-06-01"},
                    {"model": model, "max_tokens": 2000, "messages": [{"role": "user", "content": message}]})
        return data["content"][0]["text"]
    return call


def run_all(call, task: str, contents: list[str], workers: int) -> dict:
    """{(provider, size): [resposta por conteúdo]}"""
    jobs = [(p, s, i) for p in MODELS for s in ("large", "mini") for i in range(len(contents))]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda j: call(j[0], j[1], task, contents[j[2]]), jobs))
    out = {(p, s): [None] * len(contents) for p in MODELS for s in ("large", "mini")}
    for (p, s, i), result in zip(jobs, results):
        out[(p, s)][i] = result
    return out


def pct(part: int, total: int) -> str:
    return f"{part}/{total} ({100 * part / total:.1f}%)"


def large_equal(answers: dict) -> str:
    same = sum(a == b for a, b in zip(answers[("openai", "large")], answers[("anthropic", "large")]))
    total = len(answers[("openai", "large")])
    return f"  os dois large dão a mesma saída: {pct(same, total)}"


def report_json_task(title: str, unit: str, answers: dict) -> None:
    print(f"== {title} ==")
    print(f"  amostra: {len(answers[('openai', 'large')])} {unit}")
    for provider in MODELS:
        large = [json.loads(a) for a in answers[(provider, "large")]]
        mini = [json.loads(a) for a in answers[(provider, "mini")]]
        diff = sum(a != b for a, b in zip(large, mini))
        print(f"  {provider}: mini difere do large em {pct(diff, len(large))}")
    print(large_equal({k: [json.loads(a) for a in v] for k, v in answers.items()}))
    print()


def report_extract(answers: dict) -> None:
    print("== extract (extração do pedido) ==")
    print(f"  amostra: {len(answers[('openai', 'large')])} tickets")
    for provider in MODELS:
        large = [json.loads(a) for a in answers[(provider, "large")]]
        mini = [json.loads(a) for a in answers[(provider, "mini")]]
        total = len(large)
        diff = sum(a != b for a, b in zip(large, mini))
        # pedido errado: o mini devolve um número, diferente do large (que é a referência)
        wrong = [m["order_number"] for l, m in zip(large, mini)
                 if m.get("order_number") is not None and m.get("order_number") != l.get("order_number")]
        missed = sum(1 for l, m in zip(large, mini) if l.get("order_number") is not None and m.get("order_number") is None)
        valid = sum(1 for n in wrong if ORDER_FORMAT.match(n))
        lost = sum(1 for l, m in zip(large, mini) if l.get("product") is not None and m.get("product") is None)
        print(f"  {provider}: mini difere do large em {pct(diff, total)}")
        print(f"    pedido errado (mini com número diferente do large): {pct(len(wrong), total)}; "
              f"no formato '#' + 6 dígitos: {valid}/{len(wrong)}")
        print(f"    pedido perdido (large com número, mini nulo): {pct(missed, total)}")
        print(f"    produto perdido (large com produto, mini nulo): {pct(lost, total)}")
    print(large_equal({k: [json.loads(a) for a in v] for k, v in answers.items()}))
    print()


def report_suggest(answers: dict) -> None:
    print("== suggest (sugestão de resposta) ==")
    print(f"  amostra: {len(answers[('openai', 'large')])} tickets")
    for provider in MODELS:
        large, mini = answers[(provider, "large")], answers[(provider, "mini")]
        diff = sum(a != b for a, b in zip(large, mini))
        avg_large = sum(map(len, large)) / len(large)
        avg_mini = sum(map(len, mini)) / len(mini)
        print(f"  {provider}: mini difere do large em {pct(diff, len(large))}")
        print(f"    tamanho médio: large {avg_large:.0f} caracteres, mini {avg_mini:.0f} caracteres "
              f"({100 * avg_mini / avg_large:.0f}% do large)")
    print(large_equal(answers))
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--provider-url", default="http://localhost:8090")
    parser.add_argument("--classify-sample", type=int, default=400, help="tickets em classify e extract")
    parser.add_argument("--suggest-sample", type=int, default=30, help="tickets em suggest (saída longa, lenta)")
    parser.add_argument("--workers", type=int, default=16)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")  # a saída tem acentos, mesmo com pipe no Windows

    started = time.time()
    call = make_caller(args.provider_url.rstrip("/"), load_keys())
    tickets = [json.loads(line) for line in
               (ROOT / "data" / "tickets.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]

    sample = [t["text"] for t in tickets[:args.classify_sample]]
    print(f"Provider: {args.provider_url}; large x mini nos dois providers, mesma entrada da aplicação\n")
    report_json_task("classify (classificação)", "tickets", run_all(call, "classify", sample, args.workers))
    report_extract(run_all(call, "extract", sample, args.workers))

    batches = [tickets[s:s + TOPICS_BATCH] for s in TOPICS_STARTS]
    contents = ["\n".join(f"[{t['id']}] {t['text']}" for t in batch) for batch in batches]
    report_json_task(f"topics (relatório de temas), lotes de {TOPICS_BATCH} a partir dos tickets "
                     f"{', '.join(map(str, TOPICS_STARTS))}", "lotes", run_all(call, "topics", contents, args.workers))

    suggest_sample = [t["text"] for t in tickets[:args.suggest_sample]]
    report_suggest(run_all(call, "suggest", suggest_sample, args.workers))

    print(f"Tempo total: {time.time() - started:.0f} s")


if __name__ == "__main__":
    main()
