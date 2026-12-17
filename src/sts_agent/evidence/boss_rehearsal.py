"""Boss practice fights: this act's boss played by CombatSolver's kernel against the deck as it is now.

Why. In the ten Dread runs of 2026-12-14 and 2026-12-16 three of the five deaths on the new strategy were
bosses that the kernel's plan ended with the boss far from dead (Silent at Knowledge Demon 277 of 399, Regent at
Aeonglass 202 of 535, Defect at Queen 143 of 630), and the Silent's deck was as far short at floor 19, when act
2's card rewards began. A damage count from card text needs a model of every way a character deals damage
(Strength, Poison, Shivs, Orbs and Focus, Forge, Osty and Doom) and of the relics; the kernel already plays all
of them. So the deck is tested the way its fights are played. The owner's go-ahead: 2026-12-17.

What. The act's boss fight is built from the observed run (character, deck with upgrades, relics, Max HP, the
mode and ascension), at full HP and with no potions, so it measures the deck and not the belt. It is searched on
``deals`` deals (the seeds differ, so the draws do), each a whole fight. The answer, per boss: how many deals
were won, the enemy HP left and the turns the fight lasted (median over the deals), the damage dealt a turn in
turns 1 to 3 and from turn 4 on, the damage a turn it would have needed to win in the turns it lasted, and
which gap the losses show: ``damage`` when the boss keeps more than ``DAMAGE_GAP_SHARE`` of its HP in the median
lost deal (the deck lasts but cannot kill), ``survival`` when the deck dies with the boss nearly dead.

Limits. The kernel sees the fight's random streams, as CombatSolver does in the game. A boss fight is rebuilt
from its start with the monsters' HP from ``BOSS_MONSTERS`` (CombatSolver's own figures at ascension 10, Dread
where it differs; nothing else is known), so only ascension 10 runs are rehearsed. Card enchantments and relic
counters are not passed. Future picks, rests and potions are not modeled: it says how far the deck is now.
A result is kept per deck, relics, Max HP and boss, so a screen that changes none of them costs nothing.
"""
from __future__ import annotations

import json
import os
import statistics
import subprocess
import time
from pathlib import Path

from ..game.characters import character_key

# The monsters of each boss fight and their HP at ascension 10 (CombatSolver v1.0.9,
# sts2-content/src/monsters/act*.rs; the boss fights the 2026-12-14/16 Dread runs played match). Dread adds HP
# to three of them. The Kin's roster is the one the simulator dealt.
BOSS_MONSTERS = {
    "VANTOM_BOSS": [("VANTOM", 183)],
    "CEREMONIAL_BEAST_BOSS": [("CEREMONIAL_BEAST", 262)],
    "THE_KIN_BOSS": [("KIN_FOLLOWER", 63), ("KIN_FOLLOWER", 62), ("KIN_FOLLOWER", 63), ("KIN_PRIEST", 199)],
    "LAGAVULIN_MATRIARCH_BOSS": [("LAGAVULIN_MATRIARCH", 233)],
    "SOUL_FYSH_BOSS": [("SOUL_FYSH", 221)],
    "WATERFALL_GIANT_BOSS": [("WATERFALL_GIANT", 250)],
    "THE_INSATIABLE_BOSS": [("THE_INSATIABLE", 341)],
    "KNOWLEDGE_DEMON_BOSS": [("KNOWLEDGE_DEMON", 399)],
    "KAISER_CRAB_BOSS": [("CRUSHER", 219), ("ROCKET", 209)],
    "AEONGLASS_BOSS": [("AEONGLASS", 535)],
    "QUEEN_BOSS": [("TORCH_HEAD_AMALGAM", 211), ("QUEEN", 419)],
    "TEST_SUBJECT_BOSS": [("TEST_SUBJECT", 111)],
}
# Bosses that come back with new HP once beaten: the HP left and removed are of the phase reached, so the
# damage a turn needed and the gap are not computed for them.
MULTI_PHASE = frozenset({"TEST_SUBJECT_BOSS"})
DREAD_EXTRA_HP = {"CEREMONIAL_BEAST": 30, "LAGAVULIN_MATRIARCH": 22, "THE_INSATIABLE": 20}
ASCENSION = 10                  # the only ascension the HP above are for
DAMAGE_GAP_SHARE = 0.30         # a lost deal that leaves the boss above this share of its HP is short on damage
KERNEL_ENV = "STS_AGENT_SOLVER_FIGHT"


