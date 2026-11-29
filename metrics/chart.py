"""Gráfico A × I (Abstração × Instabilidade) com a Main Sequence, em SVG.

Só biblioteca padrão. A saída é determinística: números com casas fixas.
"""

from fractions import Fraction
from xml.sax.saxutils import escape

from coupling import ComponentMetrics, in_pain_zone

PLOT = 600  # lado da área do gráfico, em pixels
LEFT, TOP, RIGHT, BOTTOM = 80, 60, 40, 80
WIDTH = LEFT + PLOT + RIGHT
HEIGHT = TOP + PLOT + BOTTOM
CHAR_WIDTH = 6.6  # largura estimada de um caractere de 12 px
LABEL_GAP = 12  # distância do rótulo ao topo do ponto
LABEL_ROW = 15  # altura de cada linha de rótulos empilhados
RADIUS = 6

STYLE = (
    "text{font-family:Arial,Helvetica,sans-serif;font-size:12px;fill:#222}"
    ".title{font-size:18px;font-weight:bold}"
    ".axis-title{font-size:14px}"
    ".ms-label{fill:#1b6e1b}"
    ".zone-name{font-weight:bold}"
    ".axis{stroke:#444;stroke-width:1}"
    ".grid{stroke:#ddd;stroke-width:1}"
    ".pain{fill:#d62728;stroke:#7f1d1d;stroke-width:1.5}"
    ".ok{fill:#1f77b4;stroke:#0b3d66;stroke-width:1.5}"
)


def plot_xy(i: float, a: float) -> tuple[float, float]:
    """Converte um ponto (I, A) do gráfico em coordenadas (x, y) do SVG."""
    return LEFT + PLOT * float(i), TOP + PLOT * (1 - float(a))


def _n(value: float) -> str:
    return f"{value:.1f}"


def _tick(value: Fraction) -> str:
    return f"{float(value):.2f}".replace(".", ",")


def _text(x, y, content, extra="") -> str:
    return f'<text x="{_n(x)}" y="{_n(y)}"{extra}>{escape(content)}</text>'


def _polygon(points, fill) -> str:
    coords = " ".join(f"{_n(x)},{_n(y)}" for x, y in points)
    return f'<polygon points="{coords}" fill="{fill}" fill-opacity="0.12"/>'


def _group(rows: list[ComponentMetrics]):
    """Agrupa por posição (I, A): lista de (i, a, nomes ordenados, dor)."""
    groups: dict[tuple[Fraction, Fraction], list[ComponentMetrics]] = {}
    for r in rows:
        groups.setdefault((r.i, r.a), []).append(r)
    result = []
    for (i, a), members in sorted(groups.items()):
        names = ", ".join(sorted(m.component for m in members))
        result.append((i, a, names, any(in_pain_zone(m) for m in members)))
    return result


def _label_levels(groups) -> list[int]:
    """Escolhe a linha (0 = mais baixa) de cada rótulo para não se sobreporem."""
    placed: list[tuple[int, float, float]] = []
    levels = []
    for i, _a, names, _pain in groups:
        x = plot_xy(i, 0)[0]
        half = len(names) * CHAR_WIDTH / 2
        lo, hi = _label_span(i, x, half)
        level = 0
        while any(
            lv == level and lo < p_hi + 4 and p_lo - 4 < hi
            for lv, p_lo, p_hi in placed
        ):
            level += 1
        placed.append((level, lo, hi))
        levels.append(level)
    return levels


def _anchor(i: Fraction) -> str:
    if i <= Fraction(1, 10):
        return "start"
    if i >= Fraction(9, 10):
        return "end"
    return "middle"


def _label_span(i: Fraction, x: float, half: float) -> tuple[float, float]:
    anchor = _anchor(i)
    if anchor == "start":
        return x - RADIUS, x - RADIUS + 2 * half
    if anchor == "end":
        return x + RADIUS - 2 * half, x + RADIUS
    return x - half, x + half


