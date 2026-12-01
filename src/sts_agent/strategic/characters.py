"""Each character's version of the strategy: which guidance the planner and the decisions get.

A strategy belongs to a game build (``game.builds``): the text describes that build's cards. Every
character has its own module (``strategic.v0113``), written from what the best players say and
rate: their tier lists (``evidence.expert_grades``), the reasons they give in their videos, one
narrated run for three of the characters, and the owner's guidance. It reads the deck balance with
its own plan and tracks (``evidence.deck_balance``). ``strategy_for`` answers for the build in use; a
character none of this knows plays by Ironclad's version.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..game import builds
from ..game.characters import character_key
from .v0113 import defect, ironclad, necrobinder, regent, silent


@dataclass(frozen=True)
class CharacterStrategy:
    key: str
    prompt_version: str | None      # None: the shared planner prompt's own version
    deck_guidance: str | None
    elite_guidance: str | None
    act_stance: bool                # whether the shared stance on elites by act applies as well (after elite_guidance)
    own_balance: bool               # whether the deck balance is read with the character's plan and tracks


def _own(key, module, *, act_stance) -> CharacterStrategy:
    return CharacterStrategy(key, module.PROMPT_VERSION, module.DECK_GUIDANCE, module.ELITE_GUIDANCE,
                             act_stance=act_stance, own_balance=True)


STRATEGIES_BY_BUILD = {
    "v0.113.1": {
        "IRONCLAD": _own("IRONCLAD", ironclad, act_stance=True),
        # The Silent and the Necrobinder take elites selectively in every act: their own stance replaces the shared one.
        "SILENT": _own("SILENT", silent, act_stance=False),
        "NECROBINDER": _own("NECROBINDER", necrobinder, act_stance=False),
        "REGENT": _own("REGENT", regent, act_stance=True),
        "DEFECT": _own("DEFECT", defect, act_stance=True),
    },
}


def strategies(build=None) -> dict:
    """Every character's strategy for ``build`` (the build in use when None)."""
    return STRATEGIES_BY_BUILD[builds.get(build).tables]


def strategy_for(character, build=None) -> CharacterStrategy:
    """The strategy version of ``character`` (a game ID or display name); Ironclad's for anything else."""
    table = strategies(build)
    return table.get(character_key(character) or "IRONCLAD", table["IRONCLAD"])
