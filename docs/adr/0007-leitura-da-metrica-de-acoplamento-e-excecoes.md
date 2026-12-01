# 0007. Ler a métrica de acoplamento com uma régua fixa e declarar a exceção `schemas`

- Status: aceita
- Data: 2026-11-30
- Nível: software

## Contexto

O requisito 3 pede uma medição de acoplamento (Ca, Ce, I, A e D, de Robert Martin) sobre `app/helpdesk/`, repetida na `v1-coupled`, na `v2-decoupled` e na `main` com a **mesma régua**: outra régua invalida a comparação. Um dos critérios de aceite exige que, na `main`, nenhum componente esteja na zona de dor, salvo os declarados estáveis por natureza neste ADR. A métrica aponta onde olhar; ela não diz qual estrutura é melhor. Este ADR fixa como os números se leem, quais exceções existem e o que mudou de uma medição para a outra.

## Opções consideradas

1. **Régua fixa, em `metrics/coupling.py`, com leitura declarada e uma exceção justificada.** O script é o mesmo nas três medições; o que o número significa fica escrito aqui.
2. **Reescrever `schemas` para parecer abstrato** (por exemplo, um `Protocol` para cada modelo de dados) e tirá-lo da zona de dor. Mudaria o código para satisfazer a fórmula, sem benefício: os tipos de valor continuam sendo dados.
3. **Importar ou mover código só para tirar um módulo da zona.** As dicas do enunciado proíbem desenhar o código em função da fórmula.
4. **Sem exceção, tratando `schemas` como defeito.** Obrigaria a opção 2 ou 3.

## Decisão

Opção 1.

**A régua** (a mesma de `docs/refactoring-plan.md`, que a define no início): cada módulo `.py` de `app/helpdesk/`, menos os `__init__.py`, é um componente. Dependência é um import, relativo ou absoluto, que resolve para outro componente; biblioteca externa e biblioteca padrão não contam. Ca é quantos componentes importam este; Ce é quantos este importa; I = Ce / (Ce + Ca), ou 0 quando os dois são zero; A = classes abstratas (as que herdam direto de `typing.Protocol` ou `abc.ABC`) ÷ total de classes do módulo, ou 0 quando ele não tem classes; D = |A + I − 1|. Os valores saem arredondados para 2 casas, **meio para cima**.

**As zonas** (definidas em `docs/refactoring-plan.md`):

- **Zona de dor:** A < 0,5, I < 0,5 e D ≥ 0,5. É o componente concreto e estável: muita gente depende dele e ele não tem como mudar sem arrastar os outros.
- **Zona de inutilidade**, simétrica à de dor: A > 0,5, I > 0,5 e D ≥ 0,5 (o triângulo com A + I ≥ 1,5 que o gráfico sombreia). É o componente abstrato que ninguém usa.

O script decide a zona de dor com os valores exatos (frações), não com os arredondados do CSV (`in_pain_zone`); a zona de inutilidade aparece como o triângulo sombreado do gráfico, e a Evidência a confere com os mesmos valores exatos.

**A exceção declarada: `schemas`.** São os modelos Pydantic de entrada e saída (`TicketInput`, `Classification`, `OrderData`, `PeriodInput`, `Topic`, `TopicsReport`, `ReportJob`): tipos de valor do domínio, concretos e sem dependência de outro componente (Ce = 0). Na `main` ele tem Ca = 7, A = 0,00, I = 0,00 e D = 1,00, ou seja, está na zona de dor. É estável por natureza, porque os contratos de entrada e saída das features são fixos pelo enunciado, e abstrair um dado não o torna mais fácil de mudar. É a única exceção, e ela vale só para ele: o componente que chama o gateway (`gateway`) e os componentes das features (`classification`, `suggestion`, `report`, `extraction`) nunca são exceção, e nenhum deles está na zona.

**Como a régua se lê (pontos em que o número engana se lido sem a regra).** A maioria dos pontos está demonstrada na Evidência (e coberta por testes em `tests/metrics/test_coupling.py`):

