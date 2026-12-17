"""Dread mode's rules as reference data: every Dominion, what each boss gains, and how the act is played under them.

Dread (game v0.113 and later) is a run mode of its own: all ascension 10 modifiers, stronger bosses, a
Dominion on every normal and elite fight of an act, and one more Ascender's Bane at the start of acts 2 and 3.
The Dominion is set by the act's boss (the second boss where an act has two) and is lifted for the boss
fights themselves.

Three sources, kept apart in what the model is given:

* the game's own text for the act's Dominion, read live through the mod (``dread`` on the game state);
* this table. The Dominion effects were read from the game's classes for build v0.113.1 (the amounts are
  the game's constants); the boss changes are the differences the same build's boss classes make in Dread;
* play notes: what experienced players did under each Dominion and how they rated it and its boss. Two
  Dominions have none, and say so. The ratings (which last boss is feared, which act is mild, "the block act")
  are from the owner's guides of 2026-12-16 and 2026-12-17, summaries of ten and nine winning Dread runs by two
  experienced players. Where the two rate a Dominion differently, both ratings are given.

Nothing here is an observation of the current fight.
"""
from __future__ import annotations

import re

RULES = (
    "DREAD MODE. This run is Dread, the game's hardest mode, not a plain ascension 10 run. It has every "
    "ascension 10 modifier and adds three things. (1) A DOMINION: every normal and elite fight of an act is "
    "fought under a standing rule set by that act's boss (in an act with two bosses, by the second one). The "
    "Dominion is lifted for the boss fights themselves. (2) STRONGER BOSSES: each boss has more HP, damage or a "
    "harsher pattern than at ascension 10. (3) One more Ascender's Bane is added to the deck at the start of "
    "act 2 and again at the start of act 3."
)

