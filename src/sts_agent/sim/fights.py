"""Who plays the fights of a simulated run.

The live agent does not play its fights: it hands each one to CombatSolver through the Autobattle bridge. A
simulated run does the same, and the simulator client hands the fight to a fight player here. A fight player
has ``describe()`` (what plays, for logs and traces) and ``play(client, policy)``, which plays the fight that is
open in ``client.rm`` to its end and returns what it has to report. ``policy`` is the CombatSolver settings the
agent sent for the fight, by CombatSolver's own names (``game.combat_solver``).

``KernelFights`` is CombatSolver's own search: its Rust kernel, asked through the entry its mod calls, with the
agent's potion prices and boss settings. The kernel searches its own simulator, not Spire Mentor's, so the fight
is rebuilt there from its start (who fights, deck, relics, potions, health, the monsters and their health),
played there, and its end is written back to the run: health, maximum health, the potions drunk, and the
fight won or lost. What that leaves out, plainly:

* the two simulators shuffle and roll differently, so the fight CombatSolver plays is the same matchup but not
  the same draws the simulated run would have dealt;
* the kernel models v0.114.0; a run on the simulator's v0.113.0 rules meets cards and monsters as v0.114 has them
  inside a fight;
* only what is listed above is written back: gold, relic counters and permanent card changes made inside a
  fight are not, and counters a relic carried into the fight start from nothing;
* the release for v0.113.1 (CombatSolver 1.0.2) has no kernel: there the mod searches the running game with
  its C# search. The kernel is the same author's port of that search, not the code the live agent's fights run.

The kernel is not in this repository. ``tools/solver_fight`` is a small program that hands it one fight; build
it against a checkout of CombatSolver (both under ``data``, which Git ignores), or name the built program in
``STS_AGENT_SOLVER_FIGHT``:

    git clone --depth 1 https://github.com/Torch1230/CombatSolver.git data/combatsolver
    cargo build --release --manifest-path tools/solver_fight/Cargo.toml --target-dir data/solver_fight

A fight that opens on picking one card (Knowledge Demon's Dominion: Sloth or Amnesia) is searched once per card
by ``tools/solver_fight``, and the pick whose plan ends best is played and reported as ``opening_choice``. In the
game that pick is the agent's own, made on a card screen before CombatSolver plays; here the model is not asked.
A fight that opens on discarding any number of cards (Gambling Chip) is searched once with no discard and once
per card in hand discarded alone, the same way; a pick that opens a second choice is opened one level deeper.

A fight whose plan the kernel cannot write out (``CapabilityMiss``: its search took a line it has no projection
for) is dealt again, up to ``REDEALS`` deals, and the deal that was played is reported as ``dealt``.

A hallway or elite fight that opens with priced potions on the belt (``game.combat_solver``: the agent's price
for a potion there) is searched once for each way of using them (``combat_solver.potion_variations``: as priced,
with no potion, with each potion alone, with all of them free), from the same deal, and the plan that keeps
most HP after the price of what it drinks is the one played (``combat_solver.choose_variation``). The report
names it and every ending compared as ``potion_choice``. A boss fight is searched once, as before, and so is
Battleworn Dummy's fight, where the agent locks the potions or prices them out (``combat_solver.dummy_reward``).

A fight the kernel cannot build or finish (a card, monster or relic it does not model, a plan that ends before
the fight does) is played by ``SearchFights`` and reported as such.

``SearchFights`` is the simulator's own search (Spire Mentor's deployed combat policy) with the fight's random
streams open to it, which is the kind of knowledge CombatSolver has in the game. It is not CombatSolver: the
search, its evaluation and its potion pricing are Mentor's, and the agent's potion prices are not applied.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from ..game import combat_solver
from . import engine
from .catalog import snake

FORESIGHT_ENV = "STS2_RUNAI_HONEST"     # the simulator's switch for what its search may see; "0" = everything
KERNEL_ENV = "STS_AGENT_SOLVER_FIGHT"   # the built tools/solver_fight program
# CombatSolver's default search profile and settings (its SolverSearchProfile.Default and SolverSettingsData),
# as its mod sends them to the kernel; the agent's fight policy is laid over them.
KERNEL_POLICY = {
    "potionPolicy": "Smart", "potionDirectives": [], "potionHpThresholdOverrides": {}, "predictPotionReward": False,
    "relicStrategyEnabled": True, "relicCounterRules": [], "ignoreLongTermRewards": False,
    "actTransitionBossHpStrategy": "ProgressionFirst", "finalBossHpStrategy": "ProgressionFirst",
    "acceptableBattleHpLoss": 0, "stopAtAcceptableBattleHpLoss": True, "useBeamWidthPortfolio": True,
    "useNoveltyPortfolio": False, "useEarlyTurnExploration": False, "beamWidth": 96, "maxExpandedNodes": 150_000,
    "maxCardBranchesPerNode": 64, "maxPileChoiceBranchesPerAction": 18, "maxHandChoiceBranchesPerAction": 24,
}
REDEALS = 4     # how many deals of one fight the kernel is asked for before the fight goes to the fallback
_AGENT_KEYS = ("potionDirectives", "predictPotionReward", "relicStrategyEnabled", "actTransitionBossHpStrategy",
               "finalBossHpStrategy")


class FightError(engine.EngineError):
    pass


class SearchFights:
    """Spire Mentor's combat search, seeing the fight's random streams."""

    def __init__(self, *, sims: int = 4000, boss_sims: int = 12000, seed: int = 0):
        self.sims, self.boss_sims, self.seed = int(sims), int(boss_sims), int(seed)
        self._agent = None

    def describe(self) -> dict:
        rs = engine.load()
        return {"engine": "spire_mentor_search", "label": "Spire Mentor's search with foresight (not CombatSolver)",
                "version": rs.build_git()[:12], "sims": self.sims, "boss_sims": self.boss_sims,
                "sees_random_streams": True, "applies_agent_potion_prices": False}

    def play(self, client, policy: dict) -> dict:
        rs, rm = client.rs, client.rm
        previous = os.environ.get(FORESIGHT_ENV)
        os.environ[FORESIGHT_ENV] = "0"
        try:
            if self._agent is None:
                self._agent = rs.MctsCombatAgent(seed=self.seed, sims=self.sims, boss_sims=self.boss_sims)
            steps = 0
            while client.in_combat():
                if self._agent.step(rm) is None:
                    raise FightError("the simulator's search found no action in an open fight")
                steps += 1
                if steps > 5000:
                    raise FightError("the fight did not end in 5000 actions")
        finally:
            if previous is None:
                os.environ.pop(FORESIGHT_ENV, None)
            else:
                os.environ[FORESIGHT_ENV] = previous
        ignored = bool((policy or {}).get("potionHpThresholdOverrides"))
        return {"player": "spire_mentor_search", "status": "played", "actions": steps,
                **({"note": "the agent's potion prices for this fight were not applied"} if ignored else {})}


def _value(fact):
    return fact() if callable(fact) else fact


class KernelFights:
    """CombatSolver's Rust kernel, playing each fight from its start in its own simulator."""

    def __init__(self, *, seconds: float | None = None, threads: int = 4, fallback=None, program=None):
        self.seconds = float(seconds) if seconds else None      # a cap on one search, under the agent's own
        self.threads = max(1, int(threads))
        self.fallback = fallback or SearchFights()
        self.program = Path(program) if program else self._find()
        try:
            self.kernel = json.loads(self._run(["--version"], None, 30))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise FightError(f"{self.program} did not answer: {exc}") from exc

    @staticmethod
    def _find() -> Path:
        named = os.environ.get(KERNEL_ENV)
        names = ("solver_fight.exe", "solver_fight") if os.name == "nt" else ("solver_fight",)
        places = [Path(named)] if named else [base / "data" / "solver_fight" / "release" / name
                                              for base in (Path.cwd(), engine.REPO) for name in names]
        found = next((p for p in places if p.is_file()), None)
        if found is None:
            raise FightError("the program that plays a fight with CombatSolver's kernel was not found in "
                             + " or ".join(str(p) for p in places) + "; build it (see tools/solver_fight/Cargo.toml) "
                             f"or name it in {KERNEL_ENV}")
        return found

    def _run(self, arguments, text, timeout) -> str:
        return subprocess.run([str(self.program), *arguments], input=text, capture_output=True, text=True,
                              timeout=timeout, check=True).stdout

    def describe(self) -> dict:
        return {"engine": "combatsolver_kernel", "version": self.kernel.get("kernelRules"),
                "label": f"CombatSolver's Rust kernel ({self.kernel.get('kernelRules')} rules) in its own simulator, "
                         "each fight rebuilt from its start",
                "sees_random_streams": True, "applies_agent_potion_prices": True, "seconds_cap": self.seconds,
                "fallback": self.fallback.describe()}

    def play(self, client, policy: dict) -> dict:
        try:
            fight, belt = self._fight(client, policy or {})
            out = json.loads(self._run([], json.dumps(fight), fight["budgetMs"] / 1000 + 60))
            # A plan the kernel cannot write out (its search took a line it has no projection for, such as a
            # created card that plays another with a choice) says nothing about the matchup: the fight is dealt
            # again, as the draws are not the simulated run's in any case.
            deal = 1
            while self._capability_miss(out) and deal < REDEALS:
                deal += 1
                out = json.loads(self._run([], json.dumps({**fight, "seed": f"{fight['seed']}:deal{deal}"}),
                                           fight["budgetMs"] / 1000 + 60))
            if deal > 1:
                fight = {**fight, "seed": f"{fight['seed']}:deal{deal}"}
            out, potion_choice = self._with_potions_compared(fight, out)
        except FightError as exc:
            return self._other(client, policy, str(exc))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            return self._other(client, policy, f"the kernel program failed: {exc}")
        if out.get("status") != "solved":
            return self._other(client, policy, f"the kernel does not model {out.get('kind')} {out.get('id')}"
                               if out.get("status") == "unsupported" else str(out.get("error")))
        answer = out.get("answer") or {}
        result = answer.get("result") or {}
        end = result.get("terminal") or {}
        if answer.get("outcome") != "Succeeded" or not end:
            return self._other(client, policy, f"the kernel's search answered {answer.get('outcome')}: "
                                               f"{answer.get('failureCode') or ''} {answer.get('error') or ''}".strip())
        dead = bool(end.get("playerDead"))
        if not dead and end.get("combatEndedTurn") is None and not end.get("allEnemiesDead"):
            return self._other(client, policy, "the kernel's plan stops before the fight ends "
                                               f"({end.get('searchBoundary')}, turn {end.get('turn')})")
        rm, used = client.rm, [use for use in result.get("potionUses") or [] if isinstance(use.get("slot"), int)]
        if dead:
            # The kernel's plan already spent any revive (Lizard Tail), so the simulated run's own revive is spent
            # by a second death. Probed 2026-12-16 on the built simulator: with an unused Lizard Tail the first
            # HP 0 and end of turn left the run open, the second ended it. A choice the fight opens on (Gambling
            # Chip's discard) is not cleared by ``debug_clear_pending_choices`` and holds the end of turn back:
            # it is answered first, with nothing picked where that is offered.
            for _ in range(3):
                rm.set_player(hp=0)
                rm.debug_clear_pending_choices()
                for _ in range(10):
                    choices = [a for a in rm.available_actions() if a.get("action") == "combat_resolve_choice"]
                    if not choices:
                        break
                    rm.take_action(next((a for a in choices if a.get("option") is None), choices[0]))
                rm.take_action({"action": "end_turn"})
                if rm.is_over():
                    break
            if not rm.is_over():
                raise FightError("the fight CombatSolver's kernel lost did not end the simulated run")
        else:
            hp = max(1, min(int(end["playerMaxHp"]), int(end["playerHp"]) + int(end.get("postCombatRelicHeal") or 0)))
            rm.set_player(hp=hp, max_hp=int(end["playerMaxHp"]))
            rm.debug_win_combat()
            if client.in_combat():
                raise FightError("the fight CombatSolver's kernel won is still open in the simulated run")
            if not rm.is_over():
                rm.set_player(hp=hp, max_hp=int(end["playerMaxHp"]))
                if used:
                    left = [snake(name) for slot, name in enumerate(belt) if name and slot not in {u["slot"] for u in used}]
                    rm.debug_set_potion_state(left, [])
        return {"player": "combatsolver_kernel", "status": "played", "turns": end.get("turn"),
                "actions": len(result.get("actions") or []), "hp_lost_in_fight": end.get("cumulativePlayerHpLost"),
                "potions_used": [use.get("id") for use in result.get("potionUses") or []],
                "confidence": end.get("confidence"), "search_ms": round(result.get("searchElapsedMilliseconds") or 0),
                "nodes": result.get("expandedNodes"), "opening_hand": out.get("openingHand"),
                **({"dealt": deal} if deal > 1 else {}),
                **({"opening_choice": out["openingChoice"]} if out.get("openingChoice") else {}),
                **({"potion_choice": potion_choice} if potion_choice else {})}

    def _with_potions_compared(self, fight: dict, priced: dict):
        """The plan to play of a hallway or elite fight with priced potions on the belt, and what was compared
        (None when nothing was): ``priced`` is the kernel's answer at the fight's own prices, and the fight is
        searched again from the same deal for each other way of using the potions. A search that fails or does
        not reach the fight's end is left out, and so is the whole comparison when ``priced`` is such a search."""
        prices = fight["policy"].get("potionHpThresholdOverrides") or {}
        dummy = "BATTLEWORN_DUMMY" in str(fight.get("encounter") or "").upper()  # its potions are set aside
        ways = combat_solver.potion_variations(fight["potions"], prices) if fight["room"] != "Boss" and not dummy else []
        if not ways or self._ending(priced) is None:
            return priced, None
        answers = {ways[0][0]: priced}
        for name, change in ways[1:]:
            try:
                answer = json.loads(self._run([], json.dumps({**fight, "policy": {**fight["policy"], **change}}),
                                              fight["budgetMs"] / 1000 + 60))
            except (OSError, ValueError, subprocess.SubprocessError):
                continue
            if self._ending(answer) is not None:
                answers[name] = answer
        endings = {name: self._ending(answer) for name, answer in answers.items()}
        chosen = combat_solver.choose_variation(endings, prices)
        return answers[chosen], {"chosen": chosen, "prices": prices, "compared": endings}

    @staticmethod
    def _ending(out: dict) -> dict | None:
        """How a searched fight ends, for comparing ways of using the potions: whether it is won, the HP it ends
        with (a relic's heal after the fight included) and the potions drunk; None for no complete plan."""
        answer = out.get("answer") or {}
        result = answer.get("result") or {}
        end = result.get("terminal") or {}
        if out.get("status") != "solved" or answer.get("outcome") != "Succeeded" or not end:
            return None
        dead = bool(end.get("playerDead"))
        if not dead and end.get("combatEndedTurn") is None and not end.get("allEnemiesDead"):
            return None
        return {"won": not dead,
                "hp": 0 if dead else int(end.get("playerHp") or 0) + int(end.get("postCombatRelicHeal") or 0),
                "potions": [use.get("id") for use in result.get("potionUses") or []]}

    @staticmethod
    def _capability_miss(out: dict) -> bool:
        answer = out.get("answer") or {}
        return out.get("status") == "solved" and answer.get("outcome") != "Succeeded" \
            and "CapabilityMiss" in f"{answer.get('outcome')} {answer.get('failureCode')}"

    def _other(self, client, policy, why: str) -> dict:
        report = self.fallback.play(client, policy)
        notes = [f"not CombatSolver: {why}", report.get("note")]
        return {**report, "note": "; ".join(n for n in notes if n), "kernel_refused": why}

    def _fight(self, client, policy: dict):
        """The open fight as the kernel program reads it, and the potion belt by slot."""
        rm, rs = client.rm, client.rs
        fight = rm.combat_state()
        board = rs.state_to_dict(fight)
        # In the first round the fight can still be rebuilt from its start, whatever a relic has already played
        # of it: the kernel plays that relic itself. The monsters are then taken at full health.
        if int(board.get("round") or 1) > 1:
            raise FightError("the fight is past its first round")
        try:
            marks = list(_value(rm.master_deck_enchantments))
        except Exception:
            marks = []
        deck = []
        for index, (name, upgraded) in enumerate(rm.master_deck_detailed()):
            card = {"id": client.catalog.game_card_id(name), "upgrades": int(bool(upgraded))}
            mark = marks[index] if index < len(marks) else None
            if mark:
                found = (mark.get("id") or mark.get("name"), mark.get("amount")) if isinstance(mark, dict) \
                    else (mark[0], mark[1] if len(mark) > 1 else None) if isinstance(mark, (list, tuple)) else (mark, None)
                card["enchantment"] = snake(str(found[0]).removeprefix("ENCHANTMENT."))
                card["enchantmentAmount"] = int(found[1] or 0)
            deck.append(card)
        belt = [name or None for name in rm.potions()]
        belt += [None] * (int(_value(rm.max_potion_slots)) - len(belt))
        room = str((rm.current_room() or {}).get("room_type") or "").lower()
        coord = _value(rm.map_coord) or (0, 0)
        col, row = (coord.get("col"), coord.get("row")) if isinstance(coord, dict) else (coord[0], coord[1])
        seconds = float(policy.get("maxCombatSolveSeconds") or 30)
        budget = int(max(1.0, min(seconds, self.seconds or seconds)) * 1000)
        dread = str(client.mode).lower() == "dread"
        host = {**KERNEL_POLICY, **{k: policy[k] for k in _AGENT_KEYS if policy.get(k) is not None},
                "potionHpThresholdOverrides": {snake(k): int(v) for k, v
                                               in (policy.get("potionHpThresholdOverrides") or {}).items()},
                "potionDirectives": [{**d, "potionId": snake(str(d.get("potionId") or ""))}
                                     for d in policy.get("potionDirectives") or []],
                "softTimeBudgetMilliseconds": budget}
        return {
            "seed": f"{client.seed}:{client._floor()}", "character": snake(_value(rm.character)),
            "ascension": int(client.ascension), "gameMode": "Dread" if dread else "Standard",
            "dominion": (_value(rm.current_dominion) or None) if dread else None,
            "encounter": str(_value(fight.encounter_id)), "room": room.title() if room in ("elite", "boss") else "Monster",
            "act": client._act_number(), "floor": client._floor(), "mapCol": int(col or 0), "mapRow": int(row or 0),
            "hp": int(_value(rm.current_hp)), "maxHp": int(_value(rm.max_hp)), "gold": int(_value(rm.gold)),
            "deck": deck, "relics": [snake(str(r["id"]).removeprefix("RELIC.")) for r in rm.relic_states()],
            "potions": [snake(name) if name else None for name in belt],
            "potionPool": [game for _, game in rs.list_registry_id_forms("potion")],
            "enemies": [{"id": snake(e["kind"]), "hp": int(e["max_hp"]), "maxHp": int(e["max_hp"])}
                        for e in board["encounter"]],
            "policy": host, "budgetMs": budget, "threads": self.threads,
        }, belt
