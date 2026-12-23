# Author: Animesh Kumar Dubey
"""Finding the project folders: CREWOPS_HOME, the repository walk, and the error when neither works."""

import pytest

from crewops.common import paths


def test_repository_walk_finds_contracts_and_rules(monkeypatch):
    monkeypatch.delenv("CREWOPS_HOME", raising=False)
    root = paths.project_root()
    assert (root / "contracts").is_dir() and (root / "rules").is_dir()
    assert paths.contracts_dir() == root / "contracts" and paths.rules_dir() == root / "rules"
    assert (paths.rules_dir() / "part117.json").is_file()


def test_crewops_home_wins_as_in_the_container_images(monkeypatch, tmp_path):
    monkeypatch.setenv("CREWOPS_HOME", str(tmp_path))
    assert paths.project_root() == tmp_path
    assert paths.contracts_dir() == tmp_path / "contracts" and paths.rules_dir() == tmp_path / "rules"


def test_outside_the_repository_without_crewops_home_is_an_error(monkeypatch, tmp_path):
    monkeypatch.delenv("CREWOPS_HOME", raising=False)
    (tmp_path / "contracts").mkdir()  # only one of the two folders: not a project root
    fake = tmp_path / "pkg" / "crewops" / "common" / "paths.py"
    fake.parent.mkdir(parents=True)
    fake.write_text("")
    monkeypatch.setattr(paths, "__file__", str(fake))
    with pytest.raises(FileNotFoundError, match="set CREWOPS_HOME"):
        paths.project_root()
