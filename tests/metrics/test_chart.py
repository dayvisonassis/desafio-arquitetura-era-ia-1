import math
import re
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

from chart import (
    CHAR_WIDTH,
    LABEL_ASCENT,
    LABEL_DESCENT,
    LABEL_PAD,
    LABEL_ROW,
    LEFT,
    PLOT,
    TOP,
    label_box,
    plot_xy,
    render_svg,
)
from coupling import ComponentMetrics, main

SVG = "{http://www.w3.org/2000/svg}"
REPO_ROOT = Path(__file__).resolve().parents[2]
NS = {"s": "http://www.w3.org/2000/svg"}


def row(name, i, a):
    i, a = Fraction(i), Fraction(a)
    return ComponentMetrics(name, 1, 1, i, a, abs(a + i - 1))


ROWS = [
    row("suggestion", "3/4", 0),
    row("classification", "3/4", 0),
    row("extraction", "3/4", 0),
    row("config", 0, 0),
]


def parse(rows=ROWS, title="Main Sequence: teste"):
    return ET.fromstring(render_svg(rows, title))


def fmt(point):
    return f"{point[0]:.1f}", f"{point[1]:.1f}"


def circle_at(root, i, a):
    cx, cy = fmt(plot_xy(i, a))
    found = [
        c
        for c in root.iter("{http://www.w3.org/2000/svg}circle")
        if (c.get("cx"), c.get("cy")) == (cx, cy)
    ]
    assert len(found) == 1
    return found[0]


def test_svg_is_valid_xml_with_title():
    root = parse()
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    texts = ["".join(t.itertext()) for t in root.iter("{http://www.w3.org/2000/svg}text")]
    assert "Main Sequence: teste" in texts


def test_main_sequence_line_from_a1_to_i1():
    root = parse()
    line = root.find(".//s:line[@id='main-sequence']", NS)
    x1, y1 = fmt(plot_xy(0, 1))
    x2, y2 = fmt(plot_xy(1, 0))
    assert (line.get("x1"), line.get("y1")) == (x1, y1)
    assert (line.get("x2"), line.get("y2")) == (x2, y2)


def test_one_marker_per_position_with_joined_labels():
    root = parse()
    assert len(list(root.iter("{http://www.w3.org/2000/svg}circle"))) == 2
    texts = ["".join(t.itertext()) for t in root.iter("{http://www.w3.org/2000/svg}text")]
    assert "classification, extraction, suggestion" in texts


def test_pain_zone_points_are_red():
    root = parse()
    assert circle_at(root, 0, 0).get("class") == "pain"
    assert circle_at(root, Fraction(3, 4), 0).get("class") == "ok"


def test_output_is_deterministic():
    assert render_svg(ROWS, "t") == render_svg(list(reversed(ROWS)), "t")


SPREAD = [
    ("config", 0, 0), ("schemas", 0, 0), ("llm", "1/5", 0),
    ("tickets", "1/2", 0), ("classification", "3/4", 0),
    ("extraction", "3/4", 0), ("suggestion", "3/4", 0), ("report", "4/5", 0),
    ("main", 1, 0), ("ports.llm", 0, 1), ("ports.repository", "1/10", 1),
    ("ports.clock", "3/20", 1), ("adapters.gateway", "1/4", "1/2"),
    ("tickets.ports", "1/2", "1/2"), ("domain.types", 1, 1),
]


def label_boxes(root):
    """Rótulos dos pontos: (texto, caixa), sem títulos, zonas, legenda e ticks."""
    boxes = []
    for t in root.iter(SVG + "text"):
        content = "".join(t.itertext())
        if t.get("class") or re.fullmatch(r"\d,\d\d", content):
            continue
        boxes.append(
            (content, label_box(float(t.get("x")), float(t.get("y")), content,
                                t.get("text-anchor")))
        )
    return boxes


def circle_hits_box(circle, box):
    cx, cy, r = float(circle.get("cx")), float(circle.get("cy")), float(circle.get("r"))
    nx, ny = min(max(cx, box[0]), box[2]), min(max(cy, box[1]), box[3])
    return (cx - nx) ** 2 + (cy - ny) ** 2 < r**2