# key -> boss name, the Dominion on the act's normal and elite fights, what the boss itself gains in Dread,
# and how the act was played under it (None: no tested guidance).
DOMINIONS = {
    "kin": {
        "boss": "The Kin",
        "dominion": "You start every fight with 2 Weak and 2 Frail.",
        "boss_changes": "The fight has 3 Kin Followers instead of 2, each starting at a different move of their "
                        "cycle.",
        "play": None,
    },
    "ceremonialbeast": {
        "boss": "Ceremonial Beast",
        "dominion": "Every enemy gains 1 Ritual (it gains Strength at the end of each of its turns).",
        "boss_changes": "292 HP (262 outside Dread); its Plow threshold is 160; Plow gives it 3 Strength "
                        "(was 2); crossing the threshold gives it 2 Ritual.",
        "play": None,
    },
    "vantom": {
        "boss": "Vantom",
        "dominion": "Every enemy starts with 1 Slippery, 2 in an elite fight; an enemy that joins a fight later "
                    "gains 1. A hit on a Slippery enemy takes only 1 HP and removes one Slippery, so the first "
                    "hit or two on each enemy should be the cheapest ones.",
        "boss_changes": "It starts with 11 Slippery (was 9); Prepare gives it 3 Strength (was 2).",
        "play": "Attacks that hit many times strip Slippery before the damage that matters: a winning burst deck "
                "chose a many-hit finisher over one large hit for this act. Count the hits a turn deals, not only "
                "its damage.",
    },
    "waterfallgiant": {
        "boss": "Waterfall Giant",
        "dominion": "Every enemy explodes when it dies, dealing damage to you that Block absorbs: 3 each in a "
                    "fight with several enemies, 4 in the act's early easy fights, 5 in a later fight against "
                    "one enemy, 7 for an elite.",
        "boss_changes": "It gains 4 Steam Eruption a turn (was 3).",
        "play": "The order of kills is a damage calculation: finish an enemy with Block left over for its "
                "explosion, and count the explosions together when one card kills several enemies at once "
                "(about 12 from a full group). Max HP and healing are worth more this act. Prepare the "
                "upgrades the boss needs early. Rated the easiest of the act 1 bosses.",
    },
    "soulfysh": {
        "boss": "Soul Fysh",
        "dominion": "A Beckon is shuffled into your draw pile at the start of every fight (a Status that costs "
                    "1 to play; left in the hand at the end of the turn it takes 6 HP, past Block).",
        "boss_changes": "Its Beckon move adds 3 Beckons, one each to the draw pile, the discard pile and the "
                        "hand.",
        "play": "Plan every fight around the Beckon: efficient early damage ends fights before it cycles; a "
                "card that Exhausts another card, a discard outlet or spare draw answers it; 1 Energy is the "
                "price when nothing else does. Check that the deck's engine still works with it in the hand. At the "
                "boss the same holds with three Beckons at a time: kill it fast, before they pile up. It is "
                "worse than it looks.",
    },
    "lagavulin": {
        "boss": "Lagavulin Matriarch",
        "dominion": "At the end of your first turn in every fight you lose 1 Strength and 1 Dexterity for the "
                    "rest of that fight.",
        "boss_changes": "255 HP (was 233); Slash 2 deals 16 and gives it 16 Block (was 14); Soul Siphon removes "
                        "3 Strength and 3 Dexterity from you and gives it 2 Strength.",
        "play": "Every attack and every Block card is a point weaker from turn 2 on, which hurts decks of many "
                "small hits and small Blocks most. Value immediate output and decks that do not depend on draw "
                "order over greedy lines. A lucrative fight is refused when the modifier together with Frail "
                "and a bad draw could cost about 50 HP. Rated really scary as an act 1 boss.",
    },
    "knowledgedemon": {
        "boss": "Knowledge Demon",
        "dominion": "At the start of every fight you must choose one of two curses. Sloth: for the whole fight "
                    "you cannot play more than 3 cards a turn. Amnesia: on turn 1 only, you draw 2 fewer cards "
                    "and lose 1 Energy.",
        "boss_changes": "Every option of its Disintegration choice deals 2 more damage.",
        "play": "The choice depends on the deck. Amnesia costs one weak first turn and then is gone: right for "
                "a deck that plays many cheap cards a turn (Shivs, zero-cost cards, draw chains, card-count "
                "combos). Sloth costs nothing to a deck of a few expensive cards that plays three or fewer a "
                "turn anyway, and keeps the first turn whole for a turn-one Power or a fight that must be "
                "answered at once. Before taking a card whose value is playing many cards in one turn, check "
                "that the line can still be carried out under the limit. One player rated this the worst "
                "Dominion by a lot (asked, not faced).",
        "choice": "Sloth or Amnesia is chosen on a card screen as each fight of this act opens. Count how many "
                  "cards the deck needs to play on its best turns: more than 3 means Amnesia; a deck of few "
                  "expensive cards that needs its first turn whole means Sloth.",
    },
    "insatiable": {
        "boss": "The Insatiable",
        "dominion": "At the end of each of your turns you take damage equal to 2 plus the turn number (3 on "
                    "turn 1, 4 on turn 2, and so on). Block absorbs it, which leaves that much less Block for "
                    "the enemies' attacks.",
        "boss_changes": "361 HP (was 341); its Sandpit starts at 3 turns (was 4).",
        "play": "Every fight has a kill clock, and this is rated the most dangerous act 2 Dominion. Fast kills "
                "beat defensive scaling: compare the turn a Poison or other slow plan kills on with the HP the "
                "clock takes by then. Max HP, rests and saved potions are worth more (a winning run with healing "
                "after every fight still rested twice in this act); a long fight for a small reward is a bad "
                "trade; its hallways keep hurting. At the boss the Sandpit is one turn shorter: count before the "
                "fight the damage the deck deals in the turns it leaves, and take the line that survives over "
                "the line that deals most.",
    },
    "kaisercrab": {
        "boss": "Kaiser Crab",
        "dominion": "Every enemy gains 7 Plating: it starts the fight with 7 Block and gains Block equal to its "
                    "Plating at the end of each of its turns; the Plating drops by 1 each turn.",
        "boss_changes": "Both claws start with 14 Plating and Block; Rocket Claw deals 40 (was 35).",
        "play": "Called the block act: every enemy starts behind Block and gains it again each turn, so small "
                "hits are absorbed and fights run longer than their reference data says. It was the hardest "
                "stretch of two winning runs (one hallway fight ended at 3 HP, saved by potions, energy and "
                "replaying a key card). Reasoned from the rule: damage counts only above the Block an enemy "
                "regains, so concentrate it on one enemy in large or multiplied hits, and expect each fight to "
                "cost more HP and potions than projected: a deck without big single hits could not get "
                "through. At the boss: Powers, Weak, then potions on the turn the multiplier is up; one "
                "winning run spent every potion there and entered act 3 with none.",
    },
    "queen": {
        "boss": "Queen",
        "dominion": "At the start of your second turn in every fight you gain 3 Weak, 3 Frail and 3 Vulnerable.",
        "boss_changes": "Torch Head's Strong Tackle deals 37 (was 32); Puppet Strings and You're Mine both come "
                        "on turn 1; Burn Bright gives Torch Head 2 Strength.",
        "play": "Turn 1 is the only clean turn: play Powers and setup then, and front-load burst. From turn 2 "
                "for three turns your attacks deal a quarter less, your Block is a quarter smaller and you take "
                "half as much again. Both players fear this act most: one rated this the worst Dominion by a "
                "lot, the other the boss the most feared. A hallway fight took a run from about 100 HP to near "
                "death: dodge this act's elites, take no extra hallway fight, aim to end each fight in about "
                "five turns. Do not take an answer to this Dominion that loses the current act. The boss binds "
                "cards and its fights run long: Block and Weak count more there than burst; kill the minion "
                "that can be killed (Torch Head, in hindsight), push its phases only when set up, and arrive "
                "with HP and potions for its first turns.",
    },
    "testsubject": {
        "boss": "Test Subject",
        "dominion": "Every enemy gains 3 Strength.",
        "boss_changes": "Phase 1 Enrage gives 4 Strength (was 3); phase 2 Multi-Claw starts at 4 hits (was 3); "
                        "phase 3 Burning Growl gives 6 Strength (was 3).",
        "play": "Rated the mildest act 3 Dominion and the least bad of the last bosses, which does not make its "
                "elites affordable: three more damage on every hit makes multi-hit enemies and elites far more "
                "dangerous (one elite attack dealt 62). Weak and Block that scales matter more; an elite needs "
                "a clear reason. At "
                "the boss, control the phases: in phase 1 play few cards and take the damage with HP rather "
                "than feed its Enrage; play every Power before pushing it to the next phase (a deck that bricks "
                "in phase 2 dies), then burst in the later phases.",
    },
    "aeonglass": {
        "boss": "Aeonglass",
        "dominion": "At the start of each of your turns a Wither is put on top of your draw pile, so it is one "
                    "of the cards you draw (an Unplayable Status; left in the hand at the end of the turn it "
                    "deals 3 damage to you).",
        "boss_changes": "Increasing Intensity shuffles 3 Withers into the draw pile (was 2 into the discard "
                        "pile).",
        "play": "Rated the act 3 Dominion most likely to kill the run, and by one player the worst last boss "
                "by a lot: each turn's hand is one real card short and the Withers pile up, so route around this "
                "act's hallway fights and elites and rest up to the bosses; a weak deck simply dies here. Slow "
                "setup is not enough: concentrate multipliers and burst, count the turn lethal arrives, and add "
                "no filler card under it. Discard outlets, a card that discards the hand for a new one and cards "
                "that Exhaust other cards remove Withers; extra draw partly draws Withers. The boss was won by "
                "burst, killing it in about one pass through the deck with the key Power out early (worth a "
                "potion), and by a deck that Blocked every turn while its damage ticked. Decide before act 3 "
                "which of the two the deck is.",
    },
}
UNTESTED = "No tested guidance for this Dominion: reason from its rule and the enemies' reference data."

