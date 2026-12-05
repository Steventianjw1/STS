"""The game builds the agent has a version for, and which one is in use.

A version of the agent belongs to one game build: its deck plans and guidance text
(``evidence.deck_balance``, ``strategic``, ``evidence.expert_grades``) and the CombatSolver
release that plays its delegated fights (``game.combat_solver``). A patch changes cards,
enemies and what good decks look like, so a build names where its plans and guidance are
kept (``tables``): its own, or those of the build it reads them from (``strategy``) while
its own are not written.

One build is in use at a time (``active``): the one named by ``select`` (the configured
``game_build``, when it names a build listed here), else by the environment variable
``STS_AGENT_GAME_BUILD``, else ``DEFAULT``. ``game_pin`` keeps the running game on it.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

ENV = "STS_AGENT_GAME_BUILD"


@dataclass(frozen=True)
class Build:
    key: str                # the agent's name for the build, and the folder name of everything kept for it
    same_as: tuple          # other builds with the same rules and cards (hotfixes, the beta it shipped as)
    live: str               # what has been established against the running game
    solver_release: str     # the CombatSolver release (Torch1230/CombatSolver) that supports the build
    solver_commit: str      # the commit that released it
    solver_requires: tuple  # mods that release needs beside itself, as (mod id, lowest version)
    solver_max_seconds: int             # the longest search that release accepts for one decision
    solver_rust_kernel: bool = False    # whether that release has the native search kernel
    solver_unattended: bool = False     # whether it has the unattended mode a game the agent starts asks for
    strategy: str | None = None         # the build whose deck plans, guidance text and card grades this one reads; None: its own

    @property
    def tables(self) -> str:
        """The key the build's deck plans, guidance text and card evidence are kept under."""
        return self.strategy or self.key


BUILDS = {
    # The build the agent plays. CombatSolver 1.0.0 to 1.0.2 support v0.113.1 (and v0.113.0); from 1.0.3 on it
    # needs v0.114.0, so 1.0.2 is the release for this build. It has no native kernel, no unattended mode and
    # searches a decision for at most 15 seconds.
    "v0.113.1": Build(
        key="v0.113.1", same_as=("v0.113.0",),
        live="live 2026-12-01 (traces/20261201T123509Z-6c1783 and 20261201T154649Z-b8a8f2): mod built against v0.113.1, "
             "one Ironclad A10 run from setup to the second act 3 boss (lost there), every fight played by CombatSolver "
             "1.0.2 through the bridge: hallways, five elites, four bosses, shop purchases and removals; no other "
             "character seen yet",
        solver_release="1.0.2", solver_commit="", solver_requires=(("STS2-RitsuLib", "0.6.11"),),
        solver_max_seconds=15),
    # The current beta. CombatSolver 1.0.6 supports it and is the release the offline comparison in
    # ``game.combat_solver`` measured. It reads v0.113.1's deck plans, guidance and card grades: what v0.114
    # changed for the five characters has not been read into them.
    "v0.114.0": Build(
        key="v0.114.0", same_as=(),
        live="nothing yet: the CombatSolver bridge has not been built against or run on v0.114",
        solver_release="1.0.6", solver_commit="b3398d8ed09972c25cbc25669f41ec18b0af94df",
        solver_requires=(("STS2-RitsuLib", "0.6.16"),), solver_max_seconds=600, solver_rust_kernel=True,
        solver_unattended=True, strategy="v0.113.1"),
}
DEFAULT = "v0.113.1"

_selected: str | None = None


def _norm(value) -> str:
    return str(value or "").strip().lower().removeprefix("v")


def find(build) -> Build | None:
    """The agent's build for a build id as the game or the configuration spells it; None for others."""
    wanted = _norm(build)
    if not wanted:
        return None
    for entry in BUILDS.values():
        if wanted in (_norm(entry.key), *map(_norm, entry.same_as)):
            return entry
    return None


def select(build) -> Build | None:
    """Use the version for ``build`` from here on; returns it, or None (and changes nothing) for an unknown build."""
    global _selected
    entry = find(build)
    if entry is not None:
        _selected = entry.key
    return entry


def active() -> Build:
    """The build in use: the selected one, else the environment's, else the default."""
    return BUILDS[_selected] if _selected else (find(os.environ.get(ENV)) or BUILDS[DEFAULT])


def get(build=None) -> Build:
    """``build`` as a Build (a key, an alias or a Build); the active one for None. Unknown builds raise."""
    if build is None:
        return active()
    if isinstance(build, Build):
        return build
    entry = find(build)
    if entry is None:
        raise KeyError(f"no version of the agent for game build {build!r}; it has {', '.join(BUILDS)}")
    return entry
