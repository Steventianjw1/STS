"""What the best players' tier lists say about single cards, and which cards do the same job.

The main guide to what a card is worth: the planner and every card decision read these grades and the
players' own reasons first (``planner_text``, ``decision.prompts`` CARD STRENGTH), and weigh them with what
the deck in hand needs. An S card that solves nothing this deck lacks can still be worth less than a B card
that answers the fight it is losing; the grade says how strong the players rate the card, the deck says
whether that strength is needed now.

Sources (``expert_grades_v0113.json``, one entry per character and card id):
- NaveGreed, "NEW Tier Lists For ALL Characters | Patch v0.111.0" (2026-11-10): every card, from his linked
  TierMaker charts.
- Opem, "Final Tier Lists Beta Patch v0.111.0" (2026-11-12): his untapped.gg boards read from video frames,
  partly legible; where only a high or low half was read the tier is given as "S or A" or "C or D".
- Older lists by JapaneseExport, Opem and vmService (v0.98.2 to v0.110.1, or dated): counted only for a card
  whose text did not change between that list's patch and v0.111.
No list by these players for v0.113 was found (searched 2026-12-01), so the game build in use, v0.113.1, reads
the v0.111 grades. v0.113 changed seven of the graded cards (patch notes of v0.113.0; v0.113.1 changed none):
each carries ``changed``, which says what is different and is shown beside its grade.
grade: S >= 85, A >= 68, B >= 50, C >= 30, D below, on points S 90 / A 75 / B 60 / C 40 / D 20 (a list's tier
above its S: 100). Owner's rule of 2026-12-09: every list weighs the same and none is named. Each player who
rates the card is one voice (two editions of one player's list are averaged into it; a view from before the
card changed counts half), and the score is the plain mean of the voices. Before that date the first list
weighed 50-70%. disputed: the highest and lowest tier given are two or more apart. views: how many lists rate
the card and the tiers they gave, best first, in the common S to D letters. jobs: what the card's text does
(AoE, Block, card draw, Weak, Shivs, Frost orbs, Star gain, Doom, ...). notes: the conditions and reasons the
lists give, merged into one statement per card.

The players are named here only, as the record of where the data came from. The data file and every text a
model reads give one combined judgment: no player is named, labelled or set against another.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from ..game import builds
from ..game.characters import character_key

BUILDS = ("v0.113.1",)
DATA = Path(__file__).with_name("expert_grades_v0113.json")
STRONGER_BY = 15        # points a same-job card must lead by to be named as stronger
MAX_NAMED = 3

BASIS = ("grade: the combined judgment of the best players' tier lists, every list weighing the same: S, A, B, C, D. "
         "It says how strong the card is in a typical deck. views: how many lists rate the card and the tiers they "
         "gave, best first. disputed: the lists are two tiers or more apart, so the card's worth depends on the deck "
         "(notes say on what). changed: the game changed the card after the lists were made, and says how.")


def active() -> bool:
    return builds.active().tables in BUILDS


@lru_cache(maxsize=1)
def _data() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))["characters"]


def _norm(value) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower().removesuffix("+"))


@lru_cache(maxsize=8)
def _by_name(character: str) -> dict:
    return {_norm(e["name"]): cid for cid, e in _data().get(character, {}).items()}


def _table(character) -> dict:
    return _data().get(character_key(character) or "", {})


def lookup(character, card) -> tuple[str, dict] | None:
    """(card id, entry) for a card dict (id, else name) of this character; None when the lists do not rate it."""
    key = character_key(character) or ""
    table = _data().get(key, {})
    cid = str(card.get("id") or card.get("card_id") or "").strip().upper().removeprefix("CARD.").removesuffix("+")
    for cand in (cid, re.sub(r"_(IRONCLAD|SILENT|DEFECT|REGENT|NECROBINDER)$", "", cid)):
        if cand in table:
            return cand, table[cand]
    cid = _by_name(key).get(_norm(card.get("name") or card.get("card_name")))
    return (cid, table[cid]) if cid else None


def _named(entry) -> str:
    return f"{entry['name']} ({entry['grade']})"


def offer(character, card, deck=None) -> dict | None:
    """The lists' combined view of one offered card and how it compares with cards that do the same job."""
    found = lookup(character, card)
    if not found:
        return None
    cid, e = found
    row = {"grade": e["grade"], "views": e["views"], "jobs": e["jobs"]}
    for k in ("disputed", "notes", "changed"):
        if e.get(k):
            row[k] = e[k]
    held, seen = {}, set()
    for c in deck or []:
        if not isinstance(c, dict):
            continue
        hit = lookup(character, c)
        if hit and hit[0] not in seen:
            seen.add(hit[0])
            held[hit[0]] = hit[1]
    table = _table(character)
    same = []
    for job in e["jobs"]:
        in_deck = [_named(h) for i, h in held.items() if job in h["jobs"] and i != cid]
        stronger = sorted((o for i, o in table.items() if i != cid and job in o["jobs"] and o["type"] == e["type"]
                           and o["score"] >= e["score"] + STRONGER_BY), key=lambda o: -o["score"])
        item = {"job": job}
        if in_deck:
            item["deck_already_has"] = in_deck[:6]
        if stronger:
            item["stronger_for_this_job"] = [_named(o) for o in stronger[:MAX_NAMED]]
        if len(item) > 1:
            same.append(item)
    if same:
        row["same_job"] = same
    return row


