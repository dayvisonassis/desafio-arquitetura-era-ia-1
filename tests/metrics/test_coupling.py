from fractions import Fraction
from pathlib import Path

from coupling import ComponentMetrics, in_pain_zone, main, measure, write_csv

REPO_ROOT = Path(__file__).resolve().parents[2]

RELATIVE_PKG = {
    "main.py": "from . import config, llm\nfrom .schemas import X\n",
    "config.py": "",
    "llm.py": "",
    "schemas.py": "",
}


def by(rows):
    return {r.component: r for r in rows}


def test_components_are_modules_with_dotted_paths_except_init(make_pkg):
    pkg = make_pkg(
        {
            "__init__.py": "",
            "config.py": "",
            "adapters/__init__.py": "",
            "adapters/gateway.py": "",
        }
    )
    assert [r.component for r in measure(pkg)] == ["adapters.gateway", "config"]


def test_relative_imports_resolve_to_components(make_pkg):
    rows = by(measure(make_pkg(RELATIVE_PKG)))
    assert rows["main"].ce == 3
    assert rows["config"].ca == rows["llm"].ca == rows["schemas"].ca == 1


def test_parent_relative_import_from_subpackage(make_pkg):
    rows = by(
        measure(
            make_pkg(
                {
                    "adapters/gateway.py": "from ..ports import Gateway\n",
                    "ports.py": "",
                }
            )
        )
    )
    assert rows["adapters.gateway"].ce == 1
    assert rows["ports"].ca == 1


def test_absolute_imports_with_package_name(make_pkg):
    rows = by(
        measure(
            make_pkg(
                {
                    "a.py": (
                        "from helpdesk import config\n"
                        "import helpdesk.llm\n"
                        "from helpdesk.adapters import gateway\n"
                    ),
                    "config.py": "",
                    "llm.py": "",
                    "adapters/gateway.py": "",
                }
            )
        )
    )
    assert rows["a"].ce == 3


def test_external_stdlib_package_and_self_imports_do_not_count(make_pkg):
    rows = by(
        measure(
            make_pkg(
                {
                    "a.py": (
                        "import os\n"
                        "from fastapi import FastAPI\n"
                        "from .adapters import Thing\n"
                        "from . import a\n"
                    ),
                    "adapters/__init__.py": "class Thing: ...\n",
                }
            )
        )
    )
    assert rows["a"].ce == 0


def test_duplicate_and_nested_imports_count_once(make_pkg):
    rows = by(
        measure(
            make_pkg(
                {
                    "a.py": (
                        "from . import b\n"
                        "def f():\n"
                        "    from . import b\n"
                        "from .b import X\n"
                    ),
                    "b.py": "",
                }
            )
        )
    )
    assert rows["a"].ce == 1
    assert rows["b"].ca == 1


def test_star_import_from_component_counts(make_pkg):
    rows = by(
        measure(
            make_pkg(
                {
                    "a.py": "from .b import *\n",
                    "c.py": "from helpdesk.b import *\n",
                    "d.py": "from . import *\n",
                    "b.py": "",
                }
            )
        )
    )
    assert rows["a"].ce == 1
    assert rows["c"].ce == 1
    assert rows["d"].ce == 0
    assert rows["b"].ca == 2


def test_instability(make_pkg, tmp_path):
    rows = by(measure(make_pkg(RELATIVE_PKG)))
    assert rows["main"].i == 1
    assert rows["config"].i == 0

    alone = tmp_path / "alone" / "helpdesk"
    alone.mkdir(parents=True)
    (alone / "solo.py").write_text("", encoding="utf-8")
    assert by(measure(alone))["solo"].i == 0


def test_abstractness_counts_protocol_and_abc_bases(make_pkg):
    pkg = make_pkg(
        {
            "ports.py": (
                "class P(Protocol): ...\n"
                "class Q(typing.Protocol): ...\n"
                "class R(Protocol[T]): ...\n"
                "class V(typing_extensions.Protocol): ...\n"
                "class W(typing.Protocol[T]): ...\n"
                "class S(ABC): ...\n"
                "class U(abc.ABC): ...\n"
                "class C(P): ...\n"
                "class D:\n"
                "    class Inner: ...\n"
            ),
            "plain.py": "x = 1\n",
        }
    )
    rows = by(measure(pkg))
    assert rows["ports"].a == Fraction(7, 10)
    assert rows["plain"].a == 0