# Relics a Dread run does not take, by their name with everything but letters dropped, lower case: the name and
# the reason the decision is given. The owner's rule of 2026-12-17, after the simulated Regent run on seed
# 307766413 took Whispering Earring at an act 3 event and died on floor 42: the relic has the game play the first
# turn of every fight by itself, so neither the plan nor CombatSolver chooses that turn, and in Dread, where the
# first turn is the clean one, that costs more than what the relic gives. The simulator plays it as the game
# does, so this is a choice to make, not a fault to fix. The first guide of 2026-12-16 already called it "not
# pickable on Dread".
UNTAKABLE_RELICS = {
    "whisperingearring": ("Whispering Earring",
                          "the game plays the first turn of every fight by itself, so neither the plan nor the "
                          "fight's search chooses that turn, and in Dread the first turn is often the only clean "
                          "one"),
}
_NAME_FIELDS = ("relic_name", "name", "title", "relic_id", "option_id", "id", "relic")


def untakable_relic(details) -> tuple[str, str] | None:
    """(name, reason) when an offer's details name a relic a Dread run does not take; None otherwise. Only the
    name fields are read, so a description that mentions the relic does not count."""
    if not isinstance(details, dict):
        return None
    for field in _NAME_FIELDS:
        flat = re.sub(r"[^a-z]", "", str(details.get(field) or "").lower()).removeprefix("relic")
        if flat in UNTAKABLE_RELICS:
            return UNTAKABLE_RELICS[flat]
    return None
