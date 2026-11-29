import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

from chart import plot_xy, render_svg
from coupling import ComponentMetrics, main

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
    assert render_svg(ROWS, "t") == render_svg(list(ROWS), "t")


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
    """Atributos de apresentaÃ§Ã£o perdem para a regra `text{}` do <style>."""
    root = parse()
    by_text = {
        "".join(t.itertext()): t
        for t in root.iter("{http://www.w3.org/2000/svg}text")
    }
    assert by_text["Main Sequence: teste"].get("class") == "title"
    assert by_text["Instabilidade (I)"].get("class") == "axis-title"
    assert by_text["AbstraÃ§Ã£o (A)"].get("class") == "axis-title"
    assert by_text["Main Sequence"].get("class") == "ms-label"
    for text in by_text.values():
        for attr in ("font-size", "fill", "font-weight"):
            assert text.get(attr) is None
    css = root.find("s:style", NS).text
    for rule in (".title{", ".axis-title{", ".ms-label{"):
        assert rule in css
