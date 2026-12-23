"""Finds the project folders (contracts, rules) from anywhere inside the repository or image."""

# Author: Animesh Kumar Dubey
import os
from pathlib import Path


def project_root() -> Path:
    """The aviation/crewops folder, or CREWOPS_HOME when set (as in the container images)."""
    env = os.environ.get("CREWOPS_HOME")
    if env:
        return Path(env)
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "contracts").is_dir() and (parent / "rules").is_dir():
            return parent
    raise FileNotFoundError("Cannot find the CrewOps project root; set CREWOPS_HOME")


def contracts_dir() -> Path:
    return project_root() / "contracts"


def rules_dir() -> Path:
    return project_root() / "rules"
