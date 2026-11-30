"""Gráfico A × I (Abstração × Instabilidade) com a Main Sequence, em SVG.

Só biblioteca padrão. A saída é determinística: números com casas fixas.
"""

from fractions import Fraction
from xml.sax.saxutils import escape

from coupling import ComponentMetrics, in_pain_zone

PLOT = 600  # lado da área do gráfico, em pixels
LEFT, TOP, RIGHT, BOTTOM = 80, 60, 40, 110
WIDTH = LEFT + PLOT + RIGHT
HEIGHT = TOP + PLOT + BOTTOM
CHAR_WIDTH = 6.6  # largura estimada de um caractere de 12 px
LABEL_ASCENT = 11  # altura estimada do texto acima da linha de base
LABEL_DESCENT = 3  # e abaixo dela
LABEL_GAP = 12  # distância da linha de base do rótulo ao centro do ponto
LABEL_PAD = 2  # folga entre caixas de rótulo
LABEL_ROW = LABEL_ASCENT + LABEL_DESCENT + LABEL_PAD  # passo vertical entre candidatas
LABEL_MARGIN = 2  # folga até a borda da área do gráfico
LABEL_LEVELS = 12  # quantos níveis acima/abaixo do ponto são tentados
RADIUS = 6
CIRCLE_GAP = 2  # folga entre um círculo e uma caixa de rótulo

STYLE = (
    "text{font-family:Arial,Helvetica,sans-serif;font-size:12px;fill:#222}"
    ".title{font-size:18px;font-weight:bold}"
    ".axis-title{font-size:14px}"
    ".ms-label{fill:#1b6e1b}"
    ".zone-name{font-weight:bold}"
    ".legend{fill:#333}"
    ".axis{stroke:#444;stroke-width:1}"
    ".grid{stroke:#ddd;stroke-width:1}"
    ".pain{fill:#d62728;stroke:#7f1d1d;stroke-width:1.5}"
    ".ok{fill:#1f77b4;stroke:#0b3d66;stroke-width:1.5}"
)

PAIN_LEGEND = "zona de dor: A < 0,5, I < 0,5 e D ≥ 0,5"
OK_LEGEND = "fora da zona de dor"

Box = tuple[float, float, float, float]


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


def label_box(x: float, y: float, text: str, anchor: str) -> Box:
    """Caixa estimada (x0, y0, x1, y1) de um texto de 12 px com linha de base y.

    É a única medida de rótulo do gráfico: o posicionamento e os testes a usam.
    """
    width = len(text) * CHAR_WIDTH
    if anchor == "start":
        x0 = x
    elif anchor == "end":
        x0 = x - width
    else:
        x0 = x - width / 2
    return x0, y - LABEL_ASCENT, x0 + width, y + LABEL_DESCENT


def _overlap(a: Box, b: Box, pad: float = 0) -> bool:
    return (
        a[0] < b[2] + pad
        and b[0] < a[2] + pad
        and a[1] < b[3] + pad
        and b[1] < a[3] + pad
    )


def _hits_circle(box: Box, circles, radius: float) -> bool:
    for cx, cy in circles:
        nearest_x = min(max(cx, box[0]), box[2])
        nearest_y = min(max(cy, box[1]), box[3])
        if (cx - nearest_x) ** 2 + (cy - nearest_y) ** 2 < radius**2:
            return True
    return False


def _inside_plot(box: Box) -> bool:
    left, top = plot_xy(0, 1)
    right, bottom = plot_xy(1, 0)
    return (
        box[0] >= left + LABEL_MARGIN
        and box[2] <= right - LABEL_MARGIN
        and box[1] >= top + LABEL_MARGIN
        and box[3] <= bottom - LABEL_MARGIN
    )


def _anchor(i: Fraction) -> str:
    if i <= Fraction(1, 10):
        return "start"
    if i >= Fraction(9, 10):
        return "end"
    return "middle"


def _label_x(i: Fraction, x: float, names: str) -> float:
    """x do texto: junto ao ponto, deslocado se a caixa passaria da borda."""
    anchor = _anchor(i)
    if anchor == "start":
        x -= RADIUS
    elif anchor == "end":
        x += RADIUS
    box = label_box(x, 0, names, anchor)
    left, _ = plot_xy(0, 1)
    right, _ = plot_xy(1, 0)
    if box[0] < left + LABEL_MARGIN:
        x += left + LABEL_MARGIN - box[0]
    elif box[2] > right - LABEL_MARGIN:
        x -= box[2] - (right - LABEL_MARGIN)
    return x


MS_TEXT = "Main Sequence"
MS_POSITIONS = (Fraction(1, 2), Fraction(3, 10), Fraction(7, 10), Fraction(1, 5), Fraction(4, 5))
SQRT_HALF = 0.5**0.5


def _ms_box(x: float, y: float) -> Box:
    """Caixa alinhada aos eixos do texto da Main Sequence, girado 45° em (x, y)."""
    half = len(MS_TEXT) * CHAR_WIDTH / 2
    xs, ys = [], []
    for dx in (-half, half):
        for dy in (-LABEL_ASCENT, LABEL_DESCENT):
            xs.append(x + (dx - dy) * SQRT_HALF)
            ys.append(y + (dx + dy) * SQRT_HALF)
    return min(xs), min(ys), max(xs), max(ys)