def overlaps(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def ms_label_box(root):
    """Caixa alinhada aos eixos do texto "Main Sequence", girado 45° em (x, y)."""
    t = next(t for t in root.iter(SVG + "text") if t.get("class") == "ms-label")
    x, y = float(t.get("x")), float(t.get("y"))
    half = len("".join(t.itertext())) * CHAR_WIDTH / 2
    cos = sin = math.sqrt(0.5)
    corners = [
        (x + dx * cos - dy * sin, y + dx * sin + dy * cos)
        for dx in (-half, half)
        for dy in (-LABEL_ASCENT, LABEL_DESCENT)
    ]
    xs, ys = [c[0] for c in corners], [c[1] for c in corners]
    return min(xs), min(ys), max(xs), max(ys)


def test_labels_do_not_overlap_and_stay_inside():
    root = parse([row(*r) for r in SPREAD])
    circles = list(root.iter(SVG + "circle"))
    boxes = label_boxes(root)
    assert len(boxes) == len(circles) == 12
    left, top = plot_xy(0, 1)
    right, bottom = plot_xy(1, 0)
    for content, b in boxes:
        assert left <= b[0] and b[2] <= right, content
        assert top <= b[1] and b[3] <= bottom, content
        for c in circles:
            assert not circle_hits_box(c, b), content
    for k, (name_a, a) in enumerate(boxes):
        for name_b, b in boxes[k + 1:]:
            assert not overlaps(a, b), (name_a, name_b)


def test_adjacent_label_levels_do_not_collide():
    lower = label_box(300, 300, "x", "middle")
    upper = label_box(300, 300 - LABEL_ROW, "x", "middle")
    assert upper[3] + LABEL_PAD <= lower[1]


def test_main_sequence_text_avoids_circles_and_labels():
    root = parse([
        row("center", "1/2", "1/2"), row("near", "11/20", "1/2"),
        # o rótulo natural deste (acima do ponto) cruza o texto da Main Sequence
        row("crossing", "3/10", "16/25"), row("config", 0, 0),
    ])
    t = next(t for t in root.iter(SVG + "text") if t.get("class") == "ms-label")
    on_line = (float(t.get("x")) - 6 - LEFT) / PLOT + (1 - (float(t.get("y")) + 8 - TOP) / PLOT)
    assert abs(on_line - 1) < 0.01  # I + A = 1: o texto fica sobre a linha
    ms = ms_label_box(root)
    for c in root.iter(SVG + "circle"):
        assert not circle_hits_box(c, ms)
    for content, box in label_boxes(root):
        assert not overlaps(box, ms), content


def test_legend_and_zone_names():
    root = parse()
    texts = ["".join(t.itertext()) for t in root.iter("{http://www.w3.org/2000/svg}text")]
    assert "zona de dor: A < 0,5, I < 0,5 e D ≥ 0,5" in texts
    assert "fora da zona de dor" in texts
    assert "Zona de dor" in texts
    assert "Zona de inutilidade" in texts
    assert ".zone-name{" in root.find("s:style", NS).text


def test_cli_writes_svg_next_to_csv(make_pkg, tmp_path, monkeypatch):
    pkg = make_pkg({"a.py": ""})
    monkeypatch.chdir(tmp_path)
    results = REPO_ROOT / "metrics" / "results"
    existed = results.exists()
    csv = results / "teste-cli.csv"
    svg = results / "teste-cli.svg"
    try:
        assert main([str(pkg), "teste-cli"]) == 0
        assert csv.is_file()
        assert svg.is_file()
        text = svg.read_text(encoding="utf-8")
        assert "Main Sequence: teste-cli" in text
        ET.fromstring(text)
    finally:
        csv.unlink(missing_ok=True)
        svg.unlink(missing_ok=True)
        if not existed and results.is_dir() and not any(results.iterdir()):
            results.rmdir()

def test_text_overrides_are_classes_not_attributes():
    """Atributos de apresentação perdem para a regra `text{}` do <style>."""
    root = parse()
    by_text = {
        "".join(t.itertext()): t
        for t in root.iter("{http://www.w3.org/2000/svg}text")
    }
    assert by_text["Main Sequence: teste"].get("class") == "title"
    assert by_text["Instabilidade (I)"].get("class") == "axis-title"
    assert by_text["Abstração (A)"].get("class") == "axis-title"
    assert by_text["Main Sequence"].get("class") == "ms-label"
    for text in by_text.values():
        for attr in ("font-size", "fill", "font-weight"):
            assert text.get(attr) is None
    css = root.find("s:style", NS).text
    for rule in (".title{", ".axis-title{", ".ms-label{"):
        assert rule in css
