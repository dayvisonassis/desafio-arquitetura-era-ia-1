"""Fixtures dos testes de métricas: põe `metrics/` no sys.path e monta pacotes de teste."""

import sys
from pathlib import Path

import pytest

METRICS_DIR = Path(__file__).resolve().parents[2] / "metrics"
if str(METRICS_DIR) not in sys.path:
    sys.path.insert(0, str(METRICS_DIR))


@pytest.fixture
def make_pkg(tmp_path):
    """Cria `tmp_path/helpdesk` com os arquivos dados (caminho relativo -> conteúdo)."""

    def _make(files: dict[str, str]) -> Path:
        root = tmp_path / "helpdesk"
        root.mkdir()
        for rel, content in files.items():
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        return root

    return _make