def _label_x(i: Fraction, x: float) -> float:
    anchor = _anchor(i)
    if anchor == "start":
        return x - RADIUS
    if anchor == "end":
        return x + RADIUS
    return x


def render_svg(rows: list[ComponentMetrics], title: str) -> str:
    """Desenha o gráfico A × I e devolve o SVG como texto."""
    left, top = plot_xy(0, 1)
    right, bottom = plot_xy(1, 0)
    out = [
        '<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}">',
        f"<title>{escape(title)}</title>",
        f"<style>{STYLE}</style>",
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="#ffffff"/>',
        _text(
            WIDTH / 2, 30, title,
            ' class="title" text-anchor="middle"',
        ),
        # zonas sombreadas: dor (A + I <= 0,5) e inutilidade (A + I >= 1,5)
        _polygon([plot_xy(0, 0), plot_xy(0.5, 0), plot_xy(0, 0.5)], "#d62728"),
        _polygon([plot_xy(1, 1), plot_xy(0.5, 1), plot_xy(1, 0.5)], "#7f7f7f"),
    ]

    for k in range(5):
        value = Fraction(k, 4)
        x, _ = plot_xy(value, 0)
        _, y = plot_xy(0, value)
        out.append(
            f'<line class="grid" x1="{_n(x)}" y1="{_n(top)}" '
            f'x2="{_n(x)}" y2="{_n(bottom)}"/>'
        )
        out.append(
            f'<line class="grid" x1="{_n(left)}" y1="{_n(y)}" '
            f'x2="{_n(right)}" y2="{_n(y)}"/>'
        )
        out.append(_text(x, bottom + 20, _tick(value), ' text-anchor="middle"'))
        out.append(_text(left - 10, y + 4, _tick(value), ' text-anchor="end"'))

    out.append(
        f'<rect class="axis" x="{_n(left)}" y="{_n(top)}" '
        f'width="{PLOT}" height="{PLOT}" fill="none"/>'
    )
    out.append(
        _text(
            (left + right) / 2, bottom + 50,
            "Instabilidade (I)", ' class="axis-title" text-anchor="middle"',
        )
    )
    out.append(
        _text(
            0, 0, "Abstração (A)",
            ' class="axis-title" text-anchor="middle" '
            f'transform="translate(24 {_n((top + bottom) / 2)}) rotate(-90)"',
        )
    )

    x1, y1 = plot_xy(0, 1)
    x2, y2 = plot_xy(1, 0)
    out.append(
        f'<line id="main-sequence" x1="{_n(x1)}" y1="{_n(y1)}" '
        f'x2="{_n(x2)}" y2="{_n(y2)}" stroke="#2ca02c" '
        'stroke-width="2" stroke-dasharray="6 4"/>'
    )
    mx, my = plot_xy(0.5, 0.5)
    out.append(
        _text(
            mx + 6, my - 8, "Main Sequence",
            f' class="ms-label" transform="rotate(45 {_n(mx + 6)} {_n(my - 8)})"'
            ' text-anchor="middle"',
        )
    )
    zx, zy = plot_xy(0.02, 0.45)
    out.append(_text(zx, zy, "Zona de dor", ' class="zone-name"'))
    ux, uy = plot_xy(0.98, 0.55)
    out.append(
        _text(ux, uy, "Zona de inutilidade", ' class="zone-name" text-anchor="end"')
    )

    groups = _group(rows)
    for i, a, names, pain in groups:
        x, y = plot_xy(i, a)
        out.append(
            f'<circle class="{"pain" if pain else "ok"}" '
            f'cx="{_n(x)}" cy="{_n(y)}" r="{RADIUS}"/>'
        )
    for (i, a, names, _pain), level in zip(groups, _label_levels(groups)):
        x, y = plot_xy(i, a)
        out.append(
            _text(
                _label_x(i, x), y - LABEL_GAP - level * LABEL_ROW, names,
                f' text-anchor="{_anchor(i)}"',
            )
        )
    out.append("</svg>")
    return "\n".join(out) + "\n"