def deck_text(character, deck) -> str | None:
    """The grades of the deck's rated cards, best first, for the planner's removal and upgrade judgments."""
    rows, seen = [], set()
    for c in deck or []:
        if not isinstance(c, dict):
            continue
        hit = lookup(character, c)
        if hit and hit[0] not in seen:
            seen.add(hit[0])
            rows.append(hit[1])
    if not rows:
        return None
    rows.sort(key=lambda e: -e["score"])
    disputed = [e["name"] for e in rows if e.get("disputed")]
    changed = [e["name"] for e in rows if e.get("changed")]
    return ("The best players' grades of the deck's rated cards (starters are not rated): "
            + ", ".join(_named(e) for e in rows) + "."
            + (f" Graded far apart by the lists, so worth what this deck makes of them: {', '.join(disputed)}." if disputed else "")
            + (f" Changed by the game since the grades: {', '.join(changed)}." if changed else "")
            + " A low-graded card that does no job the deck needs is a removal target; a high-graded one is "
              "an upgrade target when its upgrade does something.")


def upgrade_hint(character, card_id) -> str | None:
    e = _table(character).get(str(card_id or "").strip().upper().removesuffix("+"))
    return f"Expert note: {e['upgrade']}" if e and e.get("upgrade") else None


def _ladder(character, job, n=5) -> str:
    rows = sorted((e for e in _table(character).values() if job in e["jobs"]), key=lambda e: -e["score"])
    return ", ".join(_named(e) for e in rows[:n])