_ALIASES = {"thekin": "kin", "kinpriest": "kin", "lagavulinmatriarch": "lagavulin", "theinsatiable": "insatiable",
            "thequeen": "queen", "kaisercrabboss": "kaisercrab", "soulfish": "soulfysh"}


def _key(text) -> str | None:
    """The table key behind a boss, encounter or Dominion name or id, or None when it is not in the table."""
    flat = re.sub(r"[^a-z]", "", str(text or "").lower())
    for suffix in ("dominion", "encounter", "boss", "elite"):
        flat = flat.removesuffix(suffix)
    flat = _ALIASES.get(flat, flat)
    if flat in DOMINIONS:
        return flat
    return next((k for k in DOMINIONS if flat and (k in flat or flat in k and len(flat) >= 4)), None)


def entry(*names) -> dict | None:
    """The table row for the first of ``names`` (ids or display names) that names a Dread boss."""
    for name in names:
        key = _key(name)
        if key:
            return DOMINIONS[key]
    return None


def _text(value, limit=400):
    return value.strip()[:limit] if isinstance(value, str) and value.strip() else None


def report(raw) -> dict:
    """The mod's ``dread`` block as observed facts: which boss sets the act's Dominion, whether it is in
    force in the current room, and the game's own description of it. Empty when the mod reports nothing."""
    raw = raw if isinstance(raw, dict) else {}
    tips = []
    for tip in raw.get("dominion_tips") if isinstance(raw.get("dominion_tips"), list) else []:
        if isinstance(tip, dict) and _text(tip.get("title") or tip.get("name")):
            tips.append({"name": _text(tip.get("title") or tip.get("name"), 80),
                         "description": _text(tip.get("description"), 300)})
    out = {
        "dominion_boss": _text(raw.get("dominion_boss"), 80),
        "dominion_boss_id": _text(raw.get("dominion_boss_id"), 80),
        "dominion_id": _text(raw.get("dominion_id"), 80),
        "dominion_active": raw.get("dominion_active") if isinstance(raw.get("dominion_active"), bool) else None,
        "act_bosses": [b[:80] for b in raw.get("act_bosses") or [] if isinstance(b, str) and b.strip()][:3]
        if isinstance(raw.get("act_bosses"), list) else [],
        "game_description": _text(raw.get("dominion_description")),
        "game_tips": tips[:6],
    }
    return {k: v for k, v in out.items() if v not in (None, [], "")}


