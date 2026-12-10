"""Spire Mentor's simulator behind the game client's interface.

``SimGameClient`` has the four methods the agent uses on the mod (``hello``, ``get_state``, ``post_action``,
``get_optional``). Each state of a simulated run is rendered as the JSON the mod reports for that screen, and
each of the mod's actions is mapped to the simulator action it stands for, so the decision engine, the planner
and the evidence run over it unchanged. The Autobattle bridge is answered too (``menu_select`` with the
``agent_autobattle_*`` options): switched on in a fight, the fight is played to its end by this client's fight
player (``sim.fights``) before the answer returns.

Where the simulator and the game differ, the screen says what the simulator has:

* A run starts on Neow's three relics. There is no menu, no dialogue to advance, and no run file afterwards.
* A chosen rest option, a bought removal and a card pick take effect at once: no preview and no Proceed step.
  Picks of several cards are made one at a time, each on the cards still offered.
* The act 2 and 3 Ancients offer their relics on arrival; which Ancient it is, is read from the relics offered.
* After the run's last boss the simulator ends the run where the game shows a screen first. An empty rewards
  screen stands in for it, so the fight is seen won before the run is seen over.
* Potions are not drunk outside fights and a full belt is not swapped (neither is offered to the agent live).
  The one potion used outside a fight is a Foul Potion thrown at a Merchant for gold, where the simulator lists a
  potion action for its slot in the shop.
* What the game shows and the simulator does not model is absent: enemy move history beyond its own log, power
  types (buff or debuff), a relic's rarity, and the text of the act's Dominion in a Dread run.

Everything played here is a simulator result. Nothing here is a live run.
"""
from __future__ import annotations

import base64
import json
import secrets
import time

from ..game import modes
from ..game.autobattle import BRIDGE, CombatSolverAutobattle
from ..game.characters import character_key
from ..game.client import ActionResponse, GameClientError
from . import engine
from .catalog import Catalog, plain, snake

MOD_VERSION = "0.0.0"        # what ``hello`` reports where the mod reports its own version
_NODES = {"ancient": "Ancient", "monster": "Monster", "elite": "Elite", "boss": "Boss", "shop": "Shop",
          "rest_site": "RestSite", "treasure": "Treasure", "unknown": "Unknown", "event": "Unknown"}
_ROOMS = ("monster", "elite", "boss")
# The simulator's names for using a held potion. In a fight it lists ``drink_potion``. Outside one it lists
# ``use_potion_ooc`` with the slot alone: probed 2026-12-10 on the built simulator, in a shop that action for a
# Foul Potion paid 100 gold (168 -> 268), cost no HP, spent the potion and stayed in the shop. The other names
# are accepted in case a build names the throw apart.
_POTION_USES = ("use_potion_ooc", "drink_potion", "use_potion", "throw_potion")
# The deck picks the simulator asks for whatever phase it is in: action -> (screen type, prompt in the game's
# card_selection table, the RunManager getter of the cards offered).
_PICKS = {"remove_deck_card": ("select", "TO_REMOVE", "card_removal_options"),
          "upgrade_deck_card": ("upgrade", "TO_UPGRADE", "upgrade_select_deck_indices"),
          "smith_card": ("upgrade", "TO_UPGRADE", "smith_options"),
          "transform_deck_card": ("transform", "TO_TRANSFORM", "transform_select_deck_indices"),
          "enchant_deck_card": ("select", "TO_ENCHANT", "enchant_select_deck_indices"),
          "grant_deck_card": ("choose", None, "card_grant_options")}
_PENDING = {"remove_deck_card": "pending_deck_removals", "upgrade_deck_card": "pending_deck_upgrades",
            "transform_deck_card": "pending_deck_transforms", "enchant_deck_card": "pending_deck_enchants",
            "grant_deck_card": "pending_card_grants"}


def _value(thing):
    """The simulator exposes some facts as properties and some as methods, by build."""
    return thing() if callable(thing) else thing