# What a run of each character loses to and how its packages are chosen: one statement per character, merged from
# the reasons the tier lists give. Where the lists disagreed the statement gives the condition that decides.
FAILURE_POINTS = {
    "IRONCLAD": (
        "Ironclad runs fail first at fights with several enemies and at the act boss's long fight. For the first, "
        "one good AoE card is taken while the deck still loses to several enemies (Inferno best); the common AoE "
        "cards are weak on their own merits, so one is enough and none is needed once the deck handles those "
        "fights. For the boss: Primal Force and Corruption are the reliable scalers; Demon Form is one when taken "
        "early in a deck that can afford its setup turn, Barricade only in a deck built on Block that stays; "
        "Rampage is an emergency answer for an act 1 boss only. Vulnerable should not rest on Break alone: the "
        "boss with Artifact needs a repeatable source (Tremble, Taunt). The top tier is draw, energy and Block "
        "engines rather than raw damage."),
    "SILENT": (
        "Shivs are built over Poison: Phantom Blades, Accuracy and Infinite Blades get a deck into Shivs cleanly, "
        "while Poison cards feel weak without Accelerant. Poison is taken to solve a specific fight (the Waterfall "
        "Giant, the Eels), and a deck already in Shivs stops taking it: hybrid decks do not pay off. The Silent "
        "rarely has spare energy, so zero-cost Block is worth more than it looks, and a Sly card is strong only in "
        "a deck that holds the discard outlet and the energy to use it."),
    "DEFECT": (
        "The Status engine is Status generators (Overclock, Boost Away, TURBO) paired with Flak Cannon; Compact was "
        "nerfed and no longer covers it. Frost and Focus remain the Block core."),
    "REGENT": (
        "Rule of thumb: a card costing more than 3 Stars is usually weak. Act 1 several-enemy fights: Astral Pulse "
        "handles the Frog Parasite and the Eels, Collision Course the Skulking Colony. Orbit is a key card: runs "
        "are lost for want of it. Glow, Alignment and Spoils of Battle are rated for decks small enough to cycle, "
        "so count them at their grade only in such a deck. Upgrade-hungry cards (Quasar, Supermassive, Photon Cut) "
        "are weak until upgraded."),
    "NECROBINDER": (
        "Early runs fail in hallway fights: Defy, Deathbringer, Bone Shards, Delay and Enfeebling Touch answer them, "
        "and Bone Shards falls off in acts 2 and 3. Late bosses are answered by Lethality plus a big attack "
        "(Eradicate first, Squeeze a little behind it, The Scythe); The Scythe is worth most taken early, until "
        "late act 2. Move off relying on Unleash early, or the deck is stuck trading Block for damage. Forbidden "
        "Grimoire is a top card for boss fights and backfires while hallway fights are still the problem."),
}
_LADDER_JOBS = {
    "IRONCLAD": ("AoE", "Block", "Card draw", "Energy", "Vulnerable", "Damage scaling power", "Block scaling power"),
    "SILENT": ("Shivs", "Block", "Card draw", "AoE", "Weak / enemy Strength loss", "Poison", "Block scaling power"),
    "DEFECT": ("Frost orbs", "Status", "Card draw", "Block scaling power", "Damage scaling power", "AoE", "Energy"),
    "REGENT": ("Star spender", "Star gain", "AoE", "Block", "Forge", "Card draw"),
    "NECROBINDER": ("Doom", "Osty", "Block", "Energy", "Card draw", "Single-target damage"),
}


def guide_text(character) -> str | None:
    """What the best players say a run of this character loses to, and their best-graded cards for each job: the
    part of their guide that both the planner and every decision outside combat read."""
    key = character_key(character) or ""
    if not active() or key not in FAILURE_POINTS:
        return None
    ladders = "; ".join(f"{job}: {_ladder(key, job)}" for job in _LADDER_JOBS[key])
    return (f"WHAT THE BEST PLAYERS SAY OF THE {key}. {FAILURE_POINTS[key]}\n"
            f"Their best-graded cards per job (grade in brackets; the job, not the grade, is the point): {ladders}.")


def planner_text(character) -> str | None:
    """The best players' guide for the strategic planner: how to weigh grades, then ``guide_text``."""
    guide = guide_text(character)
    if guide is None:
        return None
    return (
        "THE BEST PLAYERS' CARD GRADES AND STRATEGY ARE THE MAIN GUIDE. The best players' tier lists, every list "
        "weighing the same, are combined into one grade for every card, S, A, B, C or D, by how reliably the card "
        "fixes what this character's runs lose to: current_facts.opportunities \"expert_grades\" gives the deck's, "
        "and card rewards and shops show each offered card's grade, the tiers the lists gave, its conditions, and which "
        "cards do the same job. Build the plan from them first: what this character's runs lose to (below), the "
        "best-graded cards for each job, and the character's deck guidance say what a strong deck of this character "
        "is made of, and the deck's counts (deck_balance) and the act boss say which of those jobs this deck still "
        "lacks. A grade is not a reason on its own: an S card that solves nothing the deck lacks can be worth less "
        "than a B card that answers the fight it is losing; between two cards that do the same job the higher grade "
        "usually does it better, and a card adds less when the deck already holds a stronger one for that job. Where "
        "the lists are far apart (disputed), a note attaches a condition, or the game changed the card after it was "
        "graded (changed), the deck's situation and the card's current text decide. Use the grades in standing_plan: name "
        "the well-graded cards that answer each deck_needs entry, write skip_rule so that a well-graded card for a "
        "job the deck needs passes it, and give removal_targets and upgrade_targets a reason that weighs grade and "
        "job.\n" + guide)