def _find_kernel() -> Path | None:
    named = os.environ.get(KERNEL_ENV)
    names = ("solver_fight.exe", "solver_fight") if os.name == "nt" else ("solver_fight",)
    repo = Path(__file__).resolve().parents[3]
    places = [Path(named)] if named else [base / "data" / "solver_fight" / "release" / name
                                          for base in (Path.cwd(), repo) for name in names]
    return next((p for p in places if p.is_file()), None)


def boss_enemies(boss_id: str, *, dread: bool) -> list[dict] | None:
    """The boss fight's monsters as the kernel reads them; None for a boss without known HP."""
    roster = BOSS_MONSTERS.get(str(boss_id or "").upper())
    if not roster:
        return None
    return [{"id": m, "hp": hp + (DREAD_EXTRA_HP.get(m, 0) if dread else 0),
             "maxHp": hp + (DREAD_EXTRA_HP.get(m, 0) if dread else 0)} for m, hp in roster]


def deck_spec(deck) -> list[dict]:
    """The observed deck (``current_facts.deck``: id, upgraded, count) as the kernel reads it, one entry a copy."""
    out = []
    for card in deck or []:
        cid = str((card or {}).get("id") or "").upper().removeprefix("CARD.")
        if cid:
            out += [{"id": cid, "upgrades": int(bool(card.get("upgraded")))}] * max(1, int(card.get("count") or 1))
    return out


def _median(values):
    values = [v for v in values if v is not None]
    return round(statistics.median(values), 1) if values else None


