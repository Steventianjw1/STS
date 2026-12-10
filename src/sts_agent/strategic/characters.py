"""Each character's version of the strategy: which guidance the planner and the decisions get.

A strategy belongs to a game build (``game.builds``): the text describes that build's cards. Every
character has its own module (``strategic.v0113``), written from what the best players say and
rate: their tier lists (``evidence.expert_grades``), the reasons they give in their videos, one
narrated run for three of the characters, and the owner's guidance. It reads the deck balance with
its own plan and tracks (``evidence.deck_balance``). ``strategy_for`` answers for the build in use; a
character none of this knows plays by Ironclad's version.

A second set stands beside it for Dread mode (``strategic.dread``, ``game.modes``): each character's standard
deck guidance followed by what Dread changes (the Ironclad's is a deck plan of its own, built on fast damage, with
its own order of purchases at a shop), the mode's general guidance, and a route stance of its own in place of the
standard stance on elites by act. A run reads one set or the other, never both.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..game import builds, modes
from ..game.characters import character_key
from .dread import general as dread_general
from .v0113 import defect, ironclad, necrobinder, regent, silent


@dataclass(frozen=True)
class CharacterStrategy:
    key: str
    prompt_version: str | None      # None: the shared planner prompt's own version
    deck_guidance: str | None
    elite_guidance: str | None
    act_stance: bool                # whether the shared stance on elites by act applies as well (after elite_guidance)
    own_balance: bool               # whether the deck balance is read with the character's plan and tracks
    mode: str = modes.STANDARD      # the run mode this version is for
    mode_guidance: str | None = None    # the planner's section on the mode itself (rules, general play, routes)
    shop_note: str | None = None        # the shop screen's line on what gold goes to, in place of "relics come first"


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


def _dread(key, module) -> CharacterStrategy:
    # The Dread route stance replaces the standard stance on elites by act for every character.
    return CharacterStrategy(key, module.PROMPT_VERSION, module.DECK_GUIDANCE, module.ELITE_GUIDANCE,
                             act_stance=False, own_balance=True, mode=modes.DREAD,
                             mode_guidance=dread_general.planner_text(), shop_note=getattr(module, "SHOP_NOTE", None))


def _dread_set() -> dict:
    from .dread import defect as d, ironclad as i, necrobinder as n, regent as r, silent as s
    return {"IRONCLAD": _dread("IRONCLAD", i), "SILENT": _dread("SILENT", s), "NECROBINDER": _dread("NECROBINDER", n),
            "REGENT": _dread("REGENT", r), "DEFECT": _dread("DEFECT", d)}


DREAD_STRATEGIES_BY_BUILD = {"v0.113.1": _dread_set()}


def strategies(build=None, mode=None) -> dict:
    """Every character's strategy for ``build`` (the build in use when None) in ``mode`` (standard when None).
    A build with no Dread set of its own plays Dread by its standard one."""
    tables = builds.get(build).tables
    if mode == modes.DREAD and tables in DREAD_STRATEGIES_BY_BUILD:
        return DREAD_STRATEGIES_BY_BUILD[tables]
    return STRATEGIES_BY_BUILD[tables]


def strategy_for(character, build=None, mode=None) -> CharacterStrategy:
    """The strategy version of ``character`` (a game ID or display name); Ironclad's for anything else."""
    table = strategies(build, mode)
    return table.get(character_key(character) or "IRONCLAD", table["IRONCLAD"])