class SimGameClient:
    """A simulated run, observed and acted on like the game."""

    backend = "simulator"

    def __init__(self, *, character="Ironclad", ascension: int = 0, seed=None, mode=modes.STANDARD, fights=None,
                 log=None):
        self.rs = engine.load()
        self.version = engine.game_version()
        self.catalog = Catalog(self.rs, engine.source_dir(), self.version)
        key = character_key(character)
        if key is None:
            raise engine.EngineError(f"unknown character {character!r}")
        self.mode = modes.parse(mode)
        self.ascension = modes.DREAD_ASCENSION if self.mode == modes.DREAD else int(ascension)
        self.seed = int(seed) if seed is not None else secrets.randbits(31)
        self.rm = self.rs.RunManager(
            seed=self.seed, character=key.title(), ascension_level=self.ascension, game_version=self.version,
            neow_start=True, reward_screen=True, deck_select_screens=True, interactive_card_removal=True,
            interactive_card_upgrade=True, interactive_card_transform=True, ooc_potion_actions=True,
            **({"game_mode": "dread"} if self.mode == modes.DREAD else {}))
        modes.started(self.mode)
        self.fights = fights
        self.log = log or (lambda line: None)
        self.full_auto = False              # the Autobattle switch
        self.fight_policy: dict = {}        # CombatSolver settings the agent sent, by their own names
        self.last_fight: dict | None = None  # what the fight player reported of the fight it played last
        self.fights_played: list = []
        self._removal_open = False          # the shop's removal was bought and its card is being picked
        self._throw_noted = False           # a held Foul Potion the simulator would not throw was logged
        self._won_shown = False             # the stand-in screen after the run's last boss was left
        self._bind: dict = {}               # (mod action, index...) -> what it does, for the screen now showing
        self._now: list = []                # the simulator's legal actions behind that screen

    # ------------------------------------------------------------------ the interface
    def hello(self) -> dict:
        return {"message": f"Hello from STS2 MCP v{MOD_VERSION}", "status": "ok", "backend": self.backend,
                **engine.fingerprint(self.rs)}

    def get_optional(self, path: str):
        return None     # no compendium: a simulated run has no run file, and its id is the session's

    def describe(self) -> dict:
        """What is being simulated, for a trace's manifest."""
        return {"backend": self.backend, **engine.fingerprint(self.rs), "character": _value(self.rm.character),
                "ascension": self.ascension, "mode": self.mode, "seed": self.seed,
                "fight_player": self.fights.describe() if self.fights else None,
                "card_text": "wording, cost, damage and Block of the simulated build; other numbers from Spire "
                             "Mentor's v0.107.1 extract where the build's template needs them"}

    def autobattle_bridge(self):
        return SimAutobattle(self)

    def get_state(self) -> dict:
        self._bind = {}
        return self._render()

    def post_action(self, payload: dict) -> ActionResponse:
        started = time.monotonic()
        action = str((payload or {}).get("action") or "")
        try:
            if action == "menu_select":
                body = self._autobattle(str(payload.get("option") or ""))
            else:
                self.get_state()        # bindings of the screen as it is now
                body = self._act(action, payload)
        except engine.EngineError as exc:
            body = {"status": "error", "error": str(exc)}
        return ActionResponse(body.get("status") == "ok", 200 if body.get("status") == "ok" else 400, body,
                              time.monotonic() - started)

    # ------------------------------------------------------------------ actions
    def _act(self, action: str, payload: dict) -> dict:
        index = payload.get("card_index" if action in ("play_card", "select_card_reward", "combat_select_card")
                            else "slot" if action in ("use_potion", "discard_potion") else "index")
        target = payload.get("target")
        key = (action, index, int(target)) if action in ("play_card", "use_potion") and target is not None \
            else (action, index, None) if action in ("play_card", "use_potion") else (action, index)
        step = self._bind.get(key)
        if step is None:
            return {"status": "error", "error": f"{action} {index if index is not None else ''} is not available on "
                                                f"this screen (simulator phase {self.rm.phase()})".replace("  ", " ")}
        if callable(step):
            step()
        else:
            self._take(step)
        return {"status": "ok", "message": f"{action} done"}

    def _take(self, step: dict):
        try:
            result = self.rm.take_action(step)
        except Exception as exc:        # the simulator refused it: nothing was changed
            raise engine.EngineError(f"the simulator refused {step}: {exc}") from exc
        if isinstance(result, str) and result.startswith("invalid"):
            raise engine.EngineError(f"the simulator refused {step}: {result}")

    def _actions(self) -> list:
        return list(self.rm.available_actions())

    # ------------------------------------------------------------------ autobattle bridge
    def in_combat(self) -> bool:
        return self.rm.phase() == "combat" and not self.rm.is_over()

    def _autobattle(self, option: str) -> dict:
        if option.startswith("agent_autobattle_policy:"):
            packed = option.split(":", 1)[1]
            try:
                self.fight_policy.update(json.loads(base64.urlsafe_b64decode(packed + "=" * (-len(packed) % 4))))
            except ValueError as exc:
                return {"status": "error", "error": f"unreadable fight policy: {exc}"}
        elif option == "agent_autobattle_on":
            if self.fights is None:
                return {"status": "error", "error": "this simulated run has no fight player"}
            self.full_auto = True
            if self.in_combat():
                self._play_fight()
        elif option == "agent_autobattle_off":
            self.full_auto = False
        elif option != "agent_autobattle_status":
            return {"status": "error", "error": f"unknown menu option {option!r}"}
        fighting = self.in_combat()
        player = self.fights.describe() if self.fights else {}
        last = self.last_fight or {}
        return {"status": "ok", "autobattle_version": BRIDGE, "engine": player.get("engine"),
                "solver_version": player.get("version"), "combat_in_progress": fighting,
                "full_auto": self.full_auto and fighting, "searching": False, "can_play": fighting,
                "refused": None, "live_mode": True, "solver_status": last.get("status"),
                "solver_stop_reason": last.get("stop_reason"),
                "solver_settings": {
                    "max_combat_solve_seconds": self.fight_policy.get("maxCombatSolveSeconds"),
                    "potion_hp_threshold_overrides": self.fight_policy.get("potionHpThresholdOverrides"),
                    "predict_potion_reward": self.fight_policy.get("predictPotionReward"),
                    "act_transition_boss_hp_strategy": self.fight_policy.get("actTransitionBossHpStrategy"),
                    "final_boss_hp_strategy": self.fight_policy.get("finalBossHpStrategy")},
                "fight_player": player}

    def _play_fight(self):
        room = (self.rm.current_room() or {}).get("room_type")
        before = {"act": self._act_number(), "floor": self._floor(), "room": room,
                  "encounter": _value(self.rm.combat_state().encounter_id), "hp": _value(self.rm.current_hp),
                  "potions": list(self.rm.potions())}
        started = time.monotonic()
        report = self.fights.play(self, dict(self.fight_policy)) or {}
        over = self.rm.is_over()
        self.last_fight = {**before, **report, "hp_after": _value(self.rm.current_hp),
                           "potions_after": list(self.rm.potions()),
                           "won": not self.in_combat() and not (over and not _value(self.rm.player_won)),
                           "seconds": round(time.monotonic() - started, 2)}
        self.fights_played.append(self.last_fight)
        self.log(f"sim: {before['encounter']} ({room}) played by {report.get('player') or 'the fight player'}: "
                 f"HP {before['hp']} -> {self.last_fight['hp_after']}, {self.last_fight['seconds']}s"
                 + (f" [{report['note']}]" if report.get("note") else ""))

    # ------------------------------------------------------------------ what every screen carries
    def _act_number(self) -> int:
        # the Ancient of acts 2 and 3 is met in the act it opens; the simulator advances the act on its pick
        return int(_value(self.rm.act_index)) + (1 if self.rm.phase() == "boss_relic" else 0)

    def _floor(self) -> int:
        # the simulator's count leaves out each act's Ancient room, the game's does not
        return int(self.rm.total_floor()) + self._act_number()

    def _run(self) -> dict:
        return {"act": self._act_number(), "floor": self._floor(), "ascension": self.ascension,
                "game_mode": "Dread" if self.mode == modes.DREAD else "Standard"}

    def _deck(self) -> list:
        cards = [self.catalog.card(name, upgraded) for name, upgraded in self.rm.master_deck_detailed()]
        try:
            marks = list(_value(self.rm.master_deck_enchantments))
        except Exception:
            marks = []
        for card, mark in zip(cards, marks):
            note = self._enchantment(mark)
            if note:
                card["description"] = (card["description"] + "\n" + note).strip()
        return cards

    def _enchantment(self, mark) -> str | None:
        if not mark:
            return None
        name, amount = (mark.get("id") or mark.get("name"), mark.get("amount")) if isinstance(mark, dict) \
            else (mark[0], mark[1] if len(mark) > 1 else None) if isinstance(mark, (list, tuple)) else (mark, None)
        if not name:
            return None
        found = self.catalog.enchantment(str(name).removeprefix("ENCHANTMENT."), amount)
        return f"Enchanted: {found['name']}" + (f" ({found['description']})" if found["description"] else "")

    def _relics(self) -> list:
        return [{**self.catalog.relic(row["id"]), "counter": row.get("counter")} for row in self.rm.relic_states()]

    def _potions(self, drinks=None) -> list:
        """The belt; ``drinks`` are a fight's drink actions, which say what can be drunk now and at whom."""
        out = []
        for slot, name in enumerate(self.rm.potions()):
            mine = [a for a in drinks or [] if a.get("potion_slot") == slot]
            out.append({"slot": slot, **self.catalog.potion(name),
                        "can_use_in_combat": bool(mine) if drinks is not None else None,
                        "target_type": (("AnyEnemy" if any(a.get("target_index") is not None for a in mine) else "Self")
                                        if mine else None)})
        return out

    def _player(self, **more) -> dict:
        rm = self.rm
        return {"character": _value(rm.character), "hp": _value(rm.current_hp), "max_hp": _value(rm.max_hp),
                "gold": _value(rm.gold), "relics": self._relics(), "potions": self._potions(more.pop("drinks", None)),
                "max_potion_slots": _value(rm.max_potion_slots), "deck": self._deck(), **more}

    def _screen(self, state_type: str, player=None, **blocks) -> dict:
        state = {"state_type": state_type, "run": self._run(), "player": player or self._player(), **blocks}
        if self.mode == modes.DREAD:
            state["dread"] = self._dread()
        for slot, _ in enumerate(self.rm.potions()):
            step = next((a for a in self._now if a["action"] == "discard_potion" and a.get("potion_slot") == slot), None)
            if step:
                self._bind[("discard_potion", slot)] = step
        return state

    def _dread(self) -> dict:
        boss = (self.rm.full_map() or {}).get("boss") or {}
        second = (self.rm.full_map() or {}).get("second_boss") or {}
        return {"dominion_id": _value(self.rm.act_dominion), "dominion_boss_id": boss.get("id"),
                "dominion_boss": self.catalog.encounter(boss.get("id")) if boss.get("id") else None,
                "dominion_active": _value(self.rm.current_dominion) is not None,
                "act_bosses": [b["id"] for b in (boss, second) if b.get("id")]}

    # ------------------------------------------------------------------ rendering
    def _render(self) -> dict:
        rm = self.rm
        self._now = [] if rm.is_over() else self._actions()
        if rm.is_over():
            if _value(rm.player_won) and not self._won_shown:
                # the run's last boss is beaten: the screen that shows the fight won before the run is over
                self._bind[("proceed", None)] = lambda: setattr(self, "_won_shown", True)
                return self._screen("rewards", rewards={"items": [], "can_proceed": True})
            return self._screen("game_over", message="Run ended.")
        phase, kinds = rm.phase(), {a["action"] for a in self._now}
        if self._removal_open and "shop_remove_card" not in kinds:
            self._removal_open = False
        if self._removal_open:
            return self._shop_removal()
        pick = next((k for k in _PICKS if k in kinds), None)
        if pick is None and "confirm_deck_selection" in kinds:
            pick = "transform_deck_card"    # a pick that has taken all it may: only its confirm is left
        if pick:
            return self._deck_pick(pick)
        if phase == "combat":
            return self._combat()
        builder = {"map_choice": self._map, "event": self._event, "rewards": self._rewards,
                   "card_reward": self._card_reward, "boss_relic": self._ancient, "shop": self._shop,
                   "rest_site": self._rest}.get(phase)
        if builder is None:
            return self._screen("unknown", message=f"the simulator's phase {phase!r} has no screen here "
                                                   f"(actions: {sorted(kinds)})")
        return builder()

    # -- map ---------------------------------------------------------------------
    def _map_block(self, ahead: bool = False) -> dict:
        """The act's map as the mod reports it; ``ahead`` is the next act's, seen from its Ancient."""
        rm = self.rm
        if ahead:
            act = self._act_number()
            nodes = [{"col": n["col"], "row": n["row"], "type": _NODES.get(n["point_type"], n["point_type"]),
                      "children": [list(c) for c in n.get("children") or []]} for n in rm.act_map_for(act)]
            rooms = (rm.generated_rooms() or [{}] * act)[act - 1]
            last = max((n["row"] for n in nodes), default=0)
            bosses = [{"id": b, "name": self.catalog.encounter(b), "col": 3, "row": last + 1 + k}
                      for k, b in enumerate(x for x in (rooms.get("boss"), rooms.get("second_boss")) if x)]
            return {"current_position": None, "visited": [], "next_options": [], "nodes": nodes, "bosses": bosses}
        full = rm.full_map() or {}
        nodes, visited, here = [], [], None
        for row in full.get("rows") or []:
            for n in row:
                node = {"col": n["col"], "row": n["row"], "type": n["type"],
                        "children": [[c["col"], c["row"]] for c in n.get("children") or []]}
                nodes.append(node)
                if n.get("visited"):
                    visited.append({"col": n["col"], "row": n["row"], "type": n["type"]})
                if n.get("current"):
                    here = {"col": n["col"], "row": n["row"], "type": n["type"]}
        bosses = []
        for boss in (full.get("boss"), full.get("second_boss")):
            if boss:
                if not any((n["col"], n["row"]) == (boss["col"], boss["row"]) for n in nodes):
                    nodes.append({"col": boss["col"], "row": boss["row"], "type": "Boss", "children": []})
                if boss.get("id"):
                    bosses.append({"id": boss["id"], "name": self.catalog.encounter(boss["id"]),
                                   "col": boss["col"], "row": boss["row"]})
        if here is None and full.get("current_coord"):
            coord = full["current_coord"]
            here = next(({"col": n["col"], "row": n["row"], "type": n["type"]} for n in nodes
                         if (n["col"], n["row"]) == (coord["col"], coord["row"])), None)
        if here is None:        # standing on the Ancient: the map's own start
            here = next(({"col": n["col"], "row": n["row"], "type": n["type"]} for n in nodes if n["row"] == 0), None)
        return {"current_position": here, "visited": visited, "next_options": [], "nodes": nodes, "bosses": bosses}

    def _map(self) -> dict:
        block = self._map_block()
        by_place = {(n["col"], n["row"]): n for n in block["nodes"]}
        here = block["current_position"]
        row = (here["row"] if here else 0) + 1
        moves = sorted((a for a in self._now if a["action"] == "move"), key=lambda a: a["col"])
        for index, move in enumerate(moves):
            node = by_place.get((move["col"], row))
            if node is None:        # the boss row, which the rows above point at by column alone
                node = next((n for n in block["nodes"] if n["type"] == "Boss" and n["row"] >= row),
                            {"col": move["col"], "row": row, "type": "Unknown", "children": []})
            block["next_options"].append({
                "index": index, "col": node["col"], "row": node["row"], "type": node["type"],
                "leads_to": [{"col": c[0], "row": c[1], "type": (by_place.get((c[0], c[1])) or {}).get("type")}
                             for c in node["children"]]})
            self._bind[("choose_map_node", index)] = move
        return self._screen("map", map=block)

    # -- fights ------------------------------------------------------------------
    def _combat(self) -> dict:
        rm, rs = self.rm, self.rs
        fight = rm.combat_state()
        board = rs.state_to_dict(fight)
        choice = fight.pending_choice()
        try:
            shown = (fight.get_state() or {}).get("hand") or []
        except Exception:
            shown = []
        try:
            damage, block = list(fight.card_damage_live()), list(fight.card_block_live())
        except Exception:
            damage, block = [], []
        enemies, telegraph = [], fight.telegraph()
        for index, enemy in enumerate(board["encounter"]):
            if enemy.get("is_dead") or enemy.get("is_escaped"):
                continue
            log = list((enemy.get("ai") or {}).get("log") or [])
            if log and log[-1] == enemy.get("move_state"):
                log = log[:-1]      # its last entry is the move it is about to make
            enemies.append({
                "combat_id": index, "entity_id": f"{snake(enemy['kind'])}_{index}",
                "name": self.catalog.monster(enemy["kind"])["name"], "hp": enemy["hp"], "max_hp": enemy["max_hp"],
                "block": enemy["block"], "status": self._powers(enemy.get("powers")),
                "monster_id": snake(enemy["kind"]), "next_move_id": enemy.get("move_state"), "move_history": log,
                "intents": [self.catalog.intent(i["kind"], i.get("effective_amount", i.get("amount")), i.get("times"))
                            for i in (telegraph[index] if index < len(telegraph) else enemy.get("intents") or [])]})
        plays = [a for a in self._now if a["action"] == "play_card"]
        drinks = [a for a in self._now if a["action"] == "drink_potion"]
        hand = []
        for index, row in enumerate(board["deck"]["hand"]):
            card = self.catalog.card(row["id"], row.get("upgraded"), facts=row, in_combat=True)
            mine = [a for a in plays if a["hand_idx"] == index]
            previews = []
            hits = damage[index] if index < len(damage) and isinstance(damage[index], dict) else {}
            gain = block[index] if index < len(block) else None
            for target in [*sorted(hits), None]:
                variables = ([{"name": "Damage", "base_value": row.get("base_damage"), "preview_value": hits[target][0]}]
                             if target is not None else [])
                if gain is not None:
                    variables.append({"name": "Block", "base_value": row.get("base_block"), "preview_value": gain})
                if variables:
                    previews.append({"target_combat_id": target, "source": "game_native_preview_v1",
                                     "variables": variables})
            aim = shown[index].get("target") if index < len(shown) else None
            if mine and aim == "AnyEnemy" and all(a.get("target_index") is None for a in mine):
                aim = "None"        # the simulator takes no target for it as the fight stands
            hand.append({"index": index, **card, "target_type": aim,
                         "can_play": bool(mine), "unplayable_reason": None if mine else "Cannot be played now",
                         "combat_previews": previews})
            for step in mine:
                self._bind[("play_card", index, step.get("target_index"))] = step
        for step in drinks:
            self._bind[("use_potion", step["potion_slot"], step.get("target_index"))] = step
        end = next((a for a in self._now if a["action"] == "end_turn"), None)
        if end:
            self._bind[("end_turn", None)] = end
        me = board["player"]
        piles = {name: [self._pile_card(c) for c in board["deck"].get(name) or []]
                 for name in ("draw_pile", "discard_pile", "exhaust_pile")}
        player = self._player(
            drinks=drinks, block=me.get("block"), energy=me.get("energy"), max_energy=me.get("max_energy"),
            status=self._powers(me.get("powers")), hand=hand,
            draw_pile_count=len(piles["draw_pile"]), discard_pile_count=len(piles["discard_pile"]),
            exhaust_pile_count=len(piles["exhaust_pile"]),
            draw_pile=sorted(piles["draw_pile"], key=lambda c: (c["name"], str(c["cost"]))),
            discard_pile=piles["discard_pile"], exhaust_pile=piles["exhaust_pile"])
        player["hp"], player["max_hp"] = me.get("hp", player["hp"]), me.get("max_hp", player["max_hp"])
        battle = {"round": board.get("round"), "turn": "player", "is_play_phase": choice is None, "enemies": enemies}
        room = (rm.current_room() or {}).get("room_type")
        state_type = room if room in _ROOMS else "elite" if board.get("is_elite") else "monster"
        if choice is None:
            return self._screen(state_type, player, battle=battle)
        return self._choice(choice, player, battle)

    def _pile_card(self, row: dict) -> dict:
        card = self.catalog.card(row["id"], row.get("upgraded"), facts=row, in_combat=True)
        return {key: card[key] for key in ("name", "cost", "star_cost", "description") if key in card}

    def _powers(self, powers) -> list:
        return [{**self.catalog.power(p["name"], p.get("display_amount", p.get("amount"))),
                 "amount": p.get("display_amount", p.get("amount")), "type": None} for p in powers or []]

    def _choice(self, choice: dict, player: dict, battle: dict) -> dict:
        """A card a fight asks for: one pick at a time, as the simulator takes them."""
        picks = [a for a in self._now if a["action"] == "combat_resolve_choice"]
        done = next((a for a in picks if a.get("option") is None), None)
        low, high = choice.get("min_select"), choice.get("max_select")
        prompt = ("Choose " + ("a card" if high in (None, 1) else f"up to {high} cards, one at a time")
                  + " to: " + str(choice.get("kind") or "resolve this effect").replace("_", " ") + "."
                  + (" You may choose none." if low == 0 else ""))
        cards = []
        for index, row in enumerate(choice.get("cards") or []):
            step = next((a for a in picks if a.get("option") == index), None)
            if step is None:
                continue
            card = self.catalog.card(row["id"], row.get("upgraded"), in_combat=True)
            cards.append({"index": index, **card, "pile": row.get("pile")})
        in_hand = all(row.get("pile") == "hand" for row in choice.get("cards") or [])
        for card in cards:
            step = next(a for a in picks if a.get("option") == card["index"])
            self._bind[("combat_select_card" if in_hand else "select_card", card["index"])] = step
        if in_hand:
            if done:
                self._bind[("combat_confirm_selection", None)] = done
            return self._screen("hand_select", player, battle=battle,
                                hand_select={"mode": choice.get("kind"), "prompt": prompt, "cards": cards,
                                             "selected_cards": [], "can_confirm": done is not None})
        if done:
            self._bind[("cancel_selection", None)] = done
        return self._screen("card_select", player, battle=battle,
                            card_select={"screen_type": "choose", "prompt": prompt, "cards": cards,
                                         "preview_showing": False, "preview_cards": [], "can_confirm": False,
                                         "can_cancel": done is not None, "can_skip": done is not None})

    # -- card picks outside fights ---------------------------------------------------
    def _deck_pick(self, kind: str) -> dict:
        rm = self.rm
        screen_type, prompt_key, getter = _PICKS[kind]
        offered = list(_value(getattr(rm, getter)))
        deck = list(rm.master_deck_detailed())
        marks = self._deck()
        cards = []
        for position, entry in enumerate(offered):
            if isinstance(entry, int):                  # a position in the permanent deck
                card = dict(marks[entry]) if entry < len(marks) else self.catalog.card(*deck[entry])
            elif isinstance(entry, (list, tuple)):      # (card, upgraded)
                card = self.catalog.card(entry[0], entry[1])
            else:
                card = self.catalog.card(entry, False)
            cards.append((position, card))
        picked = set(_value(rm.deck_select_picked) or []) if kind in _PENDING and kind != "grant_deck_card" else set()
        steps = sorted((a for a in self._now if a["action"] == kind), key=lambda a: a["idx"])
        left = [entry for entry in cards if entry[0] not in picked]
        shown = []
        for step, (_, card) in zip(steps, left):
            shown.append({"index": step["idx"], **card})
            self._bind[("select_card", step["idx"])] = step
        pending = _value(getattr(rm, _PENDING[kind])) if kind in _PENDING else 1
        pending = len(pending) if isinstance(pending, (list, tuple)) else int(pending or 1)
        amount = max(1, pending - len(picked))
        if prompt_key:
            prompt = self.catalog.text("card_selection", prompt_key, {"Amount": amount}) or "Choose a card."
        else:
            least = int(_value(rm.pending_card_grant_min) or 0)
            prompt = (f"Choose {'a card' if amount == 1 else f'{amount} cards'} to add to your deck"
                      + (", one at a time." if amount > 1 else ".")
                      + (" You may stop choosing." if least < amount else ""))
        if kind == "enchant_deck_card":
            mark = self._enchantment(_value(rm.pending_enchantment))
            prompt += f" {mark}." if mark else ""
        if amount > 1 and prompt_key:
            prompt += " Cards are picked one at a time; each pick leaves the cards still offered."
        stop = next((a for a in self._now if a["action"] == "confirm_deck_selection"), None)
        confirms = stop is not None and (bool(picked) or bool(_value(rm.pending_claws_select)))
        if stop is not None:
            self._bind[("confirm_selection" if confirms else "cancel_selection", None)] = stop
        return self._screen("card_select", card_select={
            "screen_type": screen_type, "prompt": prompt, "cards": shown, "preview_showing": False,
            "preview_cards": [], "can_confirm": confirms, "can_cancel": stop is not None and not confirms,
            "can_skip": stop is not None and not confirms})

    def _shop_removal(self) -> dict:
        deck = self._deck()
        cards = []
        for index, step in enumerate(a for a in self._now if a["action"] == "shop_remove_card"):
            cards.append({"index": index, **deck[step["deck_idx"]]})
            self._bind[("select_card", index)] = step
        self._bind[("cancel_selection", None)] = lambda: setattr(self, "_removal_open", False)
        return self._screen("card_select", card_select={
            "screen_type": "select", "prompt": self.catalog.text("card_selection", "TO_REMOVE", {"Amount": 1}),
            "cards": cards, "preview_showing": False, "preview_cards": [], "can_confirm": False,
            "can_cancel": True, "can_skip": False})

    # -- rewards, chests, card rewards ---------------------------------------------------
    def _rewards(self) -> dict:
        entries = list(self.rm.reward_screen_entries() or [])
        leave = next((a for a in self._now if a["action"] == "proceed_rewards"), None)
        takes = {a["idx"]: a for a in self._now if a["action"] == "take_reward"}
        if leave:
            self._bind[("proceed", None)] = leave
        if any(e["type"] == "chest_relic" for e in entries) or (leave or {}).get("chest"):
            relics = []
            for index, entry in enumerate(e for e in entries if e["index"] in takes):
                relics.append({"index": index, **self.catalog.relic(entry["id"]), "rarity": None})
                self._bind[("claim_treasure_relic", index)] = takes[entry["index"]]
            return self._screen("treasure", treasure={"relics": relics, "can_proceed": leave is not None})
        items = []
        for index, entry in enumerate(e for e in entries if e["index"] in takes):
            kind = entry["type"]
            item = {"index": index, "type": kind, "description": None, "gold_amount": None, "potion_name": None,
                    "potion_description": None}
            if kind == "gold":
                item.update(description=f"{entry['amount']} Gold", gold_amount=entry["amount"])
            elif kind == "potion":
                potion = self.catalog.potion(entry["id"])
                item.update(description=potion["name"], potion_name=potion["name"],
                            potion_description=potion["description"])
            elif kind == "relic":
                relic = self.catalog.relic(entry["id"])
                item["description"] = f"{relic['name']}: {relic['description']}"
            elif kind == "special_card":
                item["description"] = f"Add {self.catalog.card(entry['id'], entry.get('upgraded'))['name']} to your deck."
            elif kind == "card":
                item["description"] = "Add a card to your deck."
            elif kind == "card_removal":
                item["description"] = self.catalog.text("gameplay_ui", "COMBAT_REWARD_CARD_REMOVAL") or \
                    "Remove a card from your deck."
            items.append(item)
            self._bind[("claim_reward", index)] = takes[entry["index"]]
        return self._screen("rewards", rewards={"items": items, "can_proceed": leave is not None})

    def _card_reward(self) -> dict:
        rm = self.rm
        picks = {a.get("idx"): a for a in self._now if a["action"] == "pick_card_reward"}
        skip = picks.get(None)
        bundles = rm.card_reward_bundles()
        if bundles:
            packs = []
            for index, pack in enumerate(bundles):
                if index in picks:
                    packs.append({"index": index, "cards": [{"index": n, **self.catalog.card(card)}
                                                           for n, card in enumerate(pack)]})
                    self._bind[("select_bundle", index)] = picks[index]
            return self._screen("bundle_select", bundle_select={
                "prompt": self.catalog.text("gameplay_ui", "CHOOSE_A_PACK") or "Choose a Pack", "bundles": packs,
                "preview_showing": False, "can_confirm": False, "can_cancel": False})
        upgraded = list(_value(rm.card_reward_option_upgraded) or [])
        try:
            marks = list(_value(rm.card_reward_option_enchantments) or [])
        except Exception:
            marks = []
        cards = []
        for index, name in enumerate(rm.card_reward_option_ids() or []):
            if index not in picks:
                continue
            card = self.catalog.card(name, upgraded[index] if index < len(upgraded) else False)
            note = self._enchantment(marks[index]) if index < len(marks) else None
            if note:
                card["description"] = (card["description"] + "\n" + note).strip()
            cards.append({"index": index, **card})
        if _value(rm.card_offer_choose_screen):
            for card in cards:
                self._bind[("select_card", card["index"])] = picks[card["index"]]
            if skip:
                self._bind[("cancel_selection", None)] = skip
            return self._screen("card_select", card_select={
                "screen_type": "choose", "prompt": self.catalog.text("gameplay_ui", "CHOOSE_CARD_HEADER") or "Choose a Card",
                "cards": cards, "preview_showing": False, "preview_cards": [], "can_confirm": False,
                "can_cancel": skip is not None, "can_skip": skip is not None})
        for card in cards:
            self._bind[("select_card_reward", card["index"])] = picks[card["index"]]
        if skip:
            self._bind[("skip_card_reward", None)] = skip
        return self._screen("card_reward", card_reward={"cards": cards, "can_skip": skip is not None})

    # -- events and ancients ----------------------------------------------------------
    def _event(self) -> dict:
        rm = self.rm
        name = rm.current_event_name()
        if name is None:
            name = rm.materialize_event()       # the game shows an event on arrival; the simulator rolls it late
            self._now = self._actions()
        infos = list(rm.event_option_infos() or [])
        choices = {a["idx"]: a for a in self._now if a["action"] == "event_choice"}
        event_id = snake(name or "EVENT")
        ancient = event_id == "NEOW"
        if any(a["action"].startswith("shop_") or a["action"] == "leave_shop" for a in self._now):
            shop = self._shop_block(removal=False)      # The Merchant???: an event played as a shop
            return self._screen("fake_merchant", fake_merchant={
                "event_id": event_id, "event_name": self.catalog.event_text(f"{event_id}.title") or name,
                "started_fight": False, "shop": shop})
        options, page = [], None
        for index, info in enumerate(infos):
            title, description = self.catalog.event_option(info)
            option = {"index": index, "title": title, "description": description,
                      "is_locked": index not in choices, "is_proceed": False, "was_chosen": False,
                      "option_id": info.get("option_id")}
            if ancient or (not info.get("loc_key") and info.get("relics_gained") and f"{info.get('label')}.title" in
                           self.catalog.loc("relics")):
                relic = self.catalog.relic(info.get("label"))
                option.update(title=relic["name"], description=relic["description"] or description,
                              relic_name=relic["name"], relic_description=relic["description"])
            parts = str(info.get("loc_key") or "").split(".pages.")
            if page is None and len(parts) == 2:
                page = parts[1].split(".")[0]
            options.append(option)
            if index in choices:
                self._bind[("choose_event_option", index)] = choices[index]
        if not infos:       # an event the simulator resolves in one step
            for index, step in sorted(choices.items()):
                options.append({"index": index, "title": "Proceed", "description": "", "is_locked": False,
                                "is_proceed": True, "was_chosen": False})
                self._bind[("choose_event_option", index)] = step
        body = (self.catalog.event_text(f"{event_id}.pages.{page}.description") if page else None) \
            or self.catalog.event_text(f"{event_id}.pages.INITIAL.description")
        event = {"event_id": event_id, "event_name": self.catalog.event_text(f"{event_id}.title") or name,
                 "is_ancient": ancient, "in_dialogue": False, "body": body, "options": options}
        if ancient:
            event["agent_map"] = self._map_block()
        return self._screen("event", event=event)

    def _ancient(self) -> dict:
        """The Ancient that opens act 2 or 3: the simulator's relic choice after an act's boss."""
        rm = self.rm
        picks = {a["idx"]: a for a in self._now if a["action"] == "pick_boss_relic"}
        offered = list(rm.boss_relic_options() or [])
        event_id = self.catalog.ancient(offered) or "ANCIENT"
        options = []
        for index, name in enumerate(offered):
            if index not in picks:
                continue
            relic = self.catalog.relic(name)
            options.append({"index": index, "title": relic["name"], "description": relic["description"],
                            "is_locked": False, "is_proceed": False, "was_chosen": False, "option_id": relic["id"],
                            "relic_name": relic["name"], "relic_description": relic["description"]})
            self._bind[("choose_event_option", index)] = picks[index]
        return self._screen("event", event={
            "event_id": event_id, "event_name": self.catalog.event_text(f"{event_id}.title") or "Ancient",
            "is_ancient": True, "in_dialogue": False, "body": None, "options": options,
            "agent_map": self._map_block(ahead=True)})

    # -- shop and rest site ---------------------------------------------------------------
    def _shop_block(self, removal: bool = True) -> dict:
        rm = self.rm
        stock, gold = rm.shop_inventory() or {}, int(_value(rm.gold) or 0)
        steps = {(a["action"], a.get("idx")): a for a in self._now}
        items = []
        belt_full = len(rm.potions()) >= int(_value(rm.max_potion_slots) or 0)

        def add(category, row, action, **fields):
            index = len(items)
            step = steps.get((action, row.get("idx")))
            # what the simulator will not sell although the gold is there (a relic that forbids potions) is
            # shown as out of reach; a full belt is left to the agent, which knows that rule
            reach = step is not None or (category == "potion" and belt_full)
            items.append({"index": index, "category": category, "price": row.get("price"),
                          "is_stocked": bool(row.get("available")),
                          "can_afford": gold >= (row.get("price") or 0) and (reach or not row.get("available")),
                          "on_sale": bool(row.get("on_sale")), **fields})
            if step is not None:
                self._bind[("shop_purchase", index)] = step

        for row in stock.get("cards") or []:
            card = self.catalog.card(row["id"])
            add("card", row, "shop_buy_card", card_id=card["id"], card_name=card["name"], card_type=card["type"],
                card_cost=card["cost"], card_rarity=card["rarity"], card_description=card["description"])
        for row in stock.get("relics") or []:
            relic = self.catalog.relic(row["id"])
            add("relic", row, "shop_buy_relic", relic_id=relic["id"], relic_name=relic["name"],
                relic_description=relic["description"])
        for row in stock.get("potions") or []:
            potion = self.catalog.potion(row["id"])
            add("potion", row, "shop_buy_potion", potion_id=potion["id"], potion_name=potion["name"],
                potion_description=potion["description"])
        if removal and stock.get("removal_cost") is not None and "removal_used" in stock:
            open_now = any(a["action"] == "shop_remove_card" for a in self._now)
            index = len(items)
            items.append({"index": index, "category": "card_removal", "price": stock["removal_cost"],
                          "is_stocked": not stock.get("removal_used"), "can_afford": gold >= stock["removal_cost"],
                          "on_sale": False})
            if open_now:
                self._bind[("shop_purchase", index)] = lambda: setattr(self, "_removal_open", True)
        leave = next((a for a in self._now if a["action"] == "leave_shop"), None)
        if leave:
            self._bind[("proceed", None)] = leave
        block = {"items": items, "can_proceed": leave is not None}
        if removal:     # a Merchant's shop, not the event played as one
            block["throwable_potion_slots"] = self._merchant_throws(gold)
        return block

    def _merchant_throws(self, gold: int) -> list:
        """The belt slots whose Foul Potion can be thrown at the Merchant now, each bound to the mod's
        ``use_potion``. The game pays gold for it (the potion's text); the simulator is asked for that through the
        potion action it lists for the slot outside a fight (``ooc_potion_actions``). A slot it lists none for is
        left out, so the agent is not offered a throw the simulator cannot make, and that is logged once a run
        with the simulator's actions at the shop."""
        slots = []
        for slot, name in enumerate(self.rm.potions()):
            if self.catalog.potion_id(name) != "FOUL_POTION":
                continue
            step = next((a for a in self._now if a["action"] in _POTION_USES and a.get("potion_slot") == slot
                         and a.get("target_index") is None), None)
            if step is None:
                if not self._throw_noted:
                    self._throw_noted = True
                    self.log("sim: a Foul Potion is held at a Merchant and the simulator lists no potion action for "
                             f"it there, so the throw is not offered (its actions here: "
                             f"{sorted({a['action'] for a in self._now})})")
                continue

            def throw(step=step, before=gold):
                self._take(step)
                after = int(_value(self.rm.gold) or 0)
                self.log(f"sim: Foul Potion thrown at the Merchant, gold {before} -> {after}"
                         + ("" if after > before else " (NO GOLD CAME OF IT: the simulator used the potion "
                                                      "otherwise)"))
            self._bind[("use_potion", slot, None)] = throw
            slots.append(slot)
        return slots

    def _shop(self) -> dict:
        return self._screen("shop", shop=self._shop_block())

    def _rest(self) -> dict:
        rm = self.rm
        steps = {a["idx"]: a for a in self._now if a["action"] == "rest_option"}
        heal = int(int(_value(rm.max_hp) or 0) * 0.3)
        options = []
        for index, (option_id, enabled) in enumerate(rm.rest_site_options() or []):
            values = {"Heal": heal, "ExtraText": "", "HasTarget": False}
            line = (self.catalog.text("rest_site_ui", f"OPTION_{option_id}.description", values)
                    or plain(self.catalog.loc("rest_site_ui").get(f"OPTION_{option_id}.description")))
            options.append({"index": index, "id": option_id,
                            "name": self.catalog.text("rest_site_ui", f"OPTION_{option_id}.name") or option_id.title(),
                            "description": line, "is_enabled": bool(enabled) and index in steps})
            if index in steps:
                self._bind[("choose_rest_option", index)] = steps[index]
        return self._screen("rest_site", rest_site={"options": options, "can_proceed": False})


class SimAutobattle(CombatSolverAutobattle):
    """The Autobattle bridge of a simulated run: the same commands, answered by the simulator client's fight
    player in place of CombatSolver inside the game."""

    source = "simulator_fight_player"
    rearms = 0

    def __init__(self, client: SimGameClient):
        super().__init__(client)
        player = client.fights.describe() if client.fights else {}
        self.engine = player.get("engine") or "simulator"
        self.label = player.get("label") or "the simulator's fight player"

    def _send(self, option: str) -> dict:
        response = self.client.post_action({"action": "menu_select", "option": option})
        body = response.body
        if not response.accepted or not isinstance(body, dict) or body.get("autobattle_version") != BRIDGE:
            raise GameClientError(f"the simulated run's fight player is unavailable: {response.error or body}")
        body["engine"] = self.engine
        body["playing"] = body["armed"] = bool(body.get("full_auto"))
        return body
