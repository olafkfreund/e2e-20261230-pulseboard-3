# AC#13: README.md explains how to install, start and test the service
# (start via `python -m pulseboard`, test via `pytest`).
from pathlib import Path

import pytest

README_PATH = Path(__file__).resolve().parents[2] / ".worktree" / "README.md"


def _find_readme():
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "README.md"
        if candidate.is_file():
            return candidate
        candidate = parent / ".worktree" / "README.md"
        if candidate.is_file():
            return candidate
    return README_PATH


@pytest.fixture
def readme_text():
    path = _find_readme()
    assert path.is_file(), "README.md must exist"
    return path.read_text(encoding="utf-8")


def test_readme_exists_and_not_empty(readme_text):
    assert readme_text.strip() != ""


def test_readme_documents_install(readme_text):
    assert "install" in readme_text.lower()


def test_readme_documents_start_command(readme_text):
    assert "python -m pulseboard" in readme_text


def test_readme_documents_test_command(readme_text):
    assert "pytest" in readme_text