def test_distance(make_pkg):
    pkg = make_pkg(
        {
            "a.py": "from . import b\nclass X(ABC): ...\nclass Y: ...\n",
            "b.py": "class Z(Protocol): ...\n",
            "c.py": "from . import b\n",
        }
    )
    rows = measure(pkg)
    assert any(r.a != 0 and r.i != 0 for r in rows)
    for r in rows:
        assert r.d == abs(r.a + r.i - 1)


def test_pain_zone():
    zero = ComponentMetrics("x", 1, 0, Fraction(0), Fraction(0), Fraction(1))
    edge = ComponentMetrics("y", 1, 1, Fraction(1, 2), Fraction(0), Fraction(1, 2))
    assert in_pain_zone(zero) is True
    assert in_pain_zone(edge) is False
    quarter = Fraction(1, 4)
    border = ComponentMetrics("z", 3, 1, quarter, quarter, Fraction(1, 2))
    assert in_pain_zone(border) is True
    half_a = ComponentMetrics("w", 3, 1, quarter, Fraction(1, 2), Fraction(1, 4))
    assert in_pain_zone(half_a) is False


def test_csv_header_order_format_and_rounding(make_pkg, tmp_path):
    files = {"z.py": "", "hub.py": "from . import z\n"}
    for n in range(7):
        files[f"u{n}.py"] = "from . import hub\n"
    rows = measure(make_pkg(files))
    hub = by(rows)["hub"]
    assert (hub.ce, hub.ca) == (1, 7)

    out = tmp_path / "out" / "r.csv"
    write_csv(rows, out)
    raw = out.read_bytes()
    assert b"\r" not in raw
    text = raw.decode("utf-8")
    assert text.startswith("component,ca,ce,i,a,d\n")
    lines = text.splitlines()[1:]
    names = [ln.split(",")[0] for ln in lines]
    assert names == sorted(names)
    fields = {ln.split(",")[0]: ln.split(",") for ln in lines}
    assert fields["hub"][3] == "0.13"
    # D sai do valor exato (7/8), não do I arredondado (daria 0.87).
    assert fields["hub"][5] == "0.88"
    for ln in lines:
        for value in ln.split(",")[3:]:
            assert len(value.split(".")[1]) == 2


def test_cli_writes_results_next_to_script(make_pkg, tmp_path, monkeypatch):
    pkg = make_pkg({"a.py": ""})
    monkeypatch.chdir(tmp_path)
    results = REPO_ROOT / "metrics" / "results"
    existed = results.exists()
    expected = results / "teste-cli.csv"
    try:
        assert main([str(pkg), "teste-cli"]) == 0
        assert expected.is_file()
        assert not (tmp_path / "metrics").exists()
    finally:
        expected.unlink(missing_ok=True)
        (results / "teste-cli.svg").unlink(missing_ok=True)
        if not existed and results.is_dir() and not any(results.iterdir()):
            results.rmdir()


def test_module_with_bom_is_measured(make_pkg):
    pkg = make_pkg({"a.py": "from . import b\n", "b.py": ""})
    (pkg / "a.py").write_bytes("﻿".encode("utf-8") + b"from . import b\n")
    assert by(measure(pkg))["a"].ce == 1


def test_measure_with_dot_keeps_root_package_name(make_pkg, monkeypatch):
    pkg = make_pkg({"a.py": "from helpdesk import b\n", "b.py": ""})
    monkeypatch.chdir(pkg)
    assert by(measure(Path(".")))["a"].ce == 1


def test_cli_reports_syntax_error(make_pkg, capsys):
    pkg = make_pkg({"a.py": "def (:\n"})
    assert main([str(pkg), "teste-sintaxe"]) == 2
    err = capsys.readouterr().err
    assert "a.py" in err and "Python" in err


def test_cli_rejects_missing_source(tmp_path):
    assert main([str(tmp_path / "nao-existe"), "x"]) == 2