def facts(reported, act=None) -> dict:
    """``current_facts.dread``: the act's Dominion and the Dread changes to the act's bosses, for every
    decision of a Dread run. ``reported`` is ``report`` of the live state; the table fills in the rest."""
    reported = reported if isinstance(reported, dict) else {}
    row = entry(reported.get("dominion_id"), reported.get("dominion_boss_id"), reported.get("dominion_boss"))
    boss = reported.get("dominion_boss") or (row or {}).get("boss")
    active = reported.get("dominion_active")
    out = {"label": "DREAD RUN (the run's mode, an observed fact). dominion is the standing rule on this act's "
                    "normal and elite fights, set by the act's boss and lifted for the boss fights: "
                    "game_description and game_tips are the game's own words read live; rule, how_it_was_played "
                    "and boss_changes come from a reference table for this game build and from experienced "
                    "players' runs, not from this fight. Ascender's Banes in the deck are the act penalty."}
    if boss or row or reported.get("game_description"):
        dominion = {"set_by_boss": boss,
                    "in_force_now": active,
                    "game_description": reported.get("game_description"),
                    "game_tips": reported.get("game_tips"),
                    "rule": row["dominion"] if row else None,
                    "how_it_was_played": (row["play"] or UNTESTED) if row else UNTESTED}
        if active is False:
            dominion["note"] = "Not in force in this room: the Dominion is lifted for boss fights."
        if row and row.get("choice"):
            dominion["choice_at_fight_start"] = row["choice"]
        out["dominion"] = {k: v for k, v in dominion.items() if v is not None}
    else:
        out["dominion"] = {"note": "The game state does not name this act's Dominion; read the act's boss from "
                                   "the map and look it up in the Dread table of the instructions."}
    changes = []
    for name in reported.get("act_bosses") or ([boss] if boss else []):
        b = entry(name)
        changes.append({"boss": name, "in_dread": b["boss_changes"] if b else
                        "Not in the reference table: assume it is stronger than its ascension 10 data."})
    if changes:
        out["boss_changes"] = changes
    if act in (2, 3):
        out["act_penalty"] = f"An Ascender's Bane was added to the deck when act {act} began."
    return out


def planner_items(block) -> list[dict]:
    """The same facts as opportunities for the strategic planner: one for the Dominion, one per boss."""
    block = block if isinstance(block, dict) else {}
    items = []
    d = block.get("dominion") or {}
    if d:
        tips = "; ".join(f"{t['name']}: {t.get('description') or ''}".strip() for t in d.get("game_tips") or [])
        who = f", set by act boss {d['set_by_boss']}" if d.get("set_by_boss") else ""
        rule = [f"Game text: {d['game_description'][:300]}" if d.get("game_description") else None,
                f"Rule (reference table): {d['rule']}" if d.get("rule") else None,
                f"Terms: {tips[:200]}" if tips else None,
                d.get("note")]
        play = [f"How it was played: {d['how_it_was_played']}" if d.get("how_it_was_played") else None,
                f"Choice at the start of each fight: {d['choice_at_fight_start']}"
                if d.get("choice_at_fight_start") else None]
        # Two entries, so that each fits the planner's bounded details field.
        items.append({"id": "dread:dominion", "kind": "other",
                      "description": f"DREAD RUN: the Dominion on every normal and elite fight of this act{who} "
                                     "(not a choice on this screen). It is lifted for the boss fights.",
                      "details": " ".join(p for p in rule if p) or UNTESTED})
        if any(play):
            items.append({"id": "dread:dominion:play", "kind": "other",
                          "description": f"DREAD RUN: how this act is played under the Dominion{who} "
                                         "(not a choice on this screen).",
                          "details": " ".join(p for p in play if p)})
    for i, b in enumerate(block.get("boss_changes") or []):
        items.append({"id": f"dread:boss:{i + 1}", "kind": "encounter",
                      "description": f"DREAD RUN: what act boss {b['boss']} gains in Dread over its reference data "
                                     "(not a choice on this screen).",
                      "details": b["in_dread"]})
    return items


def table_text() -> str:
    """Every Dominion and Dread boss, for the instructions: the act's boss is known from its map, and the
    next act's is not known until that act begins."""
    lines = []
    for row in DOMINIONS.values():
        lines.append(f"- {row['boss']}. Dominion: {row['dominion']} Boss in Dread: {row['boss_changes']} "
                     f"Played: {row['play'] or UNTESTED}")
    return ("DOMINIONS AND DREAD BOSSES (reference table for this game build; the boss named on the act's map "
            "decides which one applies, and current_facts.dread gives the live one):\n" + "\n".join(lines))