MS_OFFSET = (6, -8)  # (dx, dy) do texto em relação ao ponto da linha


def _ms_anchor(circles) -> tuple[float, float]:
    """Primeira posição sobre a linha cujo texto não toca nenhum círculo.

    Se todas as posições candidatas tocam algum círculo, recua em silêncio para
    I = 1/2 (o meio da linha): o texto pode então cobrir um ponto, mas o
    gráfico sempre traz o nome da Main Sequence.
    """
    dx, dy = MS_OFFSET
    for i in MS_POSITIONS:
        px, py = plot_xy(i, 1 - i)
        x, y = px + dx, py + dy
        if not _hits_circle(_ms_box(x, y), circles, RADIUS + CIRCLE_GAP):
            return x, y
    px, py = plot_xy(0.5, 0.5)
    return px + dx, py + dy


def _candidate_baselines(cy: float):
    """Linhas de base candidatas, em ordem: acima, abaixo, mais acima, mais abaixo..."""
    for level in range(LABEL_LEVELS):
        yield cy - LABEL_GAP - level * LABEL_ROW
        yield cy + RADIUS + LABEL_ASCENT + 2 + level * LABEL_ROW


def _place_labels(groups, obstacles: list[Box]) -> list[tuple[float, float, str]]:
    """Escolhe (x, y, âncora) de cada rótulo, na ordem dos grupos.

    A primeira posição candidata cuja caixa fica dentro do gráfico, sem cruzar
    caixas já postas, `obstacles` nem círculos, vence. Se nenhuma serve, usa a
    primeira candidata (o teste de sobreposição acusa o caso).
    """
    circles = [plot_xy(i, a) for i, a, _names, _pain in groups]
    boxes = list(obstacles)
    placed = []
    for (i, a, names, _pain), (cx, cy) in zip(groups, circles):
        anchor = _anchor(i)
        x = _label_x(i, cx, names)
        chosen = None
        for y in _candidate_baselines(cy):
            box = label_box(x, y, names, anchor)
            if (
                _inside_plot(box)
                and not any(_overlap(box, other, LABEL_PAD) for other in boxes)
                and not _hits_circle(box, circles, RADIUS + CIRCLE_GAP)
            ):
                chosen = y
                break
        if chosen is None:
            chosen = cy - LABEL_GAP
        boxes.append(label_box(x, chosen, names, anchor))
        placed.append((x, chosen, anchor))
    return placed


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
    groups = _group(rows)
    circles = [plot_xy(i, a) for i, a, _names, _pain in groups]
    mx, my = _ms_anchor(circles)
    out.append(
        _text(
            mx, my, MS_TEXT,
            f' class="ms-label" transform="rotate(45 {_n(mx)} {_n(my)})"'
            ' text-anchor="middle"',
        )
    )
    # nomes das zonas dentro dos triângulos
    pain_name, useless_name = "Zona de dor", "Zona de inutilidade"
    zx, zy = plot_xy(0.04, 0.2)
    out.append(_text(zx, zy, pain_name, ' class="zone-name"'))
    ux, uy = plot_xy(0.96, 0.8)
    out.append(
        _text(ux, uy, useless_name, ' class="zone-name" text-anchor="end"')
    )

    for i, a, _names, pain in groups:
        x, y = plot_xy(i, a)
        out.append(
            f'<circle class="{"pain" if pain else "ok"}" '
            f'cx="{_n(x)}" cy="{_n(y)}" r="{RADIUS}"/>'
        )
    # o texto em negrito das zonas é mais largo que a estimativa: folga extra
    ms = _ms_box(mx, my)
    obstacles = [(ms[0] - LABEL_PAD, ms[1] - LABEL_PAD, ms[2] + LABEL_PAD, ms[3] + LABEL_PAD)]
    for box in (
        label_box(zx, zy, pain_name, "start"),
        label_box(ux, uy, useless_name, "end"),
    ):
        obstacles.append((box[0] - 8, box[1], box[2] + 8, box[3]))
    for (_i, _a, names, _pain), (x, y, anchor) in zip(
        groups, _place_labels(groups, obstacles)
    ):
        out.append(_text(x, y, names, f' text-anchor="{anchor}"'))

    # legenda abaixo do título do eixo x, fora da área do gráfico
    legend_y = bottom + 92
    second_x = left + 18 + len(PAIN_LEGEND) * CHAR_WIDTH + 30
    for marker_x, css, label in (
        (left, "pain", PAIN_LEGEND),
        (second_x - 18, "ok", OK_LEGEND),
    ):
        out.append(
            f'<rect class="{css}" x="{_n(marker_x)}" y="{_n(legend_y - 10)}" '
            'width="12" height="12" rx="6"/>'
        )
        out.append(_text(marker_x + 18, legend_y, label, ' class="legend"'))
    out.append("</svg>")
    return "\n".join(out) + "\n"
