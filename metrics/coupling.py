"""Mede o acoplamento de um pacote Python (Ca, Ce, I, A e D de Robert Martin).

Régua fixa: cada módulo `.py` da pasta medida (subpastas incluídas, exceto
`__init__.py`) é um componente, identificado pelo caminho com pontos. Uma
dependência é um import (relativo ou absoluto) que resolve para outro
componente; bibliotecas externas e da biblioteca padrão não contam.

Uso: python metrics/coupling.py <src> <name>
Grava metrics/results/<name>.csv e <name>.svg (pasta relativa a este script).
"""

import argparse
import ast
import sys
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from pathlib import Path

RESULTS_DIR = Path(__file__).resolve().parent / "results"
HEADER = "component,ca,ce,i,a,d"
ABSTRACT_BASES = {
    "Protocol",
    "typing.Protocol",
    "typing_extensions.Protocol",
    "ABC",
    "abc.ABC",
}


@dataclass(frozen=True)
class ComponentMetrics:
    component: str
    ca: int
    ce: int
    i: Fraction
    a: Fraction
    d: Fraction


def _module_files(src: Path) -> dict[str, Path]:
    """Mapeia nome pontuado -> arquivo, ignorando os `__init__.py`."""
    files = {}
    for path in src.rglob("*.py"):
        if path.name == "__init__.py":
            continue
        rel = path.relative_to(src).with_suffix("")
        files[".".join(rel.parts)] = path
    return files


def _longest_component(dotted: str, components: set[str]) -> str | None:
    parts = dotted.split(".") if dotted else []
    for size in range(len(parts), 0, -1):
        candidate = ".".join(parts[:size])
        if candidate in components:
            return candidate
    return None


def _base_name(node: ast.expr) -> str:
    if isinstance(node, ast.Subscript):
        node = node.value
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _base_name(node.value)
        return f"{prefix}.{node.attr}" if prefix else ""
    return ""


def _dependencies(
    tree: ast.AST, module: str, root: str, components: set[str]
) -> set[str]:
    package = module.split(".")[:-1]
    deps: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] != root:
                    continue
                dep = _longest_component(".".join(parts[1:]), components)
                if dep:
                    deps.add(dep)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                keep = len(package) - (node.level - 1)
                if keep < 0:
                    continue
                base = package[:keep]
                if node.module:
                    base = base + node.module.split(".")
            else:
                parts = (node.module or "").split(".")
                if parts[0] != root:
                    continue
                base = parts[1:]
            for alias in node.names:
                named = ".".join(base + [alias.name])
                if alias.name != "*" and named in components:
                    deps.add(named)
                elif ".".join(base) in components:
                    deps.add(".".join(base))
    deps.discard(module)
    return deps


def _abstractness(tree: ast.AST) -> Fraction:
    classes = [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
    if not classes:
        return Fraction(0)
    abstract = sum(
        any(_base_name(base) in ABSTRACT_BASES for base in cls.bases)
        for cls in classes
    )
    return Fraction(abstract, len(classes))


def measure(src: Path) -> list[ComponentMetrics]:
    """Mede todos os componentes da pasta `src`, ordenados por nome."""
    src = src.resolve()
    files = _module_files(src)
    components = set(files)
    efferent: dict[str, set[str]] = {}
    abstractness: dict[str, Fraction] = {}
    for name, path in files.items():
        tree = ast.parse(path.read_bytes(), filename=str(path))
        efferent[name] = _dependencies(tree, name, src.name, components)
        abstractness[name] = _abstractness(tree)

    rows = []
    for name in sorted(components):
        ce = len(efferent[name])
        ca = sum(name in deps for deps in efferent.values())
        i = Fraction(ce, ce + ca) if ce + ca else Fraction(0)
        a = abstractness[name]
        rows.append(ComponentMetrics(name, ca, ce, i, a, abs(a + i - 1)))
    return rows


def in_pain_zone(row: ComponentMetrics) -> bool:
    """Zona de dor: A < 0,5, I < 0,5 e D >= 0,5, com os valores exatos."""
    half = Fraction(1, 2)
    return row.a < half and row.i < half and row.d >= half


def _fmt(value: Fraction) -> str:
    exact = Decimal(value.numerator) / Decimal(value.denominator)
    return str(exact.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def write_csv(rows: list[ComponentMetrics], path: Path) -> None:
    """Grava o CSV (LF, UTF-8), com I, A e D em 2 casas, meio para cima."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [HEADER]
    for r in sorted(rows, key=lambda r: r.component):
        lines.append(
            f"{r.component},{r.ca},{r.ce},{_fmt(r.i)},{_fmt(r.a)},{_fmt(r.d)}"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mede o acoplamento de um pacote.")
    parser.add_argument("src", help="pasta do pacote (ex.: app/helpdesk)")
    parser.add_argument("name", help="nome do resultado (grava metrics/results/<name>.csv e <name>.svg)")
    args = parser.parse_args(argv)

    src = Path(args.src)
    if not src.is_dir() or not _module_files(src):
        print(
            f"Pasta inexistente ou sem módulos .py: {src}",
            file=sys.stderr,
        )
        return 2
    # Import tardio: `chart` importa `coupling` (ciclo chart -> coupling).
    from chart import render_svg

    try:
        rows = measure(src)
    except SyntaxError as error:
        version = ".".join(map(str, sys.version_info[:3]))
        print(
            f"Erro de sintaxe em {error.filename} (linha {error.lineno}): "
            f"{error.msg}. Python em uso: {version}; use Python 3.12+.",
            file=sys.stderr,
        )
        return 2
    out = RESULTS_DIR / f"{args.name}.csv"
    write_csv(rows, out)
    svg = RESULTS_DIR / f"{args.name}.svg"
    svg.write_text(
        render_svg(rows, f"Main Sequence: {args.name}"),
        encoding="utf-8",
        newline="\n",
    )
    print(out)
    print(svg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
