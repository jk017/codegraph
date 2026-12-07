import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codegraph.config import load  # noqa: E402
from codegraph.indexer import run_index  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "repo"


def make_cfg(root: Path, provider: str = "hash", extra: str = ""):
    (root / "codegraph.toml").write_text(f'[embedding]\nprovider = "{provider}"\n{extra}')
    return load(root / "codegraph.toml")


@pytest.fixture
def repo(tmp_path):
    dst = tmp_path / "repo"
    shutil.copytree(FIXTURE, dst)
    return dst


@pytest.fixture
def indexed(repo):
    cfg = make_cfg(repo)
    run_index(cfg, log=lambda m: None)
    return cfg
