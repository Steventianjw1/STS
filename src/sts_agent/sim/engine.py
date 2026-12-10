"""Where the simulator and its text data are found.

The simulator is Spire Mentor's ``sts2_rs`` Python module. It is not in this repository: build it from
Mentor's source into ``data/engine`` (ignored by Git), or name the folder that holds it in
``STS_AGENT_ENGINE_DIR``:

    git clone --depth 1 https://github.com/tfriedel/spire-mentor.git data/mentor_build
    python -m pip install --target data/engine ./data/mentor_build/sts2-rs/crates/sts2-py

The build needs ``rustup`` (the source pins its own Rust), a C linker and network access to GitHub, crates.io
and PyPI. The checkout itself is read too (``source_dir``): the game's English text for every card, relic,
potion, event and monster is in it, and the simulator names things by id only.
"""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

from ..game import builds

ENGINE_ENV = "STS_AGENT_ENGINE_DIR"         # a folder holding the sts2_rs module
SOURCE_ENV = "STS_AGENT_MENTOR_SOURCE"      # a checkout of tfriedel/spire-mentor
REPO = Path(__file__).resolve().parents[3]
# The simulator models whole game builds; a hotfix build plays by the rules of the build it patches.
ENGINE_VERSIONS = {"v0.113.1": "v0.113.0", "v0.114.0": "v0.114.0"}

_engine = None


class EngineError(Exception):
    pass


def _candidates(env, *relative) -> list[Path]:
    named = os.environ.get(env)
    if named:
        return [Path(named)]
    found = []
    for folder in relative:
        for base in (Path.cwd(), REPO):
            if base / folder not in found:
                found.append(base / folder)
    return found


def load():
    """The ``sts2_rs`` module, imported from the folder that holds it."""
    global _engine
    if _engine is None:
        folders = _candidates(ENGINE_ENV, "data/engine")
        folder = next((f for f in folders if any(f.glob("sts2_rs*"))), None)
        if folder is None:
            raise EngineError("Spire Mentor's simulator (sts2_rs) was not found in "
                              + " or ".join(str(f) for f in folders) + f"; build it there (see sts_agent/sim/engine.py) "
                              f"or name its folder in {ENGINE_ENV}")
        sys.path.insert(0, str(folder))
        try:
            _engine = importlib.import_module("sts2_rs")
        except ImportError as exc:
            raise EngineError(f"could not load the simulator from {folder}: {exc}") from exc
        finally:
            sys.path.remove(str(folder))
    return _engine


def source_dir() -> Path:
    """A checkout of Spire Mentor's source, for the game text it carries."""
    folders = _candidates(SOURCE_ENV, "data/mentor_build", "data/mentor_source")
    for folder in folders:
        if (folder / "sts2-pycli").is_dir():
            return folder
    raise EngineError("the simulator's game text needs a checkout of Spire Mentor's source; none found in "
                      + " or ".join(str(f) for f in folders) + f". Clone tfriedel/spire-mentor there or name it in {SOURCE_ENV}")


def game_version(build=None) -> str:
    """The simulator's name for the rules of the agent's game build."""
    key = builds.get(build).key
    if key not in ENGINE_VERSIONS:
        raise EngineError(f"the simulator has no rules for game build {key}")
    return ENGINE_VERSIONS[key]


def fingerprint(rs) -> dict:
    """What was simulated with: the simulator's source commit and the rules it played."""
    return {"simulator": "sts2_rs (tfriedel/spire-mentor)", "simulator_commit": rs.build_git(),
            "rules": game_version()}