- O arredondamento é meio para cima, e por isso I + D pode somar 1,01: com Ca = 5 e Ce = 3, I = 0,375 vira 0,38 e D = 0,625 vira 0,63.
- `from .b import *` de um componente conta como dependência; `from . import *` não conta (não aponta para nenhum componente).
- Reexportar um nome pelo `__init__.py` e importá-lo por ali (`from . import Port`) não cria dependência: o `__init__.py` não é componente, e o import não resolve para outro módulo.
- Um alias ou uma herança indireta não é base abstrata: `Base = Protocol` seguido de `class Q(Base)`, ou `class C(P)` com `P` já abstrato, contam como classe concreta. A conta é por base direta e pelo nome (`Protocol`, `typing.Protocol`, `ABC`, `abc.ABC` e as variantes com `[T]`).
- Por isso um adaptador que herda da porta tem A = 0, e não 1: `gateway` (`GatewayLanguageModel(LanguageModel)`), `jobs` (`InMemoryReportJobs(ReportJobs)`) e `tickets` (`JsonlTicketSource(TicketSource)`). A abstração está em `ports`, onde as três interfaces são `Protocol`.
- A borda da zona é estrita: com I = 0,50 o componente está fora. `gateway` e `tickets` têm A = 0,00, I = 0,50 e D = 0,50: ficam fora da zona de dor só porque I não é menor que 0,50. Isso vem da estrutura (um único importador, `main`, e uma única dependência, `ports`); nenhum import foi acrescentado para chegar lá.
- Classes aninhadas e exceções contam como classes do módulo: `ports` tem quatro classes (`LanguageModelUnavailable`, que é uma exceção, e as três portas `Protocol`), então A = 3 ÷ 4 = 0,75.

**A evolução**, nos três CSVs versionados em `metrics/results/` (cada um com o gráfico `.svg` ao lado):

| Medição | Componentes | Na zona de dor | Observação |
|---|---|---|---|
| `v1-coupled` | 9 | `config` (D 1,00), `llm` (I 0,20, D 0,80), `schemas` (D 1,00) | As features importam `config` e `llm` direto (Ce de 3 a 4 em cada) |
| `v2-decoupled` | 9 | `schemas` (D 1,00) | `config` e `llm` deixam de existir; entram `ports` (A 1,00, D 0,00) e `gateway` (I 0,50, D 0,50) |
| `main` | 10 | `schemas` (D 1,00) | Entra `jobs` (I 0,67, D 0,33); `ports` vai a A 0,75, Ce 1 e Ca 8; `schemas` sobe de Ca 5 para 7 |

- **v1 para v2:** a configuração passou a ser lida em `main` e entregue a quem precisa, e o `gateway` substituiu `llm` atrás da porta `LanguageModel`. As features passam de Ce 3 ou 4 para 2 (`ports` e `schemas`), e o I delas cai de 0,75 ou 0,80 para 0,67. O D delas sobe de 0,20 a 0,25 para 0,33: não é regressão, porque com A = 0,00 um I menor afasta a feature da reta A + I = 1, e as duas dependências que restaram são as que o desenho pede (a porta e os tipos de valor). Continuam fora das duas zonas (I = 0,67 > 0,50 e A = 0,00).
- **v2 para `main`:** o único componente novo é `jobs`, o adaptador da fila da F3 (ADR 0004), importado só por `main`. `ports` (que já tinha `LanguageModel` e `TicketSource` na `v2-decoupled`) ganhou a porta `ReportJobs` e a exceção `LanguageModelUnavailable` (três portas e a exceção, A 0,75), passou a importar `schemas` (Ce 0 para 1) e a ser importada por mais componentes (Ca 6 para 8). `schemas` sobe de Ca 5 para 7 porque `ports` e `jobs` passam a usar os tipos do relatório. Nenhum componente novo entra na zona de dor, e nenhum entra na de inutilidade.
- Na `main`, a zona de inutilidade está vazia: o único componente com A > 0,5 é `ports`, e ele tem I = 0,11.

## Consequências

- **Melhor:** a comparação entre as três versões é válida (mesma régua, mesmo script, reprodutível a partir das tags), e a leitura de cada número está escrita num lugar só. A exceção é uma só, justificada, e não esconde nenhum componente que o enunciado proíbe excetuar.
- **Pior:** o número depende de convenções da régua: um adaptador que herda da porta sai com A = 0 e I de 0,50 a 0,67, e o D dele (0,33 a 0,50) fica longe de 0, embora a dependência da porta seja exatamente o desenho pedido; o contraste é com o módulo concreto e estável (A = 0, I = 0, D = 1,00, como `alias` na Evidência). A régua também não vê dependência por reexportação nem por importação dinâmica. Quem ler o CSV sem este ADR pode concluir que as features "pioraram" na `v2-decoupled` (D de 0,20 a 0,25 para 0,33); o `gateway` não existia na `v1-coupled` (o `llm` que ele substituiu tinha D 0,80).
- **A vigiar:** qualquer import novo entre módulos de `app/helpdesk/` muda a métrica; depois de mexer, remeça a `main` (`python metrics/coupling.py app/helpdesk main`) e confira que `metrics/results/` não mudou, ou que a mudança é a esperada.

