"""How strong an offered card is by itself: what the best players rate it, and what the owner knows.

The deck balance (``deck_balance``) says which role a card fills, never whether the card is good. This module
supplies that reading for each card offered at a reward or a shop:

- ``expert``: the grade the best players' tier lists give the card, their views and conditions, what the game
  changed in the card since, and the cards that do the same job (``expert_grades``). It is the main guide to a
  card's strength, weighed against what the deck needs.
- ``owner_note``: what the person running the agent knows about a card. A note outranks the grade, as the
  owner's guidance on a boss outranks the rules over its data (``boss_demands``).

No pick, buy or win statistics are read: what players took is not shown to the model.
"""
from __future__ import annotations

from ..game import builds
from . import expert_grades
from ..game.characters import character_key

BUILDS = ("v0.113.1",)
STRONG, WEAK = "strong", "weak"

# What the owner said of single cards after watching the first live v0.111 run (2026-11-26), by character
# and card id: (verdict, the reason in their words).
OWNER_NOTES = {
    "IRONCLAD": {
        "BATTLE_TRANCE": (STRONG, "one of the best cards on the character"),
        "UNMOVABLE": (STRONG, "one of the best block engines in the game"),
        # Said of the v0.111 card; v0.113 reworked it (15 Block and cheaper Attacks, no Block from Strength).
        "EXPECT_A_FIGHT": (WEAK, "a horrible card (said of the card before v0.113 reworked it: read its current text)"),
        "DISMANTLE": (WEAK, "a horrible card"),
        # 2026-12-10, after it was taken on floor 2 of a Dread run over Twin Strike.
        "TRUE_GRIT": (WEAK, "generally a bad card: 7 Block and a random Exhaust that can take a card the deck "
                            "needs. Never a first-floor pick, where the deck needs damage"),
    },
}
# Upgrades the owner ranks: card id -> the note shown with that card's upgrade evidence.
OWNER_UPGRADE_NOTES = {
    "IRONCLAD": {
        "STAMPEDE": "its upgrade costs 1 less energy: a much better upgrade than Bash's",
    },
}
OWNER = "Owner's guidance: "


def active() -> bool:
    """Whether the game build in use carries card strength in its frames."""
    return builds.active().tables in BUILDS


def _id(value) -> str:
    return str(value or "").strip().upper().replace(" ", "_").removesuffix("+")


def owner_note(character, card_id) -> tuple | None:
    return (OWNER_NOTES.get(character_key(character) or "") or {}).get(_id(card_id))


def upgrade_note(character, card_id) -> str | None:
    note = (OWNER_UPGRADE_NOTES.get(character_key(character) or "") or {}).get(_id(card_id))
    return OWNER + note if note else None


def well_graded(character, card) -> bool:
    """Whether the best players grade the card S or A, or the owner calls it strong."""
    note = owner_note(character, card.get("id") or card.get("card_id"))
    if note:
        return note[0] == STRONG
    found = expert_grades.lookup(character, card)
    return bool(found) and found[1]["grade"] in ("S", "A")


def offers(cards, character, deck=None, *, grid=False) -> dict | None:
    """The strength reading of each offered card, or None when no card is offered.

    ``cards`` are (action_id, card details) pairs, ``deck`` the permanent deck (for the same-job comparison).
    ``grid``: the cards are those of a card grid (to add, remove, transform or upgrade), not a reward or shop."""
    rows = []
    for action_id, card in cards:
        row = {"action_id": action_id, "name": card.get("name") or card.get("card_name")}
        expert = expert_grades.offer(character, card, deck) if expert_grades.active() else None
        if expert:
            row["expert"] = expert
        else:
            row["expert"] = None    # not on the players' lists (another character's card, a colorless or event card)
        note = owner_note(character, card.get("id") or card.get("card_id"))
        if note:
            row["owner_note"] = OWNER + note[1]
            row["owner_verdict"] = note[0]
        rows.append(row)
    if not rows:
        return None
    return {
        "label": ("CARD STRENGTH OF THE CARDS ON THIS GRID: the best players' combined tier-list grade of each with its "
                  "reasons, and the owner's notes. A low grade marks a card to remove or transform, a high grade one "
                  "to keep, upgrade or add; what this deck needs decides between cards of similar grade." if grid else
                  "CARD STRENGTH: the best players' combined tier-list grade of each offered card with its reasons, the "
                  "cards that do the same job, and the owner's notes. The main guide to how good a card is; what "
                  "this deck needs decides whether that strength is needed now."),
        "basis": "expert: " + expert_grades.BASIS + " same_job lists, for each job the card does, the deck's cards "
                 "that already do it and stronger cards for it that may be offered later. expert null: the "
                 "lists do not rate the card, so judge it from its text. An owner_note outranks the grade.",
        "cards": rows,
    }