class BossRehearsal:
    """Practice fights against this act's boss, on CombatSolver's kernel (``tools/solver_fight``)."""

    def __init__(self, *, deals: int = 6, seconds: float = 8.0, max_seconds: float = 90.0, threads: int = 4,
                 program=None, clock=time.monotonic):
        self.deals, self.seconds, self.max_seconds = max(1, int(deals)), float(seconds), float(max_seconds)
        self.threads = max(1, int(threads))
        self.program = Path(program) if program else _find_kernel()
        self.clock = clock
        self._cache: dict = {}

    def _search(self, spec: dict) -> dict:
        text = subprocess.run([str(self.program)], input=json.dumps(spec), capture_output=True, text=True,
                              timeout=self.seconds + 60, check=True).stdout
        return json.loads(text)

    def for_facts(self, facts: dict, act_boss: dict | None) -> dict:
        """The practice fights for the run in ``facts`` (current_facts) against ``act_boss`` (the coordinator's
        act-boss fact): a dict with ``status`` and, when available, one entry per boss."""
        from ..sim.fights import KERNEL_POLICY     # the kernel's default search settings, as the simulator uses them
        run, player = facts.get("run") or {}, facts.get("player") or {}
        if self.program is None:
            return {"status": "unavailable", "reason": "tools/solver_fight is not built on this machine"}
        if run.get("ascension") != ASCENSION:
            return {"status": "unavailable", "reason": f"boss HP is known for ascension {ASCENSION} only"}
        character = character_key(run.get("character"))
        deck, max_hp = deck_spec(facts.get("deck")), player.get("max_hp")
        if not character or not deck or type(max_hp) is not int:
            return {"status": "unavailable", "reason": "character, deck or Max HP not observed"}
        dread = str(run.get("mode") or run.get("difficulty") or "").lower() == "dread"
        relics = sorted(str(r.get("id") or "").upper().removeprefix("RELIC.") for r in facts.get("relics") or []
                        if r.get("id"))
        slots = facts.get("max_potion_slots") if type(facts.get("max_potion_slots")) is int else 3
        budget = int(self.seconds * 1000)
        bosses, started = [], self.clock()
        for boss in (act_boss or {}).get("bosses") or []:
            bid = str(boss.get("id") or "").upper()
            enemies = boss_enemies(bid, dread=dread)
            if enemies is None:
                bosses.append({"boss": bid, "status": "unavailable", "reason": "no HP known for this boss"})
                continue
            key = (bid, character, dread, max_hp, tuple(sorted((c["id"], c["upgrades"]) for c in deck)), tuple(relics))
            if key in self._cache:
                bosses.append(self._cache[key])
                continue
            spec = {"character": character, "ascension": ASCENSION, "gameMode": "Dread" if dread else "Standard",
                    "dominion": None, "encounter": bid, "room": "Boss", "act": run.get("act") or 1,
                    "floor": run.get("floor") or 1, "mapCol": 0, "mapRow": 0, "hp": max_hp, "maxHp": max_hp,
                    "gold": int(player.get("gold") or 0), "deck": deck, "relics": relics,
                    "potions": [None] * slots, "enemies": enemies,
                    "policy": {**KERNEL_POLICY, "softTimeBudgetMilliseconds": budget},
                    "budgetMs": budget, "threads": self.threads}
            ends, why = [], None
            for deal in range(self.deals):
                if ends and self.clock() - started > self.max_seconds:
                    why = f"stopped after {len(ends)} deals at the {self.max_seconds:.0f}s cap"
                    break
                try:
                    out = self._search({**spec, "seed": f"rehearsal:{bid}:{deal + 1}"})
                except (OSError, ValueError, subprocess.SubprocessError) as exc:
                    why = f"the kernel program failed: {type(exc).__name__}"
                    break
                end = self._ending(out)
                if end is None:
                    why = (f"the kernel does not model {out.get('kind')} {out.get('id')}"
                           if out.get("status") == "unsupported" else "a deal ended without a complete plan")
                    continue
                ends.append(end)
            row = self._summary(bid, boss.get("name"), enemies, ends, why)
            if row["status"] == "available":
                self._cache[key] = row
            bosses.append(row)
        if not bosses:
            return {"status": "unavailable", "reason": "this act's boss is not known"}
        return {"status": "available" if any(b["status"] == "available" for b in bosses) else "unavailable",
                "label": "PRACTICE FIGHTS AGAINST THIS ACT'S BOSS: CombatSolver's kernel played the boss against "
                         "your deck as it is now, at full HP and without potions, on several deals. A measurement "
                         "of the deck, not a forecast of the run.",
                "bosses": bosses,
                "limitations": ["Relics count, potions and card enchantments do not; HP is full Max HP.",
                                "The deck is tested as it is: later picks, upgrades and removals are not modeled.",
                                "Few deals: one card added moves these numbers less than one deal does.",
                                "damage_per_turn turns_1_to_3 and turn_4_on count the HP the boss lost in each turn; "
                                "net_boss_hp_removed is per turn over the whole fight after anything it regained or "
                                "shielded, and is what needed_damage_per_turn compares with."]}

    @staticmethod
    def _ending(out: dict) -> dict | None:
        """One searched deal: won, enemy HP left, the player's HP, the turns played and the damage of each."""
        if not isinstance(out, dict) or out.get("status") != "solved":
            return None
        answer = out.get("answer") or {}
        result = answer.get("result") or {}
        end = result.get("terminal") or {}
        if answer.get("outcome") != "Succeeded" or not end:
            return None
        dead = bool(end.get("playerDead"))
        if not dead and not end.get("allEnemiesDead") and end.get("combatEndedTurn") is None:
            return None
        damage = [int(t.get("enemyHpLost") or 0) for t in result.get("turnOutcomes") or []]
        return {"won": not dead, "enemy_hp_left": int(end.get("enemyHp") or 0), "player_hp": int(end.get("playerHp") or 0),
                "turns": len(damage) or int(end.get("turn") or 0), "damage": damage}

    @staticmethod
    def _summary(bid, name, enemies, ends, why) -> dict:
        total = sum(e["maxHp"] for e in enemies)
        if not ends:
            return {"boss": bid, "status": "unavailable", "reason": why or "no deal was searched"}
        lost = [e for e in ends if not e["won"]]
        won = [e for e in ends if e["won"]]
        early = [sum(e["damage"][:3]) / max(1, min(3, len(e["damage"]))) for e in ends]
        late = [sum(e["damage"][3:]) / len(e["damage"][3:]) for e in ends if len(e["damage"]) > 3]
        row = {"boss": bid, "name": name, "status": "available", "boss_hp": total,
               "deals": len(ends), "won": len(won),
               "median_turns": _median([e["turns"] for e in ends]),
               "damage_per_turn": {"turns_1_to_3": _median(early), "turn_4_on": _median(late),
                                   "net_boss_hp_removed": _median([(total - e["enemy_hp_left"]) / max(1, e["turns"]) for e in ends])}}
        if won:
            row["median_hp_left_when_won"] = _median([e["player_hp"] for e in won])
            row["median_turns_to_win"] = _median([e["turns"] for e in won])
        if lost:
            left, turns = _median([e["enemy_hp_left"] for e in lost]), _median([e["turns"] for e in lost])
            row["median_boss_hp_left_when_lost"] = left
            row["median_turns_survived_when_lost"] = turns
            row["needed_damage_per_turn"] = round(total / turns, 1) if turns else None
        if len(won) * 2 >= len(ends):
            row["gap"] = "none"
        elif bid in MULTI_PHASE:
            for k in ("needed_damage_per_turn",):
                row.pop(k, None)
            row["damage_per_turn"].pop("net_boss_hp_removed", None)
            row["gap"] = "unknown: this boss fights in phases"
        else:
            row["gap"] = "damage" if row["median_boss_hp_left_when_lost"] > DAMAGE_GAP_SHARE * total else "survival"
        if why:
            row["note"] = why
        return row