## Evidência

Na raiz do repositório, com o Python 3.12 ou mais novo (o `python` desta máquina é o 3.11.9 e mediu igual: o script só usa o `ast`).

**A régua e as leituras que o ADR declara.** O script monta num diretório temporário um pacote de teste (um `__init__.py` que reexporta, uma porta, um adaptador que herda dela, um alias de `Protocol`, um `import *`, um import via `__init__` e um módulo com Ca = 5 e Ce = 3) e mede com o `metrics/coupling.py`:

```bash
PYTHONPATH=metrics python - <<'PY'
import tempfile
from pathlib import Path
from coupling import measure, write_csv

files = {
    "__init__.py": "from .ports import Port\n",
    "ports.py": "from typing import Protocol\nclass Port(Protocol): ...\n",
    "adapter.py": "from .ports import Port\nclass Impl(Port): ...\n",
    "alias.py": "from typing import Protocol\nBase = Protocol\nclass Q(Base): ...\n",
    "star.py": "from .ports import *\n",
    "viaini.py": "from . import Port\n",
    "hub.py": "from . import l1, l2, l3\n",
    "l1.py": "", "l2.py": "", "l3.py": "",
}
for n in range(5):
    files[f"u{n}.py"] = "from . import hub\n"
with tempfile.TemporaryDirectory() as tmp:
    pkg = Path(tmp) / "helpdesk"
    pkg.mkdir()
    for name, text in files.items():
        (pkg / name).write_text(text, encoding="utf-8")
    out = Path(tmp) / "demo.csv"
    write_csv(measure(pkg), out)
    keep = ("component", "ports", "adapter", "alias", "star", "viaini", "hub")
    for line in out.read_text(encoding="utf-8").splitlines():
        if line.split(",")[0] in keep:
            print(line)
PY
```

Observado:

```text
component,ca,ce,i,a,d
adapter,0,1,1.00,0.00,0.00
alias,0,0,0.00,0.00,1.00
hub,5,3,0.38,0.00,0.63
ports,2,0,0.00,1.00,0.00
star,0,1,1.00,0.00,0.00
viaini,0,0,0.00,0.00,1.00
```

`adapter` herda da porta e tem A = 0,00; `alias` não é abstrato, apesar do alias de `Protocol`; `hub` mostra I 0,38 + D 0,63 = 1,01; `ports` tem Ca = 2 (`adapter` e o `import *` de `star`), e o import via `__init__` (`viaini`) não conta; `star` depende de `ports` pelo `import *`.

**A `main` hoje: zonas, com os valores exatos.**

```bash
PYTHONPATH=metrics python -c "
from fractions import Fraction
from pathlib import Path
from coupling import measure, in_pain_zone
half = Fraction(1, 2)
rows = measure(Path('app/helpdesk'))
print('dor:', [r.component for r in rows if in_pain_zone(r)])
print('inutilidade:', [r.component for r in rows if r.a > half and r.i > half and r.d >= half])
print('D >= 0,5 com I = 0,50:', [r.component for r in rows if r.i == half and r.d >= half])
"
python metrics/coupling.py app/helpdesk main
git diff --exit-code metrics/results/; echo "diff: código $?"
```

Observado: `dor: ['schemas']`, `inutilidade: []` e `D >= 0,5 com I = 0,50: ['gateway', 'tickets']`; a remedição regrava `main.csv` e `main.svg`, e o `git diff --exit-code` sai com código 0: idênticos aos versionados.

**A evolução, reproduzida a partir das tags** (os comandos do README; as medições regravam os mesmos arquivos):

```bash
git worktree add ../v1-coupled-checkout v1-coupled
python metrics/coupling.py ../v1-coupled-checkout/app/helpdesk v1-coupled
git worktree add ../v2-decoupled-checkout v2-decoupled
python metrics/coupling.py ../v2-decoupled-checkout/app/helpdesk v2-decoupled
git status --short metrics/results/
git worktree remove ../v1-coupled-checkout; git worktree remove ../v2-decoupled-checkout
awk -F, 'FNR>1 && $4<0.5 && $5<0.5 && $6>=0.5 {print FILENAME": "$1" (A="$5", I="$4", D="$6")"}' metrics/results/v1-coupled.csv metrics/results/v2-decoupled.csv metrics/results/main.csv
```

Observado: o `git status --short` não imprime nada (os dois CSVs e os dois gráficos reproduzem os versionados byte a byte), e o `awk`, que lê os valores arredondados do CSV, lista `config`, `llm` e `schemas` na `v1-coupled`, e só `schemas` na `v2-decoupled` e na `main`.
