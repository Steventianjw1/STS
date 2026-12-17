"""Run coordinator: LLM choices, with optional native Autobattle ownership of whole fights.

Loop per decision:

    observe -> wait until a supported screen is ready AND stable
            -> track encounter memory / combat outcomes
            -> execute forced progress clicks without calling a model, otherwise
            -> refresh the strategic assessment if strategic facts changed
            -> build DecisionFrame -> LLM picks one action id (<= 1 corrective retry)
            -> record decision (before execution)
            -> re-observe; send only if the screen is unchanged and the binding still exists
            -> send ONCE -> wait for screen-specific resolution -> record outcome

No heuristic fallback for actual choices: optional reward batches and shop plans must be
explicitly selected by the model. Ambiguous deliveries are inspected and never resent.
Single-caller, synchronous.
"""
from __future__ import annotations

import json
import os
import re
import time
from itertools import combinations
from collections import deque
from dataclasses import dataclass, field, replace
from typing import Callable

from ..evidence import dread as dread_rules
from ..evidence import (boss_demands, budget, card_strength, conversions, deck_balance, engine_access,
                        enemy_patterns, expert_grades)
from ..evidence.potion_odds import drop_state
from ..game import builds, combat_solver, modes, run_record
from ..game.client import AmbiguousActionError, GameClientError, GameUnavailable, HttpError
from ..config import Limits
from ..session.hooks import SessionHooks
from ..evidence.route_paths import enumerate_routes, map_type
from ..evidence.route_risk import agent_loss_scale, node_class
from ..strategic import StrategicSnapshot
from .fight_tally import FightTally
from .models import SMITH, Choice, DecisionFrame, is_rest_destination, names_card
from .policy import LLMDecisionPolicy, model_identity
from .prompts import SOLVER_PILOT
from .screens import CAPABILITIES, MOD_REVISION, ScreenView, automatic_action, build_view
from .whatif import WhatIfTools

# stop reasons (shared names with the baseline runner where they mean the same thing)
STOP_COMBAT_ENDED = "combat_ended"
STOP_PLAYER_DEFEATED = "player_defeated"
STOP_RUN_WON = "run_won"
_ROOM_FIGHTS = ("monster", "elite", "boss")     # the state types that name the room a fight is in
STOP_RUN_OVER_UNCONFIRMED = "run_over_unconfirmed"
STOP_UNSUPPORTED_SCREEN = "unsupported_decision_screen"
STOP_NOT_IN_COMBAT = "not_in_combat"
STOP_READY_TIMEOUT = "ready_timeout"
STOP_UNRESOLVED_ACTION = "unresolved_action"
STOP_AMBIGUOUS_UNRESOLVED = "ambiguous_outcome_unresolved"
STOP_REPEATED_REJECTIONS = "repeated_rejections"
STOP_MAX_ACTIONS = "max_actions"
STOP_NO_PROGRESS = "no_progress"
STOP_GAME_UNAVAILABLE = "game_unavailable"
STOP_INTERRUPTED = "interrupted"
STOP_STEP_DONE = "step_done"
STOP_MODEL_FAILED = "model_failed"
STOP_MODEL_BUDGET = "model_budget_exhausted"
STOP_INVALID_MODEL_OUTPUT = "invalid_model_output"
STOP_INPUT_TOO_LARGE = "decision_input_too_large"
STOP_NO_ACTIONS = "no_actions_on_actionable_screen"
STOP_INDEX_MISMATCH = "adapter_index_mismatch"
STOP_AUTOBATTLE_FAILED = "autobattle_failed"

LLM_PROVENANCE_LIVE = {"data_source": "agent_generated", "behavior": "llm_policy", "is_expert_demonstration": False,
                       "note": "Choices made by an LLM through this harness. Not human or expert play."}
LLM_PROVENANCE_SCRIPTED = {"data_source": "synthetic", "behavior": "scripted_model_replies",
                           "is_expert_demonstration": False, "is_llm_reasoning": False,
                           "note": "SYNTHETIC: canned model replies (test double). Not LLM reasoning, not live play."}


# Non-combat screens that can open on top of a fight (potion or card-effect pickers). While a
# combat is open on the same floor they belong to that fight; they are not a room exit.
COMBAT_OVERLAY_KINDS = ("card_select",)
# The game's refusal while a room is still opening, e.g. "Rest site room is not open" (observed live).
_ROOM_NOT_OPEN = re.compile(r"\bnot open\b", re.I)
STATE_VERSION = 1
# Lord's Parasol (game text: "When you encounter the Merchant, immediately obtain EVERYTHING he sells.") empties the
# shop a moment after arrival and opens the card removal's picker. Seen live 2026-12-08
# (traces/20261207T183008Z-bed8b5, floors 36, 38 and 46): the shop was read with its full stock within a second of
# arrival, the model planned purchases from it, and the plan was stale when it came back; each visit took three
# model calls. The handover took under 27 s each time; how much under was not observed.
PARASOL_RELIC = "LORDS_PARASOL"
PARASOL_WAIT_S = 30.0


# Builds whose decision prompts describe the uncovered losing condition, where a card the balance would withhold
# stays offered because it answers an act-boss demand the deck has nothing for.
_BOSS_ANSWER_BUILDS = ("v0.113.1",)
_BOSS_ANSWER_TEXT = {"aoe": "an attack that hits ALL enemies", "multi_hit": "an attack that hits several times"}
# Builds whose prompts explain deck_conversions and engine_access (``evidence.conversions``, ``evidence.engine_access``).
_CONVERSION_BUILDS = ("v0.113.1",)


class _Stop(Exception):
    def __init__(self, reason: str, detail: str = "", view: ScreenView | None = None):
        super().__init__(f"{reason}: {detail}")
        self.reason, self.detail, self.view = reason, detail, view


@dataclass
class _Combat:
    key: str
    encounter_type: str | None
    start_hp: int | None
    rounds: int | None = None
    potions_used: int = 0
    act: int | None = None
    floor: int | None = None
    # HP movement seen between consecutive observations of this fight, whoever played it.
    last_hp: int | None = None
    damage: int = 0            # sum of HP decreases: what run files call damage_taken
    healed: int = 0            # sum of HP increases, including end-of-combat healing
    hp_tracked: bool = True    # False when part of the fight was not observed with this tracking
    potions_held: list | None = None   # potion names held when the fight was first seen; None = not observed
    tally: FightTally = field(default_factory=FightTally)   # which cards did the work; not kept across sessions

    def note_hp(self, hp):
        if type(hp) is not int:
            return
        if self.last_hp is not None:
            self.damage += max(0, self.last_hp - hp)
            self.healed += max(0, hp - self.last_hp)
        self.last_hp = hp


@dataclass
class CoordStats:
    decisions: int = 0
    actions_sent: int = 0
    actions_resolved: int = 0
    rejections: int = 0
    room_not_open_retries: int = 0   # refusals answered by waiting for the room and sending again
    consecutive_rejections: int = 0
    stale: int = 0
    ambiguous: int = 0
    model_retries: int = 0
    provider_retries: int = 0
    strategic_updates: int = 0
    strategic_updates_with_decision: int = 0   # plans a map decision wrote in its own reply (no planner call)
    strategic_failures: int = 0
    combats_finished: int = 0
    combats_started: int = 0
    autobattle_combats: int = 0
    tool_calls: int = 0           # what-if tool requests answered
    blocked: set = field(default_factory=set)   # (view fingerprint, action_id)


_OPP_KIND = {"select_card_reward": "card_reward", "choose_map_node": "route", "choose_event_option": "event",
             "choose_rest_option": "rest_site", "select_relic": "relic_reward", "claim_treasure_relic": "relic_reward"}
_REWARD_KIND = {"gold": "gold_reward", "potion": "potion_reward", "relic": "relic_reward", "card": "card_reward",
                "special_card": "card_reward", "card_removal": "card_removal"}
# Screens that add, remove or change deck cards: they carry deck_balance and the prompt module that reads it.
_DECK_CHOICE_KINDS = ("card_reward", "shop", "event", "card_select")
# Screens that carry the practice fights against the act boss: the deck choices, the fires and the map.
_REHEARSAL_KINDS = ("card_reward", "shop", "event", "card_select", "rest_site", "map")


class RunCoordinator:
    def __init__(self, client, policy: LLMDecisionPolicy, *, planner=None, recorder=None, expert_stats=None, autobattle=None,
                 act_boss_potion_hp: int = 0, hold_potion_hp: int = 0, last_pair_potion_hp: int = 0,
                 hallway_potion_hp: int = 0, reserve_potion_hp: int = 0, boss_rehearsal=None,
                 limits: Limits | None = None, scope: str = "run", run_id: str, run_id_source: str,
                 facts_source: str = "observed", objective: str, what_if_tools: bool = True,
                 reward_routine: bool = True, plan_with_decision: bool = False,
                 state_path=None, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep,
                 log: Callable[[str], None] = print, hooks: SessionHooks | None = None):
        if scope not in ("run", "combat", "step"):
            raise ValueError("scope must be run, combat or step")
        self.hooks = hooks or SessionHooks()         # the interface watches and pauses through these; no-ops otherwise
        self.client, self.policy, self.planner, self.rec = client, policy, planner, recorder
        self.expert_stats = expert_stats
        self.autobattle = autobattle
        # What the bridge says of the mod behind it (``game.autobattle``): CombatSolver.
        self._ab_label = getattr(autobattle, "label", "CombatSolver full-auto")
        self._ab_source = getattr(autobattle, "source", "combat_solver_full_auto")
        self.act_boss_potion_hp = act_boss_potion_hp   # CombatSolver's potion price at an act 1/2 boss; 0 = its own
        self.hold_potion_hp = hold_potion_hp           # and in the last act's fights just before its boss; 0 = its own
        self.last_pair_potion_hp = last_pair_potion_hp  # and at the first of the last act's two bosses; 0 = its own
        self.hallway_potion_hp = hallway_potion_hp     # and in every other hallway or elite fight; 0 = its own
        self.reserve_potion_hp = reserve_potion_hp     # the potion a hallway keeps for an elite or boss just ahead; 0 = none
        self.boss_rehearsal = boss_rehearsal           # practice fights against the act boss (evidence.boss_rehearsal)
        # Fingerprint of a card grid on which this agent's own toggle just made Confirm available.
        self._selection_complete: str | None = None
        # The card named with the decision to smith, until the fire's upgrade grid opens: card and room.
        self._smith_plan: dict | None = None
        self._shop_removal: dict | None = None      # the card a shop plan's removal takes out, until the shop is left
        self._shop_decided: str | None = None       # the shop room whose visit the model has already decided
        self._parasol_waited: str | None = None     # the shop room where Lord's Parasol was already waited for
        self._shop_refill_shown: str | None = None  # the shop room already shown again for The Courier's refills
        self._shop_leave_after: str | None = None   # the shop room to leave once a purchase's own picker is answered
        # Card rewards of this room's rewards screen that were opened and skipped: the game keeps listing them.
        self._skipped_card_rewards = 0
        self.reward_routine = reward_routine         # collect rewards that need no judgment without a model call
        # On a map with a real choice the decision rewrites the plan in its own reply, in place of a planner
        # call before it. Off unless the caller asks: a scripted model's replies are counted per call.
        self.plan_with_decision = plan_with_decision and planner is not None
        self._plan_reply_failed = False              # the last such reply brought no usable plan
        self._relic_counters: dict = {}              # relic id -> last counter the game showed outside combat
        self.treasures_opened = 0                    # treasure rooms entered this run
        self.whatif = WhatIfTools(self) if what_if_tools else None
        self.lim = limits or Limits()
        self.scope, self.run_id, self.run_id_source = scope, run_id, run_id_source
        self.facts_source, self.objective = facts_source, objective
        self.clock, self.sleep, self.log = clock, sleep, log
        self.stats = CoordStats()
        self.session_start = clock()
        self.last_progress = clock()
        self._last_fp = None
        self.last_view: ScreenView | None = None
        # memory
        self.encounter_key: str | None = None
        self.history: list = []
        self.turn_intent: str | None = None
        self.route_plan: dict | None = None   # survives encounters; a hypothesis shown back on map screens
        self.route_outcomes: list = []        # every finished combat this run, for re-plan triggers
        self.combat: _Combat | None = None
        self.seen_combat = False
        self.recent_outcomes: deque = deque(maxlen=10)
        self.strat_revision = 0
        self.strat_facts = None
        self.pending_combat_finished = False
        self.last_planner_result = None
        self.strat_route_key = None
        self.strat_place = None                      # (act, floor) of the last planner refresh
        self.energy_observation: dict | None = None
        self.shop_entry: dict | None = None
        self.seq = 0
        self.last_combat_facts: dict | None = None   # shown on pickers that open during a fight
        self.incoming_changes: list = []             # this encounter: intent damage moved by the agent's own actions
        self.hallway_done: dict = {}                 # act -> finished hallway fights (for the early/later class)
        self.risk_ref: dict | None = None            # pooled per-class loss seen on the latest map screen
        self.rest_checkpoints: list = []             # projected vs. actual HP on arrival at planned rest sites
        self.coverage: dict = {}                     # screen kind -> summed evidence_coverage counters
        self._coverage_seen: set = set()
        self.map_memory: dict | None = None          # the act map as last seen, and the node travelled to
        self.act_bosses: dict | None = None          # {"act", "bosses"} from the last screen that showed the act map
        self.state_path = state_path                 # same-run resume file; None disables persistence
        self._restore_pending = state_path is not None
        self.resumed_from: dict | None = None

    # ---------------------------------------------------------------- observe
    def _observe(self, label: str) -> ScreenView:
        raw = self.client.get_state()
        if self.rec:
            self.rec.raw(label, raw)
        view = build_view(raw)
        maximum = (view.facts.get("player") or {}).get("max_energy")
        if type(maximum) is int and maximum >= 0:
            self.energy_observation = {"max_energy": maximum, "run": dict(view.facts.get("run") or {}),
                                       "source": "observed player.max_energy"}
        if self.combat is not None:
            self.combat.note_hp((view.facts.get("player") or {}).get("hp"))
            if view.in_combat and view.encounter_key == self.combat.key:
                self.combat.tally.observe(view.facts)
        if view.fingerprint != self._last_fp:
            self._last_fp = view.fingerprint
            self.last_progress = self.clock()
        self.last_view = view
        self.hooks.observed(view)
        return view

    def _gate(self, point: str, view: ScreenView | None = None) -> float:
        """A safe point to honor the interface's pause or stop. Returns the seconds spent paused.

        Never called between sending an action and observing its resolution. Time spent
        paused is not a game stall, so the no-progress clock restarts on resume.
        """
        waited = self.hooks.gate(point)
        if self.hooks.stop_requested():
            raise _Stop(STOP_INTERRUPTED, "stopped from the interface", view or self.last_view)
        if waited:
            self.last_progress = self.clock()
        return waited

    def _publish_route(self):
        self.hooks.route(self.route_plan, self.map_memory)

    def _observe_tolerant(self, label, deadline) -> ScreenView | None:
        try:
            return self._observe(label)
        except (GameUnavailable, HttpError) as e:
            if self.clock() >= deadline:
                raise _Stop(STOP_GAME_UNAVAILABLE, str(e), self.last_view)
            return None

    def _check_global(self):
        now = self.clock()
        if now - self.last_progress >= self.lim.max_no_progress_s:
            raise _Stop(STOP_NO_PROGRESS, f"state unchanged for {self.lim.max_no_progress_s}s", self.last_view)

    def _wait_ready(self) -> ScreenView:
        deadline = self.clock() + self.lim.ready_timeout_s
        stable, prev = 0, None
        self.hooks.step("waiting", "Waiting for a screen that is ready for a decision")
        while True:
            if self._gate("wait"):
                deadline = self.clock() + self.lim.ready_timeout_s
                stable, prev = 0, None
            self._check_global()
            v = self._observe_tolerant("wait_ready", deadline)
            if v is not None and self.autobattle is not None:
                status = self._autobattle_control("status", v)
                self.hooks.autobattle(status)
                if status.get("combat_in_progress"):
                    self._delegate_autobattle(v)
                    deadline = self.clock() + self.lim.ready_timeout_s
                    stable, prev = 0, None
                    self.hooks.step("waiting", "Waiting for a screen that is ready for a decision")
                    continue
                if self._ab_armed(status):
                    self._autobattle_control("off", v)
            if v is not None:
                stable = stable + 1 if v.fingerprint == prev else 1
                prev = v.fingerprint
                if stable >= self.lim.settle_polls:
                    self._raise_if_stop(v)
                    if v.ready:
                        return v
            if self.clock() >= deadline:
                raise _Stop(STOP_READY_TIMEOUT, f"no ready screen after {self.lim.ready_timeout_s}s "
                                                f"(last: {v.kind if v else 'unreadable'})", v)
            self.sleep(self.lim.poll_interval_s)

    def _autobattle_control(self, command, view):
        try:
            return self.autobattle.control(command)
        except GameClientError as exc:
            raise _Stop(STOP_AUTOBATTLE_FAILED, str(exc), view) from exc

    @staticmethod
    def _ab_playing(status) -> bool:
        """Whether CombatSolver is playing the open fight."""
        return bool(status.get("playing"))

    @staticmethod
    def _ab_armed(status) -> bool:
        """Whether it is still switched on and has to be switched off between fights."""
        return bool(status.get("armed"))

    def _send_fight_policy(self, view):
        """Tell CombatSolver this fight's potion prices before it is switched on (``game.combat_solver``)."""
        combat = self.combat
        kind, act, rows = combat.encounter_type if combat else None, combat.act if combat else None, self._rows_to_boss(view)
        prices = {"act_boss_hp": self.act_boss_potion_hp, "hold_hp": self.hold_potion_hp, "rows_to_boss": rows,
                  "pair_hp": self.last_pair_potion_hp, "bosses_after": self._bosses_after(view),
                  "hallway_hp": self.hallway_potion_hp, "reserve_hp": self.reserve_potion_hp,
                  "rooms_ahead": self._rooms_to_elite_or_boss(view, rows)}
        player = (view.facts or {}).get("player") or {}
        dummy = combat_solver.dummy_reward((view.facts or {}).get("enemies"))
        policy = combat_solver.fight_policy(kind, act, (view.facts or {}).get("potions"), **prices,
                                            hp=player.get("hp"), max_hp=player.get("max_hp"), dummy=dummy)
        priced = combat_solver.policy_kind(kind, act, **prices, dummy=dummy)
        try:
            self.autobattle.configure(policy)
        except GameClientError as exc:
            raise _Stop(STOP_AUTOBATTLE_FAILED, f"CombatSolver did not take this fight's policy: {exc}", view) from exc
        self.log(f"combat: {combat_solver.describe(policy, priced)}")
        if self.rec:
            self.rec.event("autobattle_policy", {"source": self._ab_source, "encounter": view.encounter_key,
                                                 "encounter_type": kind, "act": act, "rows_to_boss": rows,
                                                 "rooms_to_elite_or_boss": prices["rooms_ahead"],
                                                 "bosses_after": prices["bosses_after"], "priced_as": priced,
                                                 "potions_held_for_boss": priced == "held", "policy": policy,
                                                 "hp": player.get("hp"), "max_hp": player.get("max_hp"),
                                                 "next_fight_drop_chance_pct":
                                                     drop_state(self.route_outcomes)["next_fight_drop_chance_pct"]})

    def _boss_rows(self, view):
        """(the map row of the room being fought in, the rows of this act's bosses), by the last observed map;
        None when that map is not the one the agent travelled from (another act, a session resumed inside the
        room) or shows no boss."""
        m, run = self.map_memory, (view.facts or {}).get("run") or {}
        if (not m or not m.get("chosen") or m.get("act") != run.get("act") or type(m.get("floor")) is not int
                or run.get("floor") != m["floor"] + 1):
            return None
        rows = [b.get("row") for b in m.get("bosses") or [] if type(b.get("row")) is int]
        here = m["chosen"].get("row")
        return (here, rows) if rows and type(here) is int else None

    def _rows_to_boss(self, view):
        """The map rows from the room being fought in to this act's boss; None when the map is not known."""
        found = self._boss_rows(view)
        return min(found[1]) - found[0] if found else None

    def _rooms_to_elite_or_boss(self, view, rows_to_boss):
        """The rooms from the one being fought in to the next elite or boss (1: the next room), by the stored route
        plan when it is this act's and holds this room; otherwise the map rows to the boss (``rows_to_boss``),
        which says nothing of elites. None when neither is known."""
        plan, m = self.route_plan, self.map_memory
        chosen = (m or {}).get("chosen") or {}
        here = [chosen.get("col"), chosen.get("row")]
        run = (view.facts or {}).get("run") or {}
        if (plan and plan.get("act") == run.get("act") and rows_to_boss is not None and plan.get("trajectory")
                and here in [list(c) for c in plan.get("coords") or []]):
            at = [list(c) for c in plan["coords"]].index(here)
            ahead = [s.get("type") for s in plan["trajectory"][at + 1:]]
            return next((i for i, t in enumerate(ahead, 1) if t in ("elite", "boss")), rows_to_boss)
        return rows_to_boss

    def _bosses_after(self, view):
        """How many of this act's bosses the map shows after the room being fought in (1 at the first of two
        bosses, 0 at the last); None when the map is not known."""
        found = self._boss_rows(view)
        return sum(row > found[0] for row in found[1]) if found else None

    def _answer_opening_selection(self, view):
        """Answer a relic's card prompt that opens a fight, which CombatSolver does not (``combat_solver``);
        returns the screen that follows, or ``view`` itself when there is no such prompt to answer."""
        selection = (view.facts or {}).get("selection") or {}
        if (view.kind != "hand_select" or (view.combat_round or 1) > 1 or selection.get("can_confirm") is not True
                or selection.get("selected_cards")
                or combat_solver.OPENING_REPLACE_PROMPT not in str(selection.get("prompt") or "").lower()
                or self._ab_playing(self._autobattle_control("status", view))):
            return view
        picks = combat_solver.opening_replacements(selection)
        names = {card.get("index"): card.get("name") for card in selection.get("selectable_cards") or []}
        try:
            for index in picks:
                self.stats.actions_sent += 1
                reply = self.client.post_action({"action": "combat_select_card", "card_index": index})
                if not reply.accepted:
                    raise GameClientError(f"selecting hand card {index} was refused: {reply.error}")
                self.stats.actions_resolved += 1
                self.sleep(self.lim.poll_interval_s)
            self.stats.actions_sent += 1
            reply = self.client.post_action({"action": "combat_confirm_selection"})
            if not reply.accepted:
                raise GameClientError(f"confirming the selection was refused: {reply.error}")
            self.stats.actions_resolved += 1
        except GameClientError as exc:
            raise _Stop(STOP_AUTOBATTLE_FAILED, f"the opening card prompt could not be answered: {exc}", view) from exc
        replaced = [names.get(index) for index in picks]
        self.log(f"combat: opening prompt answered for CombatSolver ({selection.get('prompt')}): replaced "
                 f"{replaced or 'nothing'}")
        if self.rec:
            self.rec.event("opening_selection", {"encounter": view.encounter_key, "prompt": selection.get("prompt"),
                                                 "replaced": replaced, "rule": "curses, statuses, Strikes and Defends"})
        self.last_progress = self.clock()
        deadline, after = self.clock() + self.lim.ready_timeout_s, view
        while self.clock() < deadline:
            self.sleep(self.lim.poll_interval_s)
            after = self._observe_tolerant("opening_selection", deadline) or after
            if after.kind != "hand_select" or after.terminal:
                break
        return after

    def _answer_turn_start_exhaust(self, view):
        """Answer a relic's "Choose a card to Exhaust." prompt at the start of a turn, which CombatSolver does
        not (``combat_solver.turn_start_exhaust``); returns the screen that follows, or ``view`` itself when
        there is no such prompt. Called only while the solver is not playing: a card's own Exhaust choice is
        the solver's."""
        if view.kind != "hand_select":
            return view
        selection = (view.facts or {}).get("selection") or {}
        pick = combat_solver.turn_start_exhaust(selection)
        chosen = selection.get("selected_cards") or []
        # A card already selected and waiting for its confirmation: a session that stopped between the two.
        pending = (pick is None and len(chosen) == 1 and selection.get("can_confirm") is True
                   and combat_solver.TURN_START_EXHAUST_PROMPT in str(selection.get("prompt") or "").lower())
        if pick is None and not pending:
            return view
        name = (chosen[0].get("name") if pending else
                next((c.get("name") for c in selection.get("selectable_cards") or [] if c.get("index") == pick), None))
        try:
            if not pending:
                self.stats.actions_sent += 1
                reply = self.client.post_action({"action": "combat_select_card", "card_index": pick})
                if not reply.accepted:
                    raise GameClientError(f"selecting hand card {pick} was refused: {reply.error}")
                self.stats.actions_resolved += 1
                self.sleep(self.lim.poll_interval_s)
            # The game holds the selected card until it is confirmed (seen live 2026-12-08: can_confirm turns true).
            self.stats.actions_sent += 1
            reply = self.client.post_action({"action": "combat_confirm_selection"})
            if not reply.accepted:
                raise GameClientError(f"confirming the selection was refused: {reply.error}")
            self.stats.actions_resolved += 1
        except GameClientError as exc:
            raise _Stop(STOP_AUTOBATTLE_FAILED, f"the turn-start Exhaust prompt could not be answered: {exc}", view) from exc
        self.log(f"combat: turn-start prompt answered for CombatSolver ({selection.get('prompt')}): gave up {name}")
        if self.rec:
            self.rec.event("turn_start_selection", {"encounter": view.encounter_key, "round": view.combat_round,
                                                    "prompt": selection.get("prompt"), "exhausted": name,
                                                    "rule": "curse or status, pays when Exhausted, Strike, Defend, cheapest"})
        self.last_progress = self.clock()
        deadline, after = self.clock() + self.lim.ready_timeout_s, view
        while self.clock() < deadline:
            self.sleep(self.lim.poll_interval_s)
            after = self._observe_tolerant("turn_start_selection", deadline) or after
            if after.kind != "hand_select" or after.terminal:
                break
        return after

    def _delegate_autobattle(self, view):
        """Yield the whole fight to CombatSolver, in-fight card choices included."""
        if self._restore_pending:
            self._restore_pending = False
            self._load_state(view)
        view = self._answer_opening_selection(view)
        if not self._ab_playing(self._autobattle_control("status", view)):
            view = self._answer_turn_start_exhaust(view)
        if view.terminal:
            self._raise_if_stop(view)
        if view.in_combat:
            self._track_encounter(view)
        if (self.act_boss_potion_hp > 0 or self.hold_potion_hp > 0 or self.last_pair_potion_hp > 0
                or self.hallway_potion_hp > 0 or self.reserve_potion_hp > 0):
            # otherwise the session's policy holds for every fight
            self._send_fight_policy(view)
        # A solver that cannot take the fight yet says so (``can_play`` false: the play phase has not opened) and is
        # asked again; one that was playing and stopped is switched on again ``rearms`` times, then the session stops.
        played, rearms = self._ab_playing(self._autobattle_control("on", view)), getattr(self.autobattle, "rearms", 0)
        handed = asked = self.clock()
        idle_since = None
        self.log(f"combat: handing the fight to {self._ab_label} (no LLM combat actions)")
        if self.rec:
            self.rec.event("autobattle_started", {"source": self._ab_source, "encounter": view.encounter_key})
        self.hooks.step("autobattle", "Autobattle is playing this fight")
        while True:
            if self.hooks.pause_requested() or self.hooks.stop_requested():
                # The mod must stop playing before the session waits; it is switched back on after resume.
                self._autobattle_control("off", view)
                if self.rec:
                    self.rec.event("autobattle_paused", {"encounter": view.encounter_key})
                self._gate("autobattle", view)
                if self._autobattle_control("status", view).get("combat_in_progress"):
                    self._autobattle_control("on", view)
                    if self.rec:
                        self.rec.event("autobattle_resumed", {"encounter": view.encounter_key})
                self.hooks.step("autobattle", "Autobattle is playing this fight")
            self._check_global()
            status = self._autobattle_control("status", view)
            self.hooks.autobattle(status)
            if not status.get("combat_in_progress"):
                self._autobattle_control("off", view)
                after = self._observe("autobattle_finished")
                if after.terminal:
                    self._raise_if_stop(after)
                self._finish_combat(after, *self._delegated_result(after))
                self.stats.autobattle_combats += 1
                self._save_state()
                if self.rec:
                    self.rec.event("autobattle_finished", {"source": self._ab_source, "screen": after.kind})
                self.log(f"combat: Autobattle finished; the model resumes on {after.kind}")
                if self.scope in ("combat", "step"):
                    raise _Stop(STOP_COMBAT_ENDED, f"{self._ab_label} finished", after)
                return
            if self._ab_playing(status):
                played, idle_since = True, None
                if status.get("searching"):
                    self.last_progress = self.clock()   # a search the mod bounds itself is not a stalled game
            else:
                now = self.clock()
                idle_since = now if idle_since is None else idle_since
                why = str(status.get("refused") or status.get("solver_stop_reason") or status.get("solver_status")
                          or "no reason given")[:200]
                if played and rearms <= 0:
                    raise _Stop(STOP_AUTOBATTLE_FAILED, f"CombatSolver stopped playing this fight ({why}) and stopped "
                                "again each time it was switched on; no LLM combat fallback", view)
                if not played and now - handed >= self.lim.ready_timeout_s:
                    raise _Stop(STOP_AUTOBATTLE_FAILED, f"CombatSolver did not take the fight ({why}); "
                                                        "no LLM combat fallback", view)
                # Not the player's play phase: nothing to switch on yet. Asked all the same after a while, because
                # the solver also takes over a start-of-turn choice, which it does not report as playable.
                waiting = status.get("can_play") is False and now - idle_since < self.lim.ready_timeout_s / 4
                if now - idle_since >= 2.0:     # two seconds of not playing: the prompt is the turn's, not a card's
                    answered = self._answer_turn_start_exhaust(view)
                    if answered is not view:
                        view, idle_since = answered, None
                        if view.terminal:
                            self._raise_if_stop(view)
                        continue
                # A full second of not playing, not one poll: CombatSolver switches itself off as the last enemy
                # falls, a moment before the game reports the fight over (seen live on v0.113.1).
                if not waiting and now - max(asked, idle_since) >= 1.0:
                    try:
                        again = self.autobattle.control("on")
                    except GameClientError as exc:
                        # The fight can still end between the status read and this request: the bridge then has no
                        # combat to switch on, and the status read at the top of the loop finishes the fight.
                        if self._autobattle_control("status", view).get("combat_in_progress"):
                            raise _Stop(STOP_AUTOBATTLE_FAILED, str(exc), view) from exc
                        continue
                    if played:
                        rearms -= 1
                        self.log(f"combat: CombatSolver stopped playing ({why}); switched it on again")
                        if self.rec:
                            self.rec.event("autobattle_rearmed", {"source": self._ab_source, "reason": why, "left": rearms})
                    asked, idle_since = now, None
                    played = self._ab_playing(again) or played
            self.sleep(self.lim.poll_interval_s)
            observed = self._observe_tolerant("autobattle", self.last_progress + self.lim.ready_timeout_s)
            if observed is not None:
                view = observed
                if view.in_combat:
                    self._track_encounter(view)
                if view.terminal:
                    self._raise_if_stop(view)

    def _delegated_result(self, after: ScreenView) -> tuple[str, str | None]:
        """(result, note) for a delegated fight that just ended without a game-over screen.

        Enemies that were dead at the last poll mean a win. Enemies still alive then are settled by
        the screen that follows: a kill between two polls leads to the rewards screen, while a fight
        that ends another way (a turn limit running out, an enemy leaving) does not. That second case
        is recorded as ``unknown`` with what was seen, never as a victory.
        """
        alive = [e for e in (self.last_combat_facts or {}).get("enemies") or []
                 if type(e.get("hp")) is int and e["hp"] > 0]
        if not alive:
            return "victory", None
        deadline, v = self.clock() + self.lim.ready_timeout_s, after
        while v.kind == "combat_ended" and self.clock() < deadline:   # the short gap before the next screen
            self.sleep(self.lim.poll_interval_s)
            v = self._observe_tolerant("autobattle_finished", deadline) or v
            if v.terminal:
                self._raise_if_stop(v)
        if v.kind in ("rewards", "card_reward"):
            return "victory", None
        seen = "; ".join(
            f"{e.get('name') or '?'} {e['hp']}/{e.get('max_hp')} HP"
            + (" [" + ", ".join(f"{s.get('name')} {s.get('amount')}" for s in (e.get("statuses") or [])[:3]) + "]"
               if e.get("statuses") else "")
            for e in alive[:2])
        return "unknown", (f"NOT CONFIRMED AS A WIN: last seen {seen}; no rewards screen followed (next: {v.kind}). "
                           "Assume any reward for winning was not received.")

    def _run_won(self) -> str | None:
        """Why the game-over screen now showing ends a won run; None when it does not.

        The screen itself does not say: the mod reports 0 HP and "Run ended." after a win as after a death
        (traces/20261201T170740Z-f498cd, a Silent run recorded as a defeat with both last bosses beaten and
        64/80 HP left). A run is won when the bosses of the last act are beaten, both of them where the act
        ends in two: the fights finished last are then won boss fights of that act, as many as the map showed
        bosses, and no fight is open (a death leaves its fight open, and it is closed as a defeat). The game's
        own record of the run settles it either way when it exists.
        """
        if self.combat:
            return None
        recorded = run_record.won(self.run_id) if self.run_id_source == "mod_compendium" else None
        last_act = max(combat_solver.ACT_BOSSES_HEALED) + 1
        beaten = 0
        for outcome in reversed(self.route_outcomes):
            if (str(outcome.get("encounter_type") or "").lower() != "boss" or outcome.get("result") != "victory"
                    or type(outcome.get("act")) is not int or outcome["act"] < last_act):
                break
            beaten += 1
        memory = self.map_memory if isinstance(self.map_memory, dict) else {}
        shown = len(memory.get("bosses") or []) if memory.get("act") == last_act else 0
        if recorded is True:
            return ("the game recorded the run as won"
                    + (f"; {beaten} boss fight(s) of act {last_act} won last" if beaten else ""))
        if recorded is False or not beaten or beaten < max(1, shown):
            return None
        return (f"the last {beaten} fight(s) were won boss fights of act {last_act}"
                + (f", which ends in {shown}" if shown else "") + "; the game's own record was not found")

    def _raise_if_stop(self, v: ScreenView):
        if v.terminal:
            if self.combat:
                self._finish_combat(v, "defeat" if v.terminal == "defeat" else "unknown")
            won = self._run_won()
            if won:
                raise _Stop(STOP_RUN_WON, f"game_over screen after a won run: {won}", v)
            raise _Stop(STOP_PLAYER_DEFEATED if v.terminal == "defeat" else STOP_RUN_OVER_UNCONFIRMED,
                        f"game_over screen ({v.terminal})", v)
        if (self.scope == "combat" and self.seen_combat and not v.in_combat and self.combat
                and not self._fight_overlay(v)):
            self._finish_combat(v, "victory")
            raise _Stop(STOP_COMBAT_ENDED, f"left combat (screen {v.kind})", v)
        if v.unsupported:
            raise _Stop(STOP_UNSUPPORTED_SCREEN, f"missing capability - {v.unsupported}", v)

    # -------------------------------------------------------- encounter memory
    def _fight_overlay(self, v: ScreenView) -> bool:
        """A picker that opened during the current fight (same floor, combat still open)."""
        return (self.combat is not None and not v.in_combat and v.kind in COMBAT_OVERLAY_KINDS
                and v.encounter_key == self.combat.key.rsplit(":", 1)[0] + ":room")

    def _track_encounter(self, v: ScreenView):
        key = self.combat.key if self._fight_overlay(v) else v.encounter_key
        if key != self.encounter_key:
            if self.combat and not v.in_combat:
                self._finish_combat(v, "victory")
            self.history, self.turn_intent, self.incoming_changes = [], None, []
            self.encounter_key = key
            self._skipped_card_rewards = 0
            if v.kind == "treasure":
                self.treasures_opened += 1
        if not v.in_combat and not self._fight_overlay(v):
            # Outside fights only: a counter some relics show during a fight alone is not a count of uses.
            for r in v.facts.get("relics") or []:
                if r.get("id") and type(r.get("counter")) is int:
                    self._relic_counters[str(r["id"])] = r["counter"]
        if v.in_combat:
            self.seen_combat = True
            if self.combat is None or self.combat.key != v.encounter_key:
                run = v.facts.get("run") or {}
                self.combat = _Combat(v.encounter_key, v.state_type, v.facts["player"]["hp"],
                                      act=run.get("act"), floor=run.get("floor"),
                                      last_hp=v.facts["player"]["hp"], potions_held=_potion_names(v.facts))
                self.stats.combats_started += 1
            elif self.combat.encounter_type not in _ROOM_FIGHTS and v.state_type in _ROOM_FIGHTS:
                # The fight was first seen on a card prompt that opened it: its room type shows only now.
                self.combat.encounter_type = v.state_type
            if v.combat_round is not None:
                self.combat.rounds = max(self.combat.rounds or 0, v.combat_round)
            self.last_combat_facts = {k: v.facts.get(k) for k in ("combat", "player", "hand", "piles", "enemies",
                                                                  "turn_outlook")}
        elif v.kind == "rest_site":
            self._rest_checkpoint(v)
        elif v.kind == "rewards":
            self._note_potion_drop(v)

    def _counter_note(self, relic: dict) -> str | None:
        """What a relic's vanished counter means, as an observation; None while it shows one or never did."""
        last = self._relic_counters.get(str(relic.get("id")))
        if last is None or relic.get("counter") is not None:
            return None
        return (f"OBSERVED: this relic showed a counter earlier in the run (last seen {last}) and shows none now. "
                "For an effect its text limits to a number of uses, those uses are spent.")

    def _reward_routine(self, v: ScreenView) -> tuple | None:
        """(candidate, reason) for the next step on a rewards screen that needs no judgment, else None.

        Gold, relics and potions that all fit the free slots cost nothing to take, and opening a card
        reward only shows its cards. Relics go before potions so a relic that adds slots counts. A card
        reward that was opened and skipped stays in the game's list; it is never opened again. What is
        left for the model is more potions than free slots (which to keep is a choice: a rest with Tiny
        Mailbox offers two) and reward kinds that are a choice in themselves."""
        if v.kind != "rewards" or not v.ready or v.unsupported or v.terminal:
            return None
        details = v.facts.get("screen_details") or {}
        items = details.get("items") or []
        if any(x.get("index") is None for x in items):
            return None
        by_id = {c["action_id"]: c for c in v.candidates}

        def claim(x):
            return by_id.get(f"reward_{x['index']}")
        for kind, why in (("gold", "Gold costs nothing to take."), ("relic", "A reward relic costs nothing to take.")):
            x = next((x for x in items if x.get("type") == kind and claim(x)), None)
            if x:
                return claim(x), why
        held, slots = v.facts.get("potions"), v.facts.get("max_potion_slots")
        potions = [x for x in items if x.get("type") == "potion" and claim(x)]
        if potions and isinstance(held, list) and type(slots) is int and len(potions) <= slots - len(held):
            return claim(potions[0]), "A potion slot is free."
        cards = [x for x in items if x.get("type") == "card" and claim(x)]
        if len(cards) > self._skipped_card_rewards:
            return (claim(cards[self._skipped_card_rewards]),
                    "This only opens the card reward: no card is taken or skipped here, the pick is the next decision.")
        if (cards and len(cards) == len(items) and details.get("can_proceed") is True and "proceed" in by_id):
            return by_id["proceed"], "The card reward left here was already seen and skipped."
        return None

    def _balance_advice(self, v: ScreenView) -> list:
        """Limitation lines on the offered cards that would only add to a role the deck already holds too many of.

        Every such card stays on offer: the model sees all of them, and these lines advise against the ones the
        deck's counts read as making it worse. A card the best players grade S or A (or the owner calls strong)
        is left out of that advice: the count says the deck holds many cards of its role, the grade says this
        one is worth weighing all the same (CARD STRENGTH). A card that answers an act-boss demand nothing in the
        deck supplies gets its own line instead (``_boss_answers``).

        The owner's rules of 2026-12-07 and 2026-12-09 add two kinds of line. A copy beyond the second of a card
        (``copies``) is advised against strongly whatever its grade, S included, except for the few cards with no
        downside: the S-or-A exception let third and fourth copies through in the streak of 2026-12-06, and the
        top-of-S exception that followed let an Ironclad take four Pommel Strikes. The owner's rule of 2026-12-14
        tightens it for the Ironclad, whose plans hold a card once (``DeckPlan.copy_limit``): its second copy gets
        a line of its own. And a card that fills nothing needs a purpose: it
        is listed for a named job, and against from the act in which such a card is skipped unless it is graded
        S or A (until then that rule was prose, which the model did not follow).

        The owner's guidance of 2026-12-08 adds a third: an Attack that only deals damage, offered past the deck's
        first attacks (``plain_damage``), is advised against by name, with the attack held that already hits ALL
        enemies when it would be one more of those. One graded S or A is listed as needing a purpose instead."""
        state, offers = self._balance_offers(v)
        worse = {aid: o for aid, o in offers.items() if o["effect"] == "worsens"}
        copies = {aid: o for aid, o in worse.items() if "copies" in o["adds_to_over_supplied"]}
        answers = self._boss_answers(v, {aid: o for aid, o in worse.items() if aid not in copies})
        lines = list(answers.values())
        character = (v.facts.get("run") or {}).get("character")
        details = {c["action_id"]: c["details"] for c in v.candidates}

        def strong(aid) -> bool:
            return card_strength.well_graded(character, details.get(aid) or {})

        costly = {aid: o for aid, o in copies.items() if o["further_copy"].get("per_turn_cost")}
        if costly:
            lines.append("STRONGLY ADVISED AGAINST, a second copy of a card that charges a cost at the start of "
                         "every turn (current_facts.deck_balance_offers further_copy.per_turn_cost): "
                         + "; ".join(f"{o['name']} (would be copy {o['further_copy']['copies_held'] + 1})"
                                     for o in costly.values())
                         + ". Such a card is held once: a second copy doubles what every turn of every fight "
                           "costs, and the one held already does the job. Leave them, whatever the grade and "
                           "however well two of them would stack.")
        second = {aid: o for aid, o in copies.items()
                  if aid not in costly and o["further_copy"]["copies_held"] < deck_balance.COPY_LIMIT}
        if second:
            lines.append("STRONGLY ADVISED AGAINST, a second copy of a card this deck already holds "
                         "(current_facts.deck_balance_offers adds_to_over_supplied copies): "
                         + "; ".join(o["name"] for o in second.values())
                         + ". This character's deck holds a card once: a second copy is almost never worth a "
                           "pick, whatever its grade, an S card included. The copy held already does the card's "
                           "job, and the pick is better spent on a card the deck does not hold or left. Leave "
                           "them. One is taken only when you can name the fight on the route ahead that this "
                           "deck loses without a second copy and say why the copy held does not win it; its "
                           "grade, an effect that stacks, finding it sooner, a role the counts mark short (fill "
                           "it with a different card) and gold no later shop can use are not such reasons.")
        if len(copies) > len(costly) + len(second):
            lines.append("STRONGLY ADVISED AGAINST, a copy beyond the second of a card the deck already holds twice "
                         "(current_facts.deck_balance_offers adds_to_over_supplied copies): "
                         + "; ".join(f"{o['name']} (would be copy {o['further_copy']['copies_held'] + 1})"
                                     for aid, o in copies.items() if aid not in costly and aid not in second)
                         + ". Two copies do a card's job, whatever its grade, an S card included: a third is drawn "
                           "in place of a card this deck lacks and makes the deck worse. Leave them. One is taken "
                           "only when you can name the fight on the route ahead that this deck loses without "
                           "another copy and say why the copies held do not win it; its grade, an effect that "
                           "stacks, finding it sooner, a need the copies held already cover, and gold no later "
                           "shop can use are not such reasons.")
        plain = {aid: o for aid, o in worse.items() if "plain_damage" in o["adds_to_over_supplied"]
                 and aid not in answers and aid not in copies}
        late = [o for aid, o in plain.items() if not strong(aid)]
        if late:
            def named(o) -> str:
                held = (o.get("plain_attack") or {}).get("hits_all_already_held")
                return o["name"] + (f" (hits ALL enemies, which {' and '.join(held)} already {'do' if len(held) > 1 else 'does'})"
                                    if held else "")

            lines.append("ADVISED AGAINST, plain damage this late (current_facts.deck_balance_offers "
                         "adds_to_over_supplied plain_damage): " + "; ".join(named(o) for o in late)
                         + ". Each is an Attack taken for its damage up front, with nothing that lasts (no "
                           "scaling, no Block, no Weak or Vulnerable). That is what a starter deck needs on its "
                           "first floors; this deck already holds its first attacks, and the fights ahead are "
                           "decided by damage that grows, Block and draw, which such a card is drawn in place of. "
                           "Skip them. One is taken only when you can name the fight on the route ahead that this "
                           "deck loses without it and say why the cards held do not win it; that damage reads "
                           "short or light, that it beats a Strike, its damage for the energy, and one more attack "
                           "that hits ALL enemies when one is held are not such reasons.")
        against = [o for aid, o in worse.items()
                   if aid not in answers and aid not in copies and aid not in plain and not strong(aid)]
        if against:
            lines.append("ADVISED AGAINST, by the deck's counts (current_facts.deck_balance_offers effect worsens) "
                         "and with no S or A grade from the best players to outweigh them: each adds only to a "
                         "role or track this deck already holds too many of: "
                         + "; ".join(f"{o['name']} ({', '.join(o['adds_to_over_supplied'])})".replace("_", " ")
                                     for o in against)
                         + ". They are offered so that you can still take one for a fight the deck has nothing for; "
                           "say which fight and why the cards held do not win it. Otherwise skip them.")
        fits = self._deck_fits(v, {aid for aid, o in offers.items() if o["effect"] != "worsens"})
        if fits:
            lines.append("FITS WHAT THIS DECK ALREADY DOES (current_facts.deck_conversions): "
                         + "; ".join(fits.values())
                         + ". A card that feeds or pays off what the deck already holds does more here than in a "
                           "typical deck, so it is worth more than its grade says: among the offers that are not "
                           "advised against, weigh it ahead of a general-purpose card (energy, draw, a plain "
                           "Block or damage card) of similar grade, and count that fit as its purpose.")
        neutral = {aid: o for aid, o in offers.items() if o["effect"] == "neutral" and aid not in fits}
        skipping = bool(state) and state.get("neutral_cards") == "skip_unless_strong"
        no_role = [o["name"] for aid, o in neutral.items() if skipping and not strong(aid)]
        purpose = ([o["name"] for aid, o in neutral.items() if not (skipping and not strong(aid))]
                   + [o["name"] for aid, o in plain.items() if strong(aid)])
        if no_role:
            lines.append("ADVISED AGAINST, no role in this deck: " + "; ".join(no_role) + ". By the deck's counts "
                         "each fills no missing or short role or track, and none is graded S or A by the best "
                         "players. Every card added needs a purpose; one that does not benefit the deck makes it "
                         "worse than no card, because it is drawn in place of the cards that do. Skip them, unless "
                         "you can name the fight on the route ahead that this deck loses without the card and say "
                         "why the cards held do not win it.")
        if purpose:
            lines.append("NEEDS A PURPOSE: " + "; ".join(purpose) + ". By the deck's counts each fills no missing or "
                         "short role or track. Take one only when your reason names the job it does in this deck "
                         "that no card held does (a kind of fight it wins, a demand of the act boss, a piece the "
                         "plan's engine lacks); that it is a strong card, or its grade, is not a purpose. If you "
                         "cannot name one, skip: an unused reward is not a loss, a card without a job is.")
        return lines

    def _deck_fits(self, v: ScreenView, among) -> dict:
        """action_id -> how an offered card fits what the deck already does: it makes a resource cards held pay
        for (Exhaust with Feel No Pain held), or pays for one the deck makes. Stat resources (Strength, which every
        attack uses) are left out: only a held payoff or a held source counts. ``among``: the offers to look at."""
        rows = conversions.deck_conversions(v.facts.get("deck"))
        if not rows:
            return {}
        held = {r["resource"]: r for r in rows}
        character = (v.facts.get("run") or {}).get("character")
        cards = [(c["action_id"], c["details"]) for c in v.candidates if c["action_id"] in among
                 and (card_strength.owner_note(character, c["details"].get("id") or c["details"].get("card_id"))
                      or (None,))[0] != card_strength.WEAK]     # a card the owner calls weak is not lifted by a fit
        out = {}
        for offer in conversions.offer_conversions(rows, cards):
            parts = []
            for add in offer["adds"]:
                row = held.get(add["resource"]) or {}
                if conversions.RESOURCES[add["resource"]][2] != "payoff":
                    continue
                if add["as"] == "source" and add["deck_converters"]:
                    names = ", ".join(row.get("converter_cards") or []) or f"{add['deck_converters']} card(s) held"
                    parts.append(f"makes {add['resource']}, paid for by {names}")
                elif add["as"] == "converter" and add["deck_sources"]:
                    names = ", ".join(row.get("source_cards") or []) or f"{add['deck_sources']} card(s) held"
                    parts.append(f"pays for {add['resource']}, made by {names}")
            if parts:
                out[offer["action_id"]] = f"{offer['name']} ({'; '.join(parts)})"
        return out

    def _shop_advice(self, v: ScreenView) -> list:
        """Limitation lines for a shop: the visit is one spending decision over everything the gold can buy, with
        no kind of item ahead of another (owner's guidance of 2026-12-10, for every character: "it should be one
        large collective decision on how to spend your money, no one thing should take priority over the others").
        It replaces that morning's "relics come first" line, which had the model settle the relics before it looked
        at cards, potions and the removal. Everything affordable is listed by kind in one line, and a relic that
        cuts prices is shown with what the rest of the gold buys after it, as a fact for the comparison."""
        if v.kind != "shop" or v.in_combat:
            return []
        gold = (v.facts.get("player") or {}).get("gold")
        items = [c["details"] for c in v.candidates if c["kind"] == "shop_purchase"
                 and type(c["details"].get("price")) is int]
        if type(gold) is not int or not items:
            return []
        can = [d for d in items if d["price"] <= gold]

        def named(d) -> str:
            kind = d.get("category")
            if kind == "relic":
                return f"{d.get('relic_name')} ({d['price']} gold: {d.get('relic_description')})"
            if kind == "potion":
                return f"{d.get('potion_name')} ({d['price']} gold: {d.get('potion_description')})"
            return f"{d.get('card_name') or d.get('name') or 'card removal'} ({d['price']} gold)"

        lines = []
        discount = [r for r in can if r.get("category") == "relic"
                    and (str(r.get("relic_id") or "").upper() == "MEMBERSHIP_CARD"
                         or re.search(r"\bdiscount\b", str(r.get("relic_description") or ""), re.I))]
        ahead = ((v.facts.get("route_context") or {}).get("ahead_over_all_continuations") or {}).get("shops_before_boss")
        if discount:
            d = discount[0]
            left = gold - d["price"]
            later = (f" The route ahead passes {ahead.get('min')} to {ahead.get('max')} more shop(s) before the boss, "
                     "and every shop of the later acts after that." if isinstance(ahead, dict) else "")
            lines.append(f"{d['relic_name']} CUTS EVERY PRICE ({d['price']} gold; {d.get('relic_description')}). From "
                         f"the moment it is bought, here and in every later shop: the {left} gold left then buys "
                         f"what {left * 2} buys now." + later + " Count that when you compare packages. When it is "
                         "part of yours, put it at the head of shop_plan; the shop is then shown again at the new "
                         "prices and you plan the rest of the visit.")
        if can:
            kinds = (("relics", "relic"), ("cards", "card"), ("potions", "potion"), ("the removal", "card_removal"))
            listed = "; ".join(f"{label}: " + ", ".join(named(d) for d in can if d.get("category") == kind)
                               for label, kind in kinds if any(d.get("category") == kind for d in can))
            lines.append(f"ONE SPENDING DECISION. Gold {gold}. Affordable here, by kind: {listed}. All of it competes "
                         "for the same gold, and no kind comes first: weigh cards, relics, potions and the removal "
                         "together by what each does for this deck in the fights ahead, and choose the combination "
                         "that does most for the gold, or keep the gold when nothing here does enough. Say in reason "
                         "why your package beats the best alternative that spends the gold differently.")
        return lines

    def _balance_offers(self, v: ScreenView) -> tuple:
        """(the deck's balance, every offered card's balance effect by action_id) at card rewards and shops;
        (None, {}) elsewhere."""
        if (v.kind not in ("card_reward", "shop") or v.in_combat or self._fight_overlay(v)
                or v.facts.get("combat_context")):
            return None, {}
        run = v.facts.get("run") or {}
        state = deck_balance.balance(v.facts.get("deck"), run.get("act"), run.get("character"),
                                     relics=v.facts.get("relics"), mode=modes.of_run(run))
        if not state:
            return None, {}
        offers = deck_balance.offer_effects(state, [
            (c["action_id"], c["details"]) for c in v.candidates
            if c["kind"] == "select_card_reward"
            or (c["kind"] == "shop_purchase" and c["details"].get("category") == "card")])
        return state, {o["action_id"]: o for o in offers}

    def _boss_answers(self, v: ScreenView, rejects: dict) -> dict:
        """Of the ``rejects``, those whose text answers an act-boss demand no card in the deck supplies, with that
        limitation line, by action_id.

        The role counts call a deck of single-target attacks over-supplied with damage, and the boss that is three
        monsters, or that loses only 1 HP to each hit, is lost all the same. Such a card is marked as the losing
        condition the balance rules admit instead of being advised against, and the model judges it by that fight.
        On the builds whose prompts describe that exception."""
        if not rejects or builds.active().tables not in _BOSS_ANSWER_BUILDS:
            return {}
        open_needs = boss_demands.open_text_needs(self._act_boss(v), v.facts.get("deck"))
        if not open_needs:
            return {}
        by_id = {c["action_id"]: c for c in v.candidates}
        out = {}
        for aid, offer in rejects.items():
            needs = sorted(boss_demands.text_needs((by_id.get(aid) or {}).get("details")) & set(open_needs))
            if needs:
                asks = "; ".join(f"{_BOSS_ANSWER_TEXT[n]}, which {', '.join(open_needs[n])} asks for "
                                 f"(act_boss deck_demands [{n}])" for n in needs)
                out[aid] = (f"Adds only to a role this deck already holds too many of "
                            f"(current_facts.deck_balance): {offer['name']} "
                            f"({', '.join(offer['adds_to_over_supplied'])}). It is {asks}, and no card in the deck "
                            f"supplies that. This is the uncovered losing condition the balance rules allow: one "
                            f"such card answers it, so judge it by that fight against the other offers and skipping.")
        return out

    def _hidden_candidates(self, v: ScreenView) -> dict:
        """Candidates withheld from the model on this screen: action_id -> the limitation line that says why."""
        hidden = {}
        if v.kind == "rewards" and self._skipped_card_rewards:
            cards = [c for c in v.candidates if c["kind"] == "claim_reward" and c["details"].get("type") == "card"]
            for c in cards[:self._skipped_card_rewards]:
                hidden[c["action_id"]] = ("A card reward listed on this screen is not offered: you already opened it "
                                          "here and skipped its cards.")
        held, slots = v.facts.get("potions"), v.facts.get("max_potion_slots")
        if v.kind == "rewards" and isinstance(held, list) and type(slots) is int and len(held) >= slots:
            # With every slot full the game accepts the claim and does nothing, which reads as an unresolved action.
            potions = [c for c in v.candidates if c["kind"] == "claim_reward" and c["details"].get("type") == "potion"]
            if potions:
                line = ("Not offered while every potion slot is full: "
                        + ", ".join(str(c["details"].get("potion_name") or c["details"].get("description")) for c in potions)
                        + ". To take one, first discard a held potion (discard_potion_N); the reward is then offered "
                          "again. Otherwise leave it.")
                hidden.update({c["action_id"]: line for c in potions})
        return hidden

    def _note_potion_drop(self, v: ScreenView):
        """Whether the fight just won dropped a potion, read from its first rewards screen (the drop counter)."""
        last = self.route_outcomes[-1] if self.route_outcomes else None
        run = v.facts.get("run") or {}
        if (last is None or "potion_reward" not in last or last["potion_reward"] is not None
                or last.get("result") == "defeat" or (last.get("act"), last.get("floor")) != (run.get("act"), run.get("floor"))):
            return
        items = (v.facts.get("screen_details") or {}).get("items") or []
        last["potion_reward"] = any(x.get("type") == "potion" for x in items)

    def _finish_combat(self, after: ScreenView, result: str, note: str | None = None):
        """``note`` leads the recorded notes, ahead of the HP and potion accounting, so the length cap keeps it."""
        c, self.combat = self.combat, None
        if c is None:
            return
        player = (after.facts.get("player") or {}) if after.facts else {}
        end_hp, max_hp = player.get("hp"), player.get("max_hp")
        if result == "defeat" and (end_hp is None or end_hp > 0):
            end_hp = 0
        change = None if (c.start_hp is None or end_hp is None) else end_hp - c.start_hp
        lost = None if change is None else max(0, -change)
        c.note_hp(end_hp)   # the last step: a killing blow, or healing on the way to this screen
        damage, healed = (c.damage, c.healed) if c.hp_tracked and c.last_hp is not None else (None, None)
        ordinal = self.hallway_done.get(c.act, 0) + 1
        ref = self.risk_ref if self.risk_ref and self.risk_ref["act"] == c.act else None
        cls = node_class(c.encounter_type, ordinal, ref["early_k"]) if ref else None
        if c.encounter_type == "monster" and c.act is not None:
            self.hallway_done[c.act] = ordinal
        outcome = {"encounter_type": c.encounter_type, "result": result, "act": c.act, "floor": c.floor,
                   "hp_lost": lost, "hp_lost_pct": round(lost / max_hp * 100, 1) if lost is not None and max_hp else None,
                   "hp_damage": damage, "hp_healed": healed,
                   "hp_damage_pct": round(damage / max_hp * 100, 1) if damage is not None and max_hp else None,
                   "node_class": cls, "expected_pct": (ref["classes"].get(cls) or {}).get("mean_pct") if cls else None,
                   "expected_p90_pct": (ref["classes"].get(cls) or {}).get("p90_pct") if cls else None,
                   "potion_reward": None}   # set from the rewards screen that follows (potion drop counter)
        # What the pilot did with the potions is visible only as slots that emptied during the fight.
        left = _potion_names(after.facts) if after.facts else None
        if c.potions_held is None or left is None:
            potions = "potions held before and after the fight were not both observed"
        else:
            gone = list(c.potions_held)
            for name in left:
                if name in gone:
                    gone.remove(name)
            potions = (f"potions held at the start {c.potions_held or 'none'}, no longer held after it "
                       f"{gone or 'none'}")
        item = {"id": f"combat-{c.key}", "encounter_type": c.encounter_type, "result": result,
                "hp_lost": lost, "turns": c.rounds,
                "notes": ((note + " " if note else "") +
                          f"OBSERVED: net HP change {change if change is not None else 'unknown'} measured on the "
                          f"first post-combat screen (includes end-of-combat effects); HP removed during the fight "
                          f"{damage if damage is not None else 'unknown'}, HP regained "
                          f"{healed if healed is not None else 'unknown'} (between observations, so lower bounds); "
                          f"{potions}; potions sent by this agent: {c.potions_used}.")[:500]}
        c.tally.finish(result)
        play = c.tally.summary()
        if play:
            item["play"] = play
        self.recent_outcomes.append(item)
        self.route_outcomes.append(outcome)
        self.pending_combat_finished = True
        self.stats.combats_finished += 1
        if self.rec:
            self.rec.event("combat_finished", item)
            self.rec.event("route_calibration", outcome)
        self.hooks.combat_finished(item, outcome)

    def _rest_checkpoint(self, v: ScreenView):
        """Projected vs. actual HP on arrival at a rest site the stored route plan expected here."""
        plan, run, pl = self.route_plan, v.facts.get("run") or {}, v.facts.get("player") or {}
        floor = run.get("floor")
        if (not plan or not plan.get("trajectory") or plan.get("act") != run.get("act") or floor is None
                or plan.get("floor") is None or not pl.get("max_hp") or pl.get("hp") is None
                or any(c["floor"] == floor and c["act"] == run.get("act") for c in self.rest_checkpoints)):
            return
        i = floor - plan["floor"]   # the plan was stored on the map before node 1
        steps = plan["trajectory"]
        if not 1 <= i <= len(steps) or steps[i - 1].get("type") != "rest_site":
            return
        expected = steps[i - 2].get("expected_hp_pct") if i >= 2 else plan.get("hp_pct")
        item = {"act": run.get("act"), "floor": floor, "actual_arrival_hp_pct": round(pl["hp"] / pl["max_hp"] * 100, 1),
                "projected_arrival_hp_pct": None if expected is None else round(expected, 1),
                "plan_set_at_floor": plan["floor"]}
        self.rest_checkpoints.append(item)
        if self.rec:
            self.rec.event("route_rest_checkpoint", item)

    # ---------------------------------------------------------- map memory
    def _remember_map(self, v: ScreenView):
        """Keep the act graph of the latest map screen; rooms do not show it.

        An ancient shows the same graph read-only before the act's first map screen, so the map (and the
        route planned with the ancient's choice) is known from the act's opening screen on."""
        d, run = v.facts.get("screen_details") or {}, v.facts.get("run") or {}
        if v.kind != "map":
            d = d.get("map") if isinstance(d.get("map"), dict) else {}
            known = self.map_memory
            if known and known.get("act") == run.get("act") and known.get("nodes"):
                return   # this act's map is already held; only a map screen refreshes it and its travel state
        if not d.get("nodes"):
            return
        self._settle_ancient_plan(v)
        self.map_memory = {"act": run.get("act"), "floor": run.get("floor"),
                           "nodes": [{"col": n["col"], "row": n["row"], "type": n["type"], "children": n["children"]}
                                     for n in d["nodes"]],
                           "bosses": list(d.get("bosses") or []), "chosen": None,
                           # For the interface's map drawing only; route logic does not read these.
                           "visited": [p for p in d.get("visited") or [] if p],
                           "current": d.get("current_position")}
        self._publish_route()

    def _settle_ancient_plan(self, v: ScreenView):
        """A route planned with an ancient's choice was stored before that relic existed. On the map
        screen that follows, the state the relic left becomes the plan's baseline, so the relic it
        was made for (and that relic's HP or gold cost) is not read back as a reason to re-plan."""
        plan = self.route_plan
        if v.kind != "map" or not plan or not plan.get("made_with_ancient_choice"):
            return
        del plan["made_with_ancient_choice"]
        player = v.facts.get("player") or {}
        if plan.get("act") != (v.facts.get("run") or {}).get("act"):
            return
        hp, max_hp = player.get("hp"), player.get("max_hp")
        plan.update(relics=sorted(str(r.get("id") or r.get("name")) for r in v.facts.get("relics") or []),
                    potions=[str(p.get("id") or p.get("name")) for p in v.facts.get("potions") or []],
                    gold=player.get("gold"), hp_pct=hp / max_hp * 100 if hp is not None and max_hp else None)

    def _act_boss(self, v: ScreenView) -> dict | None:
        """This act's boss as the act map shows it, with its static reference data.

        Unlike ``_route_context`` this holds on every screen of the act, the map included: the
        boss does not depend on the room. The name is an observed fact; the reference entry is
        static data for one game build and is None when the monster is not in it.
        """
        run, d = v.facts.get("run") or {}, v.facts.get("screen_details") or {}
        shown = d.get("bosses") or (d["map"].get("bosses") if isinstance(d.get("map"), dict) else None)
        if shown and run.get("act") is not None:
            self.act_bosses = {"act": run["act"], "bosses": [{"id": b.get("id"), "name": b.get("name")}
                                                             for b in shown if isinstance(b, dict)]}
        known = self.act_bosses
        if not known or known["act"] != run.get("act"):
            m = self.map_memory   # restored from the run state after a restart
            if not m or m.get("act") != run.get("act") or not m.get("bosses"):
                return None
            known = {"act": m["act"], "bosses": [{"id": b.get("id"), "name": b.get("name")} for b in m["bosses"]]}
        ref = enemy_patterns.active()
        bosses = []
        for b in known["bosses"]:
            monsters = (ref.encounter_profiles(encounter_id=b["id"], name=b["name"], ascension=run.get("ascension"))
                        if ref else None)
            bosses.append({**b, "monsters": monsters, "deck_demands": boss_demands.fight_demands(monsters, b["id"])})
        return {
            "label": "ACT BOSS, as named on this act's map (observed). monsters lists every monster of that boss "
                     "fight (a boss can be several monsters fought together; count marks repeats) as static data "
                     "for one game build with base values at this ascension, not an observation of the fight. "
                     "monsters null means the boss is not in the reference data; missing true means that one "
                     "monster is not. deck_demands say what this fight asks of the deck: the capability (need), "
                     "the kind of card that supplies it (take) and why, which is either the data a rule read or, "
                     "where it starts with \"Owner's guidance\", what the person running this agent knows about "
                     "the fight and the reference data omits. They ignore relics and potions; null means unknown, "
                     "an empty list that nothing known asks for a special deck.",
            "bosses": bosses}

    def _route_context(self, v: ScreenView) -> dict | None:
        """What the map leads to after the current room, from the last observed map.

        Only for the room the agent travelled to from that map (one floor later, same act);
        anything else is unknown and returns None. Counts are ranges over every distinct
        continuation, so they hold whichever branch is taken next.
        """
        m, run = self.map_memory, v.facts.get("run") or {}
        if (v.in_combat or v.kind == "map" or not m or not m.get("chosen") or m.get("act") != run.get("act")
                or type(m.get("floor")) is not int or run.get("floor") != m["floor"] + 1):
            return None
        here = (m["chosen"]["col"], m["chosen"]["row"])
        node = next((n for n in m["nodes"] if (n["col"], n["row"]) == here), None)
        types = {(n["col"], n["row"]): n["type"] for n in m["nodes"]}
        boss_at = {(b.get("col"), b.get("row")) for b in m["bosses"]}
        nxt = [tuple(c) for c in (node or {}).get("children") or [] if len(c) == 2 and
               (tuple(c) in types or tuple(c) in boss_at)]
        if node is None or (not nxt and not m["bosses"]):
            return None
        options = [{"col": c, "row": r, "type": "boss" if (c, r) in boss_at else types[(c, r)], "preview": True}
                   for c, r in nxt]
        routes, truncated, _ = enumerate_routes({"nodes": m["nodes"], "bosses": m["bosses"],
                                                 "next_options": options}, max_routes=400)
        paths = [[t for t, _, _ in path] for _, path in routes] or [["boss"]]   # no children: the boss is next

        def before_rest(path):
            return path[:path.index("rest_site")] if "rest_site" in path else [t for t in path if t != "boss"]

        def span(values):
            return {"min": min(values), "max": max(values)}
        elite_first = [("elite" in before_rest(p)) for p in paths]
        ctx = {
            "label": "OBSERVED MAP, as shown on the map screen before this room: which rooms follow is fact; "
                     "the stored route plan and its HP projection are your own earlier hypotheses",
            "current_room": m["chosen"]["type"],
            "act_boss": [{"id": b.get("id"), "name": b.get("name")} for b in m["bosses"]],
            "next_nodes": sorted({p[0] for p in paths}),
            "next_is_boss": all(p[0] == "boss" for p in paths),
            "ahead_over_all_continuations": {
                "distinct_routes": len(paths), "truncated": truncated,
                "rooms_before_boss": span([sum(t != "boss" for t in p) for p in paths]),
                "rest_sites_before_boss": span([p.count("rest_site") for p in paths]),
                "shops_before_boss": span([p.count("shop") for p in paths]),
                "elites_before_boss": span([p.count("elite") for p in paths]),
                "fights_before_next_rest_or_boss": span([sum(t in ("monster", "elite") for t in before_rest(p))
                                                         for p in paths]),
                "elite_before_next_rest_or_boss": ("on_every_route" if all(elite_first) else
                                                   "on_some_routes" if any(elite_first) else "on_no_route"),
                "note": "? rooms can also be fights; they are not counted as fights here."}}
        plan = self.route_plan
        if plan and plan.get("act") == run.get("act") and plan.get("trajectory"):
            coords = [tuple(c) for c in plan.get("coords") or []]
            if here in coords:
                rest = plan["trajectory"][coords.index(here) + 1:]
                ctx["stored_route_plan"] = {
                    "status": "this room is on the stored plan",
                    "remaining_rooms": [{"type": step.get("type"), "projected_hp_pct_after": step.get("expected_hp_pct")}
                                        for step in rest],
                    "projection_note": "Projected before this room from pooled players' fights; compare with your "
                                       "current HP rather than trusting it.",
                    "plan": plan.get("plan"), "change_course_if": plan.get("change_course_if")}
            else:
                ctx["stored_route_plan"] = {"status": "this room is not on the stored plan; its projections do not apply"}
        return ctx

    # ---------------------------------------------------------- strategy
    def _strategic_facts(self, v: ScreenView) -> dict:
        f = v.facts
        run, pl = f.get("run") or {}, f.get("player") or {}
        relics = None
        if f.get("relics") is not None:
            seen, items = {}, []
            for r in f["relics"]:
                rid = r.get("id") or r.get("name") or "UNKNOWN"
                seen[rid] = seen.get(rid, 0) + 1
                spent = self._counter_note(r)
                items.append({"id": rid if seen[rid] == 1 else f"{rid}#{seen[rid]}", "name": r.get("name") or rid,
                              "description": _clip((r.get("description") or "") + (f" [{spent}]" if spent else ""))
                              if spent or r.get("description") is not None else None,
                              "counter": r.get("counter")})
            relics = {"items": items}
        potions = None
        if f.get("potions") is not None:
            items = [{"slot": p["slot"], "id": p.get("id") or "UNKNOWN", "name": p.get("name") or "?",
                      "description": _clip(p.get("description"))} for p in f["potions"] if p.get("slot") is not None]
            slots = f.get("max_potion_slots")
            potions = {"slots": slots if slots is not None and slots >= len(items) and
                       all(i["slot"] < slots for i in items) else None, "items": items}
        deck = None  # only the mod-supplied permanent deck; never rebuilt from combat piles
        if isinstance(f.get("deck"), list):
            seen, cards = {}, []
            for c in f["deck"]:
                key = str(c.get("id") or "UNKNOWN")[:70] + ("+" if c.get("upgraded") else "")
                seen[key] = seen.get(key, 0) + 1
                cards.append({"id": key if seen[key] == 1 else f"{key}#{seen[key]}",
                              "name": _clip(c.get("name") or key, 120), "count": c["count"],
                              "upgraded": c.get("upgraded"),
                              "cost": c["cost"][:8] if isinstance(c.get("cost"), str) else None,
                              "type": _clip(c.get("type"), 80), "description": _clip(c.get("description"))})
            deck = {"cards": cards[:200]}
        opps = None
        if not v.in_combat:
            items = []
            for c in v.candidates:
                kind = _OPP_KIND.get(c["kind"])
                if c["kind"] == "claim_reward":
                    kind = _REWARD_KIND.get(c["details"].get("type"), "other")
                elif c["kind"] == "shop_purchase":
                    kind = "card_removal" if c["details"].get("category") == "card_removal" else "shop_item"
                if kind:
                    items.append({"id": f"{v.kind}:{c['action_id']}", "kind": kind, "description": _clip(c["description"]),
                                  "details": _clip(json.dumps(c["details"], ensure_ascii=False, sort_keys=True))})
            ahead = self._route_context(v)
            if ahead:   # not a choice on this screen: the observed map beyond this room, boss included
                bosses = ", ".join(str(b.get("name") or b.get("id")) for b in ahead["act_boss"]) or "unknown"
                items = items[:39] + [{
                    "id": "map_after_this_room", "kind": "route",
                    "description": _clip(f"Observed map after this room: next {', '.join(ahead['next_nodes'])}; "
                                         f"act boss {bosses}."),
                    "details": _clip(json.dumps({k: ahead[k] for k in ("next_is_boss", "ahead_over_all_continuations")},
                                                ensure_ascii=False, sort_keys=True))}]
            boss = self._act_boss(v)   # not a choice either: who ends the act, on every screen including the map
            extra = []   # one entry per monster of each boss fight, so each fits the bounded details field
            for i, b in enumerate((boss or {}).get("bosses") or []):
                key, name = f"act_boss:{b['id'] or b['name'] or i}", b["name"] or b["id"]
                members = b["monsters"] or [None]
                for j, m in enumerate(members):
                    several = len(members) > 1
                    who = ("" if m is None or not several else
                           f" Monster {j + 1} of {len(members)} in that fight, fought together: "
                           f"{m.get('name')}" + (f" x{m['count']}" if m.get("count") else "") + ".")
                    extra.append({
                        "id": (f"{key}:{j + 1}" if several else key)[:80], "kind": "encounter",
                        "description": _clip(f"Act boss {name} (not a choice on this screen), as named on this "
                                             f"act's map.{who}"),
                        "details": _clip("No reference data for it: its monsters and moves are unknown." if m is None
                                         else "Static reference data, base values at this ascension: "
                                         + enemy_patterns.profile_text(m))})
                if b.get("deck_demands") is not None:   # first, so the cap below never drops it
                    extra.insert(i, {
                        "id": f"{key}:deck"[:80], "kind": "encounter",
                        "description": _clip(f"What act boss {name} asks of the deck built during this act "
                                             "(not a choice on this screen)."),
                        "details": _clip(boss_demands.demand_text(b.get("deck_demands")))})
            extra = extra[:8]
            state = deck_balance.balance(f.get("deck"), run.get("act"), run.get("character"), relics=f.get("relics"),
                                         mode=modes.of_run(run))
            if state:   # not a choice either: what the deck holds too little and too much of
                extra.insert(0, {"id": "deck_balance", "kind": "other",
                                 "description": "Balance of the current deck over damage, Block and the scaling of "
                                                "each (not a choice on this screen).",
                                 "details": _clip(deck_balance.summary_text(state))})
            if builds.active().tables in _CONVERSION_BUILDS and isinstance(f.get("deck"), list):
                extra.insert(1 if state else 0, {
                    "id": "deck_conversions", "kind": "other",
                    "description": "What the deck makes (Strength, Dexterity, Focus, Shivs, Exhaust, Poison, Doom, "
                                   "Vulnerable, Forge) and what turns it into damage or Block (not a choice on this "
                                   "screen).",
                    "details": _clip(conversions.summary_text(conversions.deck_conversions(f["deck"])))})
            graded = expert_grades.deck_text(run.get("character"), f.get("deck")) if expert_grades.active() else None
            if graded:   # general strength of what the deck holds, for removals and upgrades; not a choice either
                extra.insert(len([e for e in extra if e["id"] in ("deck_balance", "deck_conversions")]), {
                    "id": "expert_grades", "kind": "other",
                    "description": "The best players' tier-list grades of the cards in the deck (not a "
                                   "choice on this screen).",
                    "details": _clip(graded)})
            if f.get("dread"):   # a Dread run: the act's Dominion and what its bosses gain; first, so the cap keeps them
                extra[0:0] = [{**item, "description": _clip(item["description"]), "details": _clip(item["details"])}
                              for item in dread_rules.planner_items(f["dread"])]
            items = items[:40 - len(extra)] + extra
            opps = {"items": items[:40]}
        glossary = f.get("keyword_glossary")
        return {
            # Bounded: the snapshot has a size limit and the planner needs definitions, not prose.
            **({"glossary": {"items": [{"term": _clip(k, 120), "definition": _clip(d, 240)}
                                       for k, d in list(glossary.items())[:40]]}} if glossary else {}),
            "run": {"character": run.get("character"), "difficulty": run.get("difficulty"), "act": run.get("act"),
                    "floor": run.get("floor"), "encounter_type": v.state_type},
            "resources": {"hp": pl.get("hp"), "max_hp": pl.get("max_hp"), "gold": pl.get("gold"),
                          "max_energy": pl.get("max_energy"),
                          "last_observed_max_energy": (self.energy_observation or {}).get("max_energy")},
            "deck": deck,
            "relics": relics, "potions": potions, "opportunities": opps,
            "recent_outcomes": {"items": list(self.recent_outcomes)},
        }

    def _refresh_due(self, v: ScreenView) -> dict | None:
        """What a refresh of the plan on this screen is built from, or None when none is due. Changes nothing."""
        if self.planner is None:
            return None
        if (v.in_combat or self._fight_overlay(v)) and self.strat_revision > 0:
            return None  # ordinary card plays never trigger a refresh; refresh after the combat ends
        details = v.facts.get("screen_details") or {}
        can_wait = (v.kind in ("rewards", "card_reward", "card_select", "treasure", "rest_site")
                    # an ancient opens the act and plans its route; any other event is one bounded choice
                    or (v.kind == "event" and details.get("is_ancient") is not True)
                    # a map with one way on decides no route (at most how to use the fire it leads to)
                    or (v.kind == "map" and sum(c["kind"] == "choose_map_node" for c in v.candidates) == 1))
        if (self.planner.assessment is not None and self.strat_facts is not None and can_wait
                and (v.facts.get("run") or {}).get("character") == self.strat_facts["run"]["character"]
                and (v.facts.get("run") or {}).get("act") == self.strat_facts["run"]["act"]):
            # Fold the fight outcome, reward claims and drafted/changed cards into
            # one refresh at the next strategic choice. Preserve the old facts and
            # pending outcome so the refresh still sees every accumulated change.
            return None
        facts = self._strategic_facts(v)
        place = (facts["run"]["act"], facts["run"]["floor"])
        if (self.strat_revision > 0 and not self.pending_combat_finished and self.strat_facts is not None
                and self.planner.assessment is not None and place == self.strat_place and None not in place
                and facts["deck"] == self.strat_facts["deck"]):
            # One plan per floor while the deck is unchanged: the plan made before this floor's
            # choice (an ancient's relic above all) already weighed it, and the frame shows the result.
            return None
        route_key = ((facts["run"]["act"], facts["run"]["floor"],
                      tuple((c["details"].get("col"), c["details"].get("row"))
                            for c in v.candidates if c["kind"] == "choose_map_node"))
                     if v.kind == "map" and sum(c["kind"] == "choose_map_node" for c in v.candidates) > 1 else None)
        if self.strat_revision > 0 and not self.pending_combat_finished:
            old = self.strat_facts
            relics = lambda f: [(r["id"], r["description"]) for r in (f.get("relics") or {}).get("items", [])]
            meaningful = ((facts["deck"] is not None and facts["deck"] != old["deck"])
                          or (facts["relics"] is not None and relics(facts) != relics(old))
                          or facts["run"]["character"] != old["run"]["character"]
                          or facts["run"]["act"] != old["run"]["act"]
                          or facts["resources"]["max_hp"] != old["resources"]["max_hp"]
                          or (facts["resources"]["max_energy"] is not None and
                              facts["resources"]["max_energy"] != old["resources"]["max_energy"])
                          or (route_key is not None and route_key != self.strat_route_key))
            if not meaningful:
                return None
        reasons = _change_reasons(self.strat_facts, facts, initial=self.strat_revision == 0,
                                  combat_finished=self.pending_combat_finished)
        return {"facts": facts, "place": place, "route_key": route_key, "reasons": reasons}

    def _plan_with_decision(self, v: ScreenView, due: dict) -> bool:
        """Whether the decision on this screen also rewrites the plan, in place of a planner call before it.

        Only a map with a real choice: that screen's frame holds everything the planner reads and the route
        evidence it does not, and it is where three refreshes in four happened. The plan must already exist
        for this character and act (the run's first plan, a new act's and a shop's stay with the planner),
        and after a reply that brought no usable plan the planner writes the next one."""
        old = self.strat_facts
        run = due["facts"]["run"]
        return (self.plan_with_decision and not self._plan_reply_failed and due["route_key"] is not None
                and self.planner.assessment is not None and old is not None
                and run["character"] == old["run"]["character"] and run["act"] == old["run"]["act"])

    def _plan_snapshot(self, due: dict) -> StrategicSnapshot | None:
        """The next revision's snapshot of the facts a refresh is due for; None (recorded) when they are invalid."""
        self.strat_revision += 1
        try:
            return StrategicSnapshot(run_id=self.run_id, revision=self.strat_revision, data_source=self.facts_source,
                                     facts=due["facts"], change_reasons=due["reasons"])
        except ValueError as e:
            self.stats.strategic_failures += 1
            if self.rec:
                self.rec.error("strategic_snapshot_invalid", {"error": str(e)[:300]})
            self.last_planner_result = None
            self.strat_facts, self.pending_combat_finished = due["facts"], False
            return None

    def _maybe_refresh_strategy(self, v: ScreenView):
        """Refresh the plan with a planner call when this screen is due one."""
        due = self._refresh_due(v)
        if due is not None:
            self._refresh_strategy(due)

    def _refresh_strategy(self, due: dict):
        """One planner call for the facts a refresh is due for."""
        snap = self._plan_snapshot(due)
        if snap is None:
            return
        self.hooks.step("strategy", f"Refreshing the strategic assessment (revision {snap.revision})",
                        reasons=list(due["reasons"]))
        result = self.planner.update(snap)
        self.last_progress = self.clock()   # model latency is not a game stall
        if result.status == "updated":
            self._plan_reply_failed = False
        self._plan_refreshed(snap, result, due, call=_last_call(self.policy.model),
                             attempts=self.planner.last_attempts if result.model_called else [])

    def _adopt_plan(self, snap: StrategicSnapshot, due: dict, plan_update, seq: int):
        """Hand the plan a map decision wrote to the planner, as the refresh that decision replaced."""
        result = self.planner.adopt(snap, plan_update)
        if result.status == "updated":
            self.stats.strategic_updates_with_decision += 1
        else:
            self._plan_reply_failed = True   # the planner writes the next one: a plan must not go stale unseen
        self._plan_refreshed(snap, result, due, source="map_decision", decision_seq=seq, call=None, attempts=[])

    def _plan_refreshed(self, snap: StrategicSnapshot, result, due: dict, **record):
        reasons = list(due["reasons"])
        self.hooks.strategy(result, reasons)
        self.last_planner_result = result
        self.strat_facts, self.pending_combat_finished = due["facts"], False
        self.strat_place = due["place"]
        if due["route_key"] is not None:
            self.strat_route_key = due["route_key"]
        if result.model_called:
            self.stats.strategic_updates += 1
        if result.status == "failed":
            self.stats.strategic_failures += 1
        if self.rec:
            self.rec.record("strategic_update", revision=snap.revision, snapshot_id=snap.snapshot_id,
                            change_reasons=reasons, status=result.status, model_called=result.model_called,
                            diagnostic=result.diagnostic,
                            assessment=result.assessment.to_dict() if result.assessment else None,
                            applies_to_current_facts=result.applies_to_current_facts, **record)

    def _assessment_due(self, snap: StrategicSnapshot) -> dict:
        """The plan as the frame of a decision that rewrites it shows it: the previous one, due for its update."""
        a = self.planner.assessment
        return {"status": "update_due_in_this_reply", "label": "REVISABLE MODEL JUDGMENT - NOT FACT",
                "based_on_revision": a.input_revision, "snapshot_id": a.snapshot_id, "content": a.content,
                "update": {"revision": snap.revision, "change_reasons": list(snap.change_reasons),
                           "facts_changed_since": a.facts_hash != snap.facts_hash},
                "note": "No planner ran before this decision. Reconsider this plan against the current facts and "
                        "return the revised plan as plan_update with your choice."}

    def _assessment_for_frame(self, v: ScreenView) -> dict | None:
        if self.planner is None:
            return {"status": "planner_disabled"}
        a = self.planner.assessment
        pr = self.last_planner_result
        if a is None:
            return {"status": "assessment_unavailable",
                    "diagnostic": (pr.diagnostic if pr else "no strategic update attempted yet")}
        base = {"label": "REVISABLE MODEL JUDGMENT - NOT FACT", "based_on_revision": a.input_revision,
                "snapshot_id": a.snapshot_id, "content": a.content}
        if pr is not None and pr.current_assessment is a:
            if v.in_combat:
                status = "current_in_combat_not_refreshed"
            elif self._strategic_facts(v) == self.strat_facts:
                status = "current"
            else:
                status = "reused_between_refreshes"
                base["note"] = ("Full refresh deferred until the next route, shop or act-opening choice. Current facts, "
                                "recent fight outcomes and candidates override old deck, relics, HP, gold, potions "
                                "and opportunities; assess newly revealed offers directly and revise the plan if needed.")
        else:
            status = "historical"
            base["note"] = ("The latest strategic update failed or facts changed; this assessment is from an older "
                            "revision and may not match current facts.")
        return {"status": status, **base}

    # ---------------------------------------------------------- one decision
    def _frame(self, v: ScreenView, plan: tuple | None = None) -> DecisionFrame:
        """``plan``: (snapshot, what it is due for) when this decision's reply also rewrites the run's plan."""
        cands = [c for c in v.candidates if (v.fingerprint, c["action_id"]) not in self.stats.blocked
                 and not any((v.fingerprint, aid) in self.stats.blocked
                             for aid in v.bindings[c["action_id"]].get("steps", []))]
        blocked = [c["action_id"] for c in v.candidates if (v.fingerprint, c["action_id"]) in self.stats.blocked]
        lims = list(v.limitations)
        if blocked:
            lims.append(f"Not offered because the game rejected them in this exact state: {blocked}")
        hidden = self._hidden_candidates(v)
        if hidden:
            cands = [c for c in cands if c["action_id"] not in hidden
                     and not any(aid in hidden for aid in v.bindings[c["action_id"]].get("steps", []))]
            lims.extend(sorted(set(hidden.values())))
        lims.extend(self._balance_advice(v))
        lims.extend(self._shop_advice(v))
        if not v.in_combat:     # a relic offered here that forbids drawing during the turn, against the deck's draw cards
            for cand in v.candidates:
                offered = deck_balance.draw_block([cand.get("details") or {}])
                note = offered and deck_balance.draw_block_text(offered, v.facts.get("deck"), False)
                if note:
                    lims.append(note)
            if modes.is_dread(v.facts.get("run")):     # the owner's rule: relics a Dread run does not take
                for cand in cands:
                    banned = dread_rules.untakable_relic(cand.get("details"))
                    if banned:
                        lims.append(f"NOT TO BE TAKEN IN DREAD, {banned[0]} ({cand['action_id']}): the owner's rule "
                                    f"for Dread runs, because {banned[1]}. Prefer almost any other option on this "
                                    "screen to it, a weaker relic, a skip or the plainest choice included, whatever "
                                    "its grade, its take rate or what it gives; take it only when every other "
                                    "option here would end the run.")
        cap = CAPABILITIES.get(v.kind, {})
        overlay = self._fight_overlay(v)
        boss = None if v.in_combat or overlay else self._act_boss(v)
        support = None
        if self.expert_stats is not None:
            started = self.clock()
            self.hooks.step("evidence", f"Collecting expert evidence for the {v.kind} screen")
            support = self.expert_stats.for_view(
                v, route_state={"plan": self.route_plan, "outcomes": self.route_outcomes}, act_boss=boss)
            self.last_progress += self.clock() - started  # evidence latency is not a game stall
            self._note_support(v, support)
            self.hooks.evidence(v.kind, support)
            if hidden and isinstance(support, dict) and isinstance(support.get("options"), list):
                support = {**support, "options": [o for o in support["options"]
                                                  if not isinstance(o, dict) or o.get("action_id") not in hidden]}
        support = self._with_boss_rehearsal(v, support, boss)
        facts = v.facts
        notes = {str(r.get("id")): self._counter_note(r) for r in facts.get("relics") or []}
        if any(notes.values()):
            facts = {**facts, "relics": [{**r, "counter_note": notes[str(r.get("id"))]}
                                         if notes.get(str(r.get("id"))) else r for r in facts["relics"]]}
        if self.treasures_opened and not v.in_combat and not overlay:
            facts = {**facts, "run_progress": {"treasure_chests_opened_this_run": self.treasures_opened}}
        if self.pending_combat_finished or plan:
            facts = {**facts, "recent_combat_outcomes": {
                "label": "Observed fight results since the plan may have last been refreshed.",
                "items": list(self.recent_outcomes)}}
        if plan:
            # What the planner reads beside the choices of the screen: the deck's balance, what the act boss
            # asks of the deck and the boss's reference data, as the same entries its rules name by id.
            entries = [o for o in (plan[1]["facts"]["opportunities"] or {}).get("items", [])
                       if not o["id"].startswith(f"{v.kind}:")]
            facts = {**facts, "plan_reference": {
                "label": "Reference entries for the plan update; none of them is a choice on this screen.",
                "items": entries}}
        if self.energy_observation is not None:
            facts = {**facts, "energy_observation": {**self.energy_observation,
                     "note": "Last observed maximum, not current energy or guaranteed future capacity. "
                             "Current max_energy remains unknown when null; later effects can change capacity."}}
        ahead = self._route_context(v)
        if ahead:
            facts = {**facts, "route_context": ahead}
        mechanics = _card_zone_constraints(v)
        if mechanics:
            support = {**(support or {}), "card_zone_constraints": mechanics}
        if v.kind == "shop":
            if self.shop_entry is None or self.shop_entry["encounter_key"] != v.encounter_key:
                self.shop_entry = {"encounter_key": v.encounter_key,
                                   "gold": (v.facts.get("player") or {}).get("gold")}
            support = {**(support or {}), "shop_budget": _shop_packages(v, self.shop_entry["gold"], hidden)}
        if v.kind == "map":
            spending = _spending_outlook(v, support)
            if spending:
                support = {**(support or {}), "spending": spending}
        if boss:   # every screen between fights, the map included
            facts = {**facts, "act_boss": boss}
        if v.kind in _DECK_CHOICE_KINDS and not v.in_combat and not overlay:
            run = v.facts.get("run") or {}
            state = deck_balance.balance(v.facts.get("deck"), run.get("act"), run.get("character"),
                                         relics=v.facts.get("relics"), mode=modes.of_run(run))
            if state:   # the deck as it stands, then what each card offered here would do to it
                facts = {**facts, "deck_balance": state}
                offered = deck_balance.offer_effects(state, [
                    (c["action_id"], c["details"]) for c in cands
                    if c["kind"] == "select_card_reward"
                    or (c["kind"] == "shop_purchase" and c["details"].get("category") == "card")])
                if offered:
                    facts = {**facts, "deck_balance_offers": offered}
            card_offers = [(c["action_id"], c["details"]) for c in cands if c["kind"] == "select_card_reward"
                           or (c["kind"] == "shop_purchase" and c["details"].get("category") == "card")]
            if builds.active().tables in _CONVERSION_BUILDS:
                rows = conversions.deck_conversions(v.facts.get("deck"))
                if rows is not None:   # what the deck makes and what turns it into damage or Block; facts, not limits
                    facts = {**facts, "deck_conversions": {
                        "label": "WHAT THE DECK MAKES AND WHAT CONVERTS IT, by rules over card text (copies counted, "
                                 "relics ignored). A fact for judgment, not a limit.",
                        "deck": rows, "offers": conversions.offer_conversions(rows, card_offers)}}
                odds = engine_access.access(self._plan_engine(), v.facts.get("deck"), v.facts.get("relics"), card_offers)
                if odds:
                    facts = {**facts, "engine_access": odds}
            if card_strength.active() and v.kind in ("card_reward", "shop", "card_select"):
                # How good each card is by itself: the balance above only says which role it fills. On a card
                # grid (a card an event adds, a removal, a transform, an upgrade) the same grades are shown.
                grid = v.kind == "card_select"
                strength = card_strength.offers(
                    [(c["action_id"], c["details"]) for c in cands if c["kind"] == "select_card"] if grid else card_offers,
                    run.get("character"), v.facts.get("deck"), grid=grid)
                if strength:
                    facts = {**facts, "card_strength": strength}
            if budget.active() and v.kind in ("card_reward", "shop"):
                # Whether this position can afford a card that waits for its enabler: checked here, not left to the model.
                facts = {**facts, "payoff_bet": budget.bet_window(state, run, v.facts.get("player"), ahead)}
        if budget.active() and v.kind in ("map", "rest_site") and not v.in_combat and not overlay:
            costs = budget.hp_costs(v.facts.get("deck"), v.facts.get("relics"))
            if costs:   # HP the deck pays on purpose comes back only at rest sites: part of rest and route choices
                facts = {**facts, "hp_costs": costs}
            shield = budget.absorber(v.facts.get("relics"), v.facts.get("player"))
            if shield:  # a relic that takes hits and is refilled only at a rest site: a third price beside rest and smith
                facts = {**facts, "damage_absorber": shield}
        if overlay:
            lims.append("This picker opened during a fight that is still in progress: choose with the enemy intent, "
                        "your HP, Block and energy in mind (facts.combat_context).")
            if "combat_context" not in facts and self.last_combat_facts:
                facts = {**facts, "combat_context": {
                    "label": "LAST OBSERVED COMBAT STATE BEFORE THIS PICKER OPENED; the fight is still on",
                    **self.last_combat_facts}}
        if (v.in_combat or overlay) and self.incoming_changes:
            facts = {**facts, "observed_incoming_changes": {
                "label": "OBSERVED IN THIS ENCOUNTER: displayed incoming damage before and after your own actions",
                "items": self.incoming_changes[-12:]}}
        return DecisionFrame(
            run_id=self.run_id, run_id_source=self.run_id_source, objective=self.objective,
            screen={"kind": v.kind, "state_type": v.state_type,
                    "encounter_key": self.encounter_key if overlay else v.encounter_key,
                    **({"during_combat": True} if overlay else {}),
                    **({"plan_update": True} if plan else {}),   # the reply carries the revised plan as well
                    # Who plays the fights: the prompt prices potions and per-play costs for that pilot.
                    **({"combat_pilot": SOLVER_PILOT} if self.autobattle is not None and not overlay else {}),
                    "capability": {"status": cap.get("status"), "live_validated": False, "mod_revision": MOD_REVISION}},
            observation_fingerprint=v.fingerprint, facts_source=self.facts_source, facts=facts,
            candidates=cands, bindings={c["action_id"]: v.bindings[c["action_id"]] for c in cands},
            limitations=lims, assessment=self._assessment_due(plan[0]) if plan else self._assessment_for_frame(v),
            previous_turn_intent=self.turn_intent, history=self.history, decision_support=support)

    def _plan_engine(self) -> dict | None:
        """standing_plan.engine of the current strategic assessment, when it names one."""
        a = self.planner.assessment if self.planner is not None else None
        engine = ((a.content or {}).get("standing_plan") or {}).get("engine") if a is not None else None
        return engine if isinstance(engine, dict) and engine.get("pieces") else None

    def _with_boss_rehearsal(self, v: ScreenView, support, boss):
        """``support`` with the practice fights against this act's boss (``evidence.boss_rehearsal``) on the
        screens that change the deck or plan around it. A result is kept per deck, so most screens cost nothing."""
        if self.boss_rehearsal is None or not boss or v.in_combat or v.kind not in _REHEARSAL_KINDS:
            return support
        started = self.clock()
        self.hooks.step("evidence", "Practice fights against the act boss")
        try:
            practice = self.boss_rehearsal.for_facts(v.facts, boss)
        except Exception as exc:    # advisory evidence never stops a run
            practice = {"status": "unavailable", "reason": f"internal_error:{type(exc).__name__}"}
        self.last_progress += self.clock() - started   # evidence latency is not a game stall
        if self.rec:
            self.rec.event("boss_rehearsal", {"screen": v.kind, "seconds": round(self.clock() - started, 2),
                                              "result": practice})
        if isinstance(support, dict):
            return {**support, "boss_rehearsal": practice}
        return {"tool": "boss_rehearsal", "schema_version": 1, "status": practice.get("status"),
                "boss_rehearsal": practice}

    def _note_support(self, v: ScreenView, support):
        """Keep what later bookkeeping needs from the evidence: class losses and coverage counters."""
        if not isinstance(support, dict):
            return
        risk = support.get("hp_risk")
        if v.kind == "map" and isinstance(risk, dict) and isinstance(risk.get("classes"), dict):
            self.risk_ref = {"act": (v.facts.get("run") or {}).get("act"), "early_k": risk.get("early_hallway_fights"),
                             "classes": {k: {"mean_pct": c.get("mean_pct"), "p90_pct": c.get("p90_pct")}
                                         for k, c in risk["classes"].items()}}
        cov = support.get("evidence_coverage")
        seen = (v.encounter_key, v.kind)
        if isinstance(cov, dict) and seen not in self._coverage_seen:   # once per screen visit, not per re-render
            self._coverage_seen.add(seen)
            total = self.coverage.setdefault(v.kind, {"screens": 0})
            total["screens"] += 1
            for k, val in cov.items():
                if isinstance(val, dict):
                    bucket = total.setdefault(k, {})
                    for rung, n in val.items():
                        bucket[rung] = bucket.get(rung, 0) + n
                elif k != "min_samples" and type(val) is int:
                    total[k] = total.get(k, 0) + val

    def _step(self):
        v = self._wait_ready()
        if self._restore_pending:
            self._restore_pending = False
            self._load_state(v)
        self._track_encounter(v)
        if v.kind == "map" or (v.kind == "event" and not v.in_combat
                               and isinstance((v.facts.get("screen_details") or {}).get("map"), dict)):
            self._remember_map(v)   # an ancient shows the act map read-only, before the first map screen
        if self._parasol_settling(v):
            return      # the Merchant's stock was handed over while waiting: read the screen it left
        self._decide(v)

    def _parasol_settling(self, v: ScreenView) -> bool:
        """Wait out Lord's Parasol at a shop that still shows its stock. True when the stock was taken (or the
        screen moved on) while waiting: the visit's one decision is then the removal's picker, not a purchase plan
        made from stock that is about to be handed over. False when there is nothing to wait for, or nothing
        happened within ``PARASOL_WAIT_S``; the model is then asked about the shop as it stands."""
        if v.kind != "shop" or self._parasol_waited == v.encounter_key:
            return False
        if not any(isinstance(r, dict) and r.get("id") == PARASOL_RELIC for r in v.facts.get("relics") or []):
            return False

        def stocked(view) -> bool:      # potions stay behind when the belt is full
            items = (view.facts.get("screen_details") or {}).get("items") or []
            return any(i.get("is_stocked") and i.get("category") != "potion" for i in items)

        if not stocked(v):
            self._shop_decided = v.encounter_key    # already handed over: nothing here is left to plan
            return False
        self._parasol_waited = v.encounter_key
        started = self.clock()
        deadline = started + PARASOL_WAIT_S
        self.hooks.step("waiting", "Lord's Parasol is handing over the Merchant's stock")
        taken = False
        while not taken and self.clock() < deadline:
            self.sleep(self.lim.poll_interval_s)
            now = self._observe_tolerant("wait_ready", deadline)
            taken = now is not None and (now.kind != "shop" or not stocked(now))
        if taken:
            self._shop_decided = v.encounter_key    # nothing was left to plan: the picker is this visit's decision
            self.last_progress = self.clock()
        if self.rec:
            self.rec.event("parasol_wait", {"taken": taken, "waited_s": round(self.clock() - started, 1)})
        self.log(f"shop: Lord's Parasol {'took the stock' if taken else 'did not act'} "
                 f"after {self.clock() - started:.1f}s")
        return taken

    def _decide(self, v: ScreenView) -> bool | None:
        """One decision on a ready screen. True when a single action was sent and resolved."""
        # Forced progress needs neither strategy, decision support nor a model call.
        # Classify before rejection filtering so a rejected alternative cannot
        # turn a real choice into an automatic click.
        cand = automatic_action(v)
        # The grid needed more cards until the toggle this agent just sent; that toggle completed the
        # selection the model chose. Asking again can only undo it or select one card too many, which
        # leaves a grid whose Confirm does nothing (observed live on a single-card enchant grid).
        completed = cand is None and self._selection_complete == v.fingerprint
        self._selection_complete = None
        if completed:
            cand = next((c for c in v.candidates if c["kind"] == "confirm_selection"), None)
        # The card to upgrade was chosen together with Smith; the grid that Smith opens is not a new decision.
        smith = self._smith_target(v)
        if cand is None:
            cand = smith
        # So was the card the shop's removal takes out, and leaving the shop after it: one reply covers the visit.
        shop_step = self._shop_removal_step(v) if cand is None else None
        if cand is None:
            cand = shop_step
        # The visit was decided and nothing can be bought now: leave. Only a potion discard is otherwise offered.
        shop_done = None
        if cand is None and v.kind == "shop" and (
                self._shop_leave_after == v.encounter_key or self._shop_decided == v.encounter_key
                and not any(c["kind"] in ("shop_purchase", "throw_potion") for c in v.candidates)):
            shop_done = cand = next((c for c in v.candidates if c["kind"] == "proceed"
                                     and (v.fingerprint, c["action_id"]) not in self.stats.blocked), None)
        # Reward collection is not a judgment. A card reward is, whatever the balance says of its cards.
        routine = None
        if cand is None and self.reward_routine:
            found = self._reward_routine(v)
            if found and (v.fingerprint, found[0]["action_id"]) not in self.stats.blocked:
                routine, cand = ("reward_routine", found[1]), found[0]
        if cand is not None:
            aid = cand["action_id"]
            if (v.fingerprint, aid) in self.stats.blocked:
                raise _Stop(STOP_REPEATED_REJECTIONS, "forced progress action was rejected in this state", v)
            source = (routine[0] if routine else "smith_plan" if cand is smith else
                      "shop_plan" if cand is shop_step or cand is shop_done else
                      "single_map_destination" if v.kind == "map" else "forced_progress")
            reason = (routine[1] if routine else "Chosen together with the decision to smith." if cand is smith
                      else "Chosen with the shop plan that bought the card removal." if cand is shop_step
                      else "Leaving was all that was left of this shop's plan." if cand is shop_done
                      and self._shop_leave_after == v.encounter_key
                      else "Nothing is left to buy after this shop's decision." if cand is shop_done
                      else "Only one map destination is available." if v.kind == "map"
                      else "Confirm the selected cards." if v.kind == "card_select" and
                      v.facts["screen_details"].get("preview_showing")
                      else "The card just selected completed the selection; confirm it." if completed
                      else "Only one progress action is available.")
            ch = Choice(frame_id="", action_id=aid, reason=reason, turn_intent="")
            binding = v.bindings[aid]
            self.seq += 1
            self.stats.decisions += 1
            if self.rec:
                self.rec.record("automatic_decision", seq=self.seq, decision_source=source,
                                facts_source=self.facts_source, observation_fingerprint=v.fingerprint,
                                candidate=cand, binding=binding, reason=ch.reason)
            # What the log and the UI call the step. Opening a card reward is named as that: the mod's own text
            # for it, "Add a card to your deck.", next to "no model call" read as a card passed over (owner,
            # 2026-12-10), when the card is chosen by the model on the screen this step opens.
            shown = ("Open the card reward" if cand["kind"] == "claim_reward"
                     and (cand.get("details") or {}).get("type") == "card" else cand["description"])
            self.log(f"[{self.seq}] {v.kind}: {shown} - {ch.reason} (automatic step, no model call)")
            self.hooks.decision(self.seq, v.kind, shown, ch.reason, "", source)
            return self._execute_action(self.seq, cand, ch, binding, v)
        # The plan is refreshed before the decision by a planner call, or by the decision itself on a map
        # with a real choice: one model call there instead of two that read the same position.
        due = self._refresh_due(v)
        merged = due is not None and self._plan_with_decision(v, due)
        if due is not None and not merged:
            self._refresh_strategy(due)
        if self._gate("pre_decide", v):
            return None   # paused after the strategy call: the screen may have changed, so observe again
        snap = self._plan_snapshot(due) if merged else None
        frame = self._frame(v, plan=(snap, due) if snap is not None else None)
        if not frame.candidates:
            raise _Stop(STOP_NO_ACTIONS if not v.candidates else STOP_REPEATED_REJECTIONS,
                        f"ready {v.kind} screen offers no actions", v)

        self.seq += 1
        seq = self.seq
        self.hooks.step("deciding", f"The model is {'updating the plan and ' if snap is not None else ''}choosing "
                                    f"on the {v.kind} screen", seq=seq, options=len(frame.candidates))
        result = self.policy.choose(frame, tools=self.whatif) if self.whatif else self.policy.choose(frame)
        self.last_progress = self.clock()
        if v.kind == "shop":
            self._shop_decided = v.encounter_key
        self.stats.decisions += 1
        self.stats.provider_retries += result.provider_retries
        self.stats.tool_calls += result.tool_calls
        self.stats.model_retries += max(0, len(result.attempts) - 1 - result.provider_retries - result.tool_calls)
        if self.rec:
            self.rec.record("llm_decision", seq=seq, provenance=self._provenance_label(),
                            decision_source=result.source,
                            policy={"name": self.policy.name, "version": self.policy.version},
                            prompt_version=self.policy.prompt_version, model=model_identity(self.policy.model),
                            frame=frame.to_record(),
                            choice=None if not result.ok else {"action_id": result.choice.action_id,
                                                               "reason": result.choice.reason,
                                                               "turn_intent": result.choice.turn_intent,
                                                               "route_plan": result.choice.route_plan,
                                                               "shop_plan": result.choice.shop_plan,
                                                               "rest_option": result.choice.rest_option,
                                                               "smith_card": result.choice.smith_card,
                                                               **({"remove_card": result.choice.remove_card}
                                                                  if result.choice.remove_card else {}),
                                                               **({"plan_update": result.choice.plan_update}
                                                                  if snap is not None else {})},
                            attempts=result.attempts, error_kind=result.error_kind, diagnostic=result.diagnostic,
                            history_dropped=result.history_dropped, support_trim=result.support_trim,
                            provider_retries=result.provider_retries, tool_calls=result.tool_calls,
                            prompt_modules=result.prompt_modules)
        if not result.ok and self.hooks.stop_requested():
            raise _Stop(STOP_INTERRUPTED, "stopped from the interface", v)
        if not result.ok:
            reason = {"input_too_large": STOP_INPUT_TOO_LARGE, "invalid_output": STOP_INVALID_MODEL_OUTPUT}.get(
                result.error_kind, STOP_MODEL_FAILED)
            if result.error_kind == "provider" and (result.diagnostic or "").startswith("budget_exhausted"):
                reason = STOP_MODEL_BUDGET
            raise _Stop(reason, result.diagnostic or "", v)

        ch = result.choice
        if snap is not None:
            self._adopt_plan(snap, due, ch.plan_update, seq)
        cand = frame.candidate(ch.action_id)
        binding = frame.bindings[ch.action_id]
        self.turn_intent = ch.turn_intent or None
        previous_plan, stale_before = self.route_plan, self.stats.stale
        if ch.route_plan is not None:   # a map screen, or an ancient that planned the act with its choice
            self.route_plan = _stored_route_plan(ch.route_plan, frame, v, len(self.route_outcomes))
            self._publish_route()
        self.log(f"[{seq}] {v.kind}: {cand['description']} - {ch.reason}")
        self.hooks.decision(seq, v.kind, cand["description"], ch.reason, ch.turn_intent or "", result.source)

        try:
            if v.kind == "map" and is_rest_destination(cand) and ch.rest_option is not None:
                return self._execute_rest_plan(seq, cand, ch, binding, v)
            elif v.kind == "shop" and ch.shop_plan is not None:
                self._execute_shop_plan(seq, ch, frame, v)
            elif cand["kind"] == "reward_batch":
                self._execute_reward_batch(seq, ch, binding, v)
            else:
                return self._execute_action(seq, cand, ch, binding, v)
        finally:
            if ch.route_plan is not None and self.stats.stale > stale_before:
                # The choice was made for a screen that had already changed and was never sent:
                # its route is not the one being travelled, so the plan before it stands.
                self.route_plan = previous_plan
                self._publish_route()

    def _smith_target(self, v: ScreenView) -> dict | None:
        """The upgrade grid's card that was named with the decision to smith, or None.

        The plan holds only for the grid that Smith opens at the same fire. It is spent on the first
        screen that is not that fire, so a grid without the named card (not upgradable, already
        upgraded) is decided by the model among the legal targets, as any other grid."""
        plan = self._smith_plan
        if plan is None:
            return None
        same_room = v.encounter_key == plan["encounter_key"]
        if same_room and v.kind == "rest_site":
            return None   # Smith is sent but its grid is not open yet
        self._smith_plan = None
        details = v.facts.get("screen_details") or {}
        if (not same_room or v.kind != "card_select" or details.get("screen_type") != "upgrade"
                or details.get("preview_showing") or v.facts.get("combat_context")):
            return None
        offered = [c for c in v.candidates if c["kind"] == "select_card" and names_card(plan["card"], c["details"])
                   and (v.fingerprint, c["action_id"]) not in self.stats.blocked]
        offered.sort(key=lambda c: c["details"].get("is_upgraded") is True)   # a copy still to upgrade first
        if self.rec:
            self.rec.event("smith_plan_step", {"card": plan["card"], "offered": len(offered),
                                               "action_id": offered[0]["action_id"] if offered else None})
        if not offered:
            self.log(f"card_select: the fire does not offer {plan['card']} for an upgrade; choosing among its targets")
            return None
        return offered[0]

    def _shop_removal_step(self, v: ScreenView) -> dict | None:
        """The next step of a shop plan that bought the card removal, or None: the picker's card that the plan
        named, then leaving the shop when the plan ended with it.

        Like the smith's card, the plan holds only for the picker the purchase opens in the same room, and for the
        shop that follows it. A picker without the named card (or a plan that named none) is decided by the model
        among its cards; the shop is left after it without another call."""
        plan = self._shop_removal
        if plan is None:
            return None
        same_room = v.encounter_key == plan["encounter_key"]
        details = v.facts.get("screen_details") or {}
        if same_room and v.kind == "card_select" and not v.facts.get("combat_context"):
            if plan["picked"] or details.get("preview_showing"):
                return None     # the pick is sent; its confirmation is forced progress
            if not plan["card"]:
                plan["picked"] = True       # no card was named: the model picks here, and the shop is still left
                return None
            offered = [c for c in v.candidates if c["kind"] == "select_card" and names_card(plan["card"], c["details"])
                       and (v.fingerprint, c["action_id"]) not in self.stats.blocked]
            offered.sort(key=lambda c: c["details"].get("is_upgraded") is True)     # the plain copy first
            removes = "remove" in str(details.get("prompt") or "").lower()
            if self.rec:
                self.rec.event("shop_removal_step", {"card": plan["card"], "offered": len(offered), "prompt": details.get("prompt"),
                                                     "action_id": offered[0]["action_id"] if offered and removes else None})
            if not removes:
                self._shop_removal = None
                return None
            if not offered:
                plan["picked"] = True       # the model picks among the cards offered; the shop is still left
                self.log(f"card_select: the removal does not offer {plan['card']}; choosing among its cards")
                return None
            plan["picked"] = True
            return offered[0]
        self._shop_removal = None
        if same_room and v.kind == "shop" and plan["picked"] and plan["leave"]:
            return next((c for c in v.candidates if c["kind"] == "proceed"
                         and (v.fingerprint, c["action_id"]) not in self.stats.blocked), None)
        return None

    def _execute_rest_plan(self, seq, cand, ch, binding, view):
        """Travel and select the already-decided campfire option with fresh bindings."""
        if not self._execute_action(seq, cand, ch, binding, view):
            return
        current = self.last_view
        before, after = view.facts.get("run") or {}, current.facts.get("run") or {}
        # Room-entry hooks can change resources; never apply the old decision to those facts.
        def resources(v):
            player = v.facts.get("player") or {}
            return ({k: player.get(k) for k in ("hp", "max_hp", "gold")},
                    *(v.facts.get(k) for k in ("deck", "relics", "potions", "max_potion_slots")))

        if (current.kind != "rest_site" or not current.ready
                or before.get("act") != after.get("act")
                or type(before.get("floor")) is not int
                or after.get("floor") != before["floor"] + 1
                or resources(current) != resources(view)):
            self._outcome(seq, "rest_plan_stopped_state_changed", None, current,
                          "campfire arrival or player facts changed unexpectedly; reconsider at the current screen")
            return
        matches = [c for c in current.candidates if c["kind"] == "choose_rest_option"
                   and c["details"].get("id") == ch.rest_option]
        if len(matches) != 1 or (current.fingerprint, matches[0]["action_id"]) in self.stats.blocked:
            self._outcome(seq, "rest_plan_stopped_unavailable", None, current,
                          f"planned campfire option {ch.rest_option} is unavailable; reconsider at the campfire")
            return
        step = matches[0]
        self._track_encounter(current)
        if self.rec:
            self.rec.event("rest_plan_step", {"seq": seq, "option_id": ch.rest_option,
                                              "action_id": step["action_id"],
                                              "binding": current.bindings[step["action_id"]]})
        self.log(f"[{seq}] rest_site: {step['description']} - Already chosen on the map. (automatic step, no model call)")
        return self._execute_action(seq, step, replace(ch, action_id=step["action_id"]),
                                    current.bindings[step["action_id"]], current)

    def _execute_shop_plan(self, seq, ch, frame, view):
        """Execute one model's ordered basket, observing and validating every purchase."""
        def signature(item):
            # Sold entries can lose their model/description after the purchase resolves.
            keys = ("index", "category", "is_stocked") if item.get("is_stocked") is False else item
            return {k: item[k] for k in keys if k != "can_afford"}

        def stock(v):
            return [signature(item) for item in v.facts["screen_details"]["items"]]

        expected_stock = stock(view)
        expected_gold = (view.facts.get("player") or {}).get("gold")
        current = view
        bought: set[int] = set()        # slots this plan bought from
        refilled: set[int] = set()      # ... that the Merchant filled again

        def as_expected(v) -> bool:
            # The Courier (game text: the Merchant no longer runs out of stock) puts a new item into a slot as
            # soon as its item is sold. Seen live 2026-12-08 (traces/20261208T034303Z-72617d, floors 21, 31 and
            # 36): the refill was in the first state after the purchase, and the plan stopped on it as an
            # unexpected stock change, so the visit took a model call per purchase. The rest of the plan is about
            # other slots: a refill of a slot bought from is accepted, any other change is not.
            now = stock(v)
            if len(now) != len(expected_stock):
                return False
            for i, (item, was) in enumerate(zip(now, expected_stock)):
                if (item != was and was["index"] in bought and item.get("index") == was["index"]
                        and item.get("is_stocked") is True):
                    expected_stock[i] = item
                    refilled.add(was["index"])
            return now == expected_stock

        def refill_in_reach(v, gold_left) -> bool:
            # One follow-up a visit (the user's limit, 2026-12-08). Without it every purchase of the follow-up
            # brought another refill and another call: four calls at one shop with 800 gold, the third of them
            # buying a card that had been on sale, and passed over, from the start.
            if self._shop_refill_shown == view.encounter_key:
                return False
            found = type(gold_left) is int and any(
                item.get("index") in refilled and item.get("is_stocked") is True
                and type(item.get("price")) is int and item["price"] <= gold_left
                for item in v.facts["screen_details"]["items"])
            if found:
                self._shop_refill_shown = view.encounter_key
            return found
        for number, aid in enumerate(ch.shop_plan, 1):
            gold = (current.facts.get("player") or {}).get("gold")
            if type(gold) is int and type(expected_gold) is int and gold > expected_gold:
                # A relic paid out on the purchase (Lucky Fysh gives gold for each card added): the rest of the
                # plan is as affordable as it was. Only less gold than expected stops it.
                expected_gold = gold
            if (current.kind != "shop" and current.encounter_key == view.encounter_key and number > 1
                    and all(frame.candidate(rest)["kind"] != "shop_purchase" for rest in ch.shop_plan[number - 1:])):
                # A purchase opened a screen of its own (Dolly's Mirror: "Select 1 card to Copy"; seen live
                # 2026-12-08, traces/20261208T082753Z-d6a9b8 floor 36, where the shop then cost a second call
                # that only left). That screen is decided on its own; the shop is left after it, as planned.
                self._shop_leave_after = view.encounter_key
            if (current.kind != "shop" or current.encounter_key != view.encounter_key
                    or not current.ready or not as_expected(current)
                    or gold != expected_gold):
                self._outcome(seq, "shop_plan_stopped_state_changed", None, current,
                              "shop, prices, stock or gold changed unexpectedly; unexecuted actions abandoned")
                return
            step = next((c for c in current.candidates if c["action_id"] == aid), None)
            if (step is None or step != frame.candidate(aid)
                    or (current.fingerprint, aid) in self.stats.blocked
                    or current.bindings.get(aid) != frame.bindings[aid]):
                self._outcome(seq, "shop_plan_stopped_unavailable", None, current,
                              "next planned shop action changed or is unavailable; unexecuted actions abandoned")
                return
            if step["kind"] != "shop_purchase" and refill_in_reach(current, gold):
                # Nothing of the plan is left but leaving, and the refill is stock the model has not seen and
                # can pay for: it is shown the shop once more.
                self._outcome(seq, "shop_plan_stopped_restocked", None, current,
                              "the Merchant refilled a slot this plan bought from with an item the gold left can "
                              "pay for; the shop is shown again before it is left")
                return
            if self.rec:
                self.rec.event("shop_plan_step", {"seq": seq, "step": number, "action_id": aid,
                                                  "binding": current.bindings[aid]})
            if not self._execute_action(seq, step, replace(ch, action_id=aid, shop_plan=None),
                                        current.bindings[aid], current):
                return
            if step["kind"] == "shop_purchase" and step["details"].get("category") == "card_removal":
                # Its picker is open. The card named with the plan answers it, and leaving follows from the shop
                # (``_shop_removal_step``); without a named card the picker asks the model, and the shop is left
                # after it all the same.
                left = gold - step["details"]["price"] if type(gold) is int else None
                self._shop_removal = {"card": ch.remove_card, "encounter_key": self.last_view.encounter_key,
                                      "picked": False, "leave": "proceed" in ch.shop_plan[number:]
                                      and not refill_in_reach(current, left)}
                return
            if step["kind"] == "shop_purchase":
                details = step["details"]
                bought.add(details["index"])
                for i, item in enumerate(expected_stock):
                    if item["index"] == details["index"]:
                        expected_stock[i] = signature({**item, "is_stocked": False})
                if type(expected_gold) is int:
                    expected_gold -= details["price"]
            current = self.last_view

    def _execute_reward_batch(self, seq, ch, binding, view):
        """One model choice, with individually observed and validated game actions.

        Only gold may precede the last step. Match the remaining ordered rewards
        without their shifting UI indices, then bind each step to its current index.
        Any unexpected change or uncertain delivery abandons the remaining steps.
        """
        remaining = list(view.facts["screen_details"]["items"])
        steps = {c["action_id"]: c for c in view.candidates}
        current = view

        def signatures(items):
            return [{k: val for k, val in x.items() if k != "index"} for x in items]

        for number, aid in enumerate(binding["steps"], 1):
            original = steps[aid]
            items = (current.facts.get("screen_details") or {}).get("items", [])
            if (current.kind != "rewards" or current.encounter_key != view.encounter_key
                    or signatures(items) != signatures(remaining)):
                self._outcome(seq, "batch_stopped_state_changed", None, current,
                              "remaining rewards changed unexpectedly; unexecuted steps abandoned")
                return
            if original["kind"] == "claim_reward":
                position = remaining.index(original["details"])
                current_id = f"reward_{items[position]['index']}"
            else:
                position, current_id = None, aid
            step = next((c for c in current.candidates if c["action_id"] == current_id), None)
            if step is None or (current.fingerprint, current_id) in self.stats.blocked:
                self._outcome(seq, "batch_stopped_unavailable", None, current,
                              "next reward action is unavailable; unexecuted steps abandoned")
                return
            if self.rec:
                self.rec.event("reward_batch_step", {"seq": seq, "batch_action_id": ch.action_id,
                                                     "step": number, "action_id": current_id,
                                                     "binding": current.bindings[current_id]})
            # Each step has its own outcome/history entry under the batch decision's seq.
            if not self._execute_action(seq, step, replace(ch, action_id=current_id),
                                        current.bindings[current_id], current):
                return
            if position is not None:
                remaining.pop(position)
            current = self.last_view

    def _execute_action(self, seq, cand, ch, binding, v) -> bool | None:
        self._gate("pre_send", v)   # paused before sending: the validation below catches a changed screen
        self.hooks.step("sending", cand["description"], seq=seq)
        # Fresh validation: same screen state and the same binding must still exist.
        try:
            fresh = self._observe("validate")
        except GameClientError as e:
            self._outcome(seq, "not_sent_validation_read_failed", None, None, str(e))
            raise _Stop(STOP_GAME_UNAVAILABLE, str(e), v)
        if fresh.fingerprint != v.fingerprint or fresh.bindings.get(ch.action_id) != binding:
            self.stats.stale += 1
            self._outcome(seq, "stale_not_sent", None, fresh, "screen changed after the decision")
            self._remember(seq, cand, ch, "stale_not_sent", fresh)
            self._save_state()
            return
        max_actions = self.lim.max_run_actions if self.scope == "run" else self.lim.max_actions
        if max_actions is not None and self.stats.actions_sent >= max_actions:
            self._outcome(seq, "not_sent_action_limit", None, fresh, "action limit reached before sending")
            raise _Stop(STOP_MAX_ACTIONS, f"reached {max_actions} actions", fresh)

        t0 = self.clock()
        while True:
            self.stats.actions_sent += 1
            try:
                resp = self.client.post_action(binding["payload"])
            except GameUnavailable as e:
                self._outcome(seq, "not_delivered", None, None, str(e))
                raise _Stop(STOP_GAME_UNAVAILABLE, str(e), fresh)
            except AmbiguousActionError as e:
                return self._ambiguous(seq, cand, ch, binding, fresh, e, t0)
            except KeyboardInterrupt:
                self._outcome(seq, "interrupted_during_send", None, None, "Ctrl+C while the request was in flight")
                raise
            if (resp.accepted or not _ROOM_NOT_OPEN.search(resp.error or "")
                    or self.clock() - t0 >= self.lim.play_resolution_timeout_s):
                break
            # The game refused because the room is still opening although its state already lists the
            # option. A refusal executes nothing, so the same action is sent again once the unchanged
            # screen is confirmed; this is not the ambiguous case, which is never resent.
            self.stats.room_not_open_retries += 1
            if self.rec:
                self.rec.event("action_retry_room_not_open", {"seq": seq, "action_id": ch.action_id,
                                                               "error": (resp.error or "")[:200],
                                                               "waited_s": round(self.clock() - t0, 3)})
            self.sleep(self.lim.poll_interval_s)
            try:
                again = self._observe("validate")
            except GameClientError as e:
                self._outcome(seq, "rejected", resp.to_record(), None, resp.error or "", t0=t0)
                raise _Stop(STOP_GAME_UNAVAILABLE, str(e), fresh)
            if again.fingerprint != fresh.fingerprint or again.bindings.get(ch.action_id) != binding:
                self.stats.stale += 1
                self._outcome(seq, "stale_not_sent", resp.to_record(), again,
                              "screen changed while waiting for the room to open")
                self._remember(seq, cand, ch, "stale_not_sent", again)
                self._save_state()
                return

        if not resp.accepted:
            self.stats.rejections += 1
            self.stats.consecutive_rejections += 1
            self.stats.blocked.add((fresh.fingerprint, ch.action_id))
            self._outcome(seq, "rejected", resp.to_record(), None, resp.error or "", t0=t0)
            self._remember(seq, cand, ch, f"rejected by game: {resp.error}", None)
            if (self.stats.consecutive_rejections >= self.lim.max_consecutive_rejections
                    or self.stats.rejections >= self.lim.max_total_rejections):
                raise _Stop(STOP_REPEATED_REJECTIONS, f"last: {resp.error}", fresh)
            return
        self.stats.consecutive_rejections = 0
        post, verdict = self._wait_resolution(fresh, binding["resolution"], travel=cand["kind"] == "choose_map_node")
        self._outcome(seq, verdict, resp.to_record(), post, "", t0=t0)
        if verdict in ("no_visible_change", "timeout_after_change"):
            raise _Stop(STOP_UNRESOLVED_ACTION, f"{ch.action_id} accepted but did not resolve ({verdict})", post)
        self._after_resolved(seq, cand, ch, binding, fresh, post, verdict)
        self._save_state()
        return True

    def _after_resolved(self, seq, cand, ch, binding, pre, post, verdict):
        self.stats.actions_resolved += 1
        if cand["kind"] == "select_card" and pre.kind == post.kind == "card_select":
            before, after = pre.facts["screen_details"], post.facts["screen_details"]
            if (before.get("can_confirm") is False and after.get("can_confirm") is True
                    and not after.get("preview_showing")):
                self._selection_complete = post.fingerprint   # the next decision on this exact grid is Confirm
        if cand["kind"] == "use_potion" and self.combat:
            self.combat.potions_used += 1
        if cand["kind"] == "skip_card_reward" and post.kind == "rewards" and not self._fight_overlay(pre):
            self._skipped_card_rewards += 1
        if cand["kind"] == "choose_rest_option" and cand["details"].get("id") == SMITH and ch.smith_card:
            self._smith_plan = {"card": ch.smith_card, "encounter_key": post.encounter_key}
        if cand["kind"] == "choose_map_node" and self.map_memory is not None:
            d = cand["details"]
            self.map_memory["chosen"] = {"col": d.get("col"), "row": d.get("row"), "type": map_type(d.get("type"))}
            self._publish_route()
        self._remember(seq, cand, ch, verdict, post, pre=pre)
        res = binding["resolution"]
        if res.startswith("shop:") and post.kind == "shop" and pre.shop_stock and post.shop_stock:
            idx = int(res.split(":")[1])
            changed = {i for (i, s), (_, s2) in zip(pre.shop_stock, post.shop_stock) if s != s2}
            if changed and idx not in changed:
                raise _Stop(STOP_INDEX_MISMATCH, f"bought index {idx} but items {sorted(changed)} changed stock", post)

    def _ambiguous(self, seq, cand, ch, binding, pre, err, t0):
        self.stats.ambiguous += 1
        if self.rec:
            self.rec.error("ambiguous_action_response", {"seq": seq, "error": str(err)[:300]})
        post, verdict = self._wait_resolution(pre, binding["resolution"], travel=cand["kind"] == "choose_map_node")
        if post.fingerprint != pre.fingerprint:
            self._outcome(seq, "ambiguous_inferred_executed", {"error": str(err)[:300]}, post, verdict, t0=t0)
            if verdict == "timeout_after_change":
                raise _Stop(STOP_UNRESOLVED_ACTION, "state changed but never settled after an ambiguous response", post)
            self._after_resolved(seq, cand, ch, binding, pre, post, "ambiguous_inferred_executed")
            return
        self._outcome(seq, "ambiguous_unresolved", {"error": str(err)[:300]}, post,
                      "no visible change; request may still be pending", t0=t0)
        raise _Stop(STOP_AMBIGUOUS_UNRESOLVED, "request outcome unknown and no visible change; not resending", post)

    def _wait_resolution(self, pre: ScreenView, resolution: str, *, travel: bool = False) -> tuple[ScreenView, str]:
        """``travel``: the action moved to a map node. While the move plays, the game still shows the
        map of the floor being left, ready and without the chosen node; that is not the next screen."""
        timeout = (self.lim.end_turn_resolution_timeout_s if resolution == "end_turn"
                   else self.lim.play_resolution_timeout_s)
        deadline = self.clock() + timeout
        changed, stable, prev, last = False, 0, None, pre
        leaving = (lambda v: travel and pre.kind == "map" and v.kind == "map"
                   and v.facts.get("run") == pre.facts.get("run"))
        while True:
            v = self._observe_tolerant("resolve", deadline)
            if v is not None:
                last = v
                if v.fingerprint != pre.fingerprint:
                    changed = True
                if changed:
                    stable = stable + 1 if v.fingerprint == prev else 1
                    prev = v.fingerprint
                    done = v.ready or v.terminal or v.unsupported or v.kind == "combat_ended"
                    if resolution == "end_turn" and v.kind == "combat" and v.ready:
                        done = (pre.combat_round is None or v.combat_round is None
                                or v.combat_round > pre.combat_round)
                    if stable >= self.lim.settle_polls and done and not leaving(v):
                        return v, "resolved"
            if self.clock() >= deadline:
                if not changed and resolution == "toggle":
                    return last, "accepted_unobservable"  # API does not expose grid selection state
                if changed and leaving(last) and last.ready:
                    return last, "resolved"   # still that map after the full wait: decide on it, as before
                return last, "timeout_after_change" if changed else "no_visible_change"
            self.sleep(self.lim.poll_interval_s)

    def _remember(self, seq, cand, ch, verdict, post: ScreenView | None, pre: ScreenView | None = None):
        entry = {"seq": seq, "action_id": ch.action_id, "kind": cand["kind"], "description": cand["description"],
                 "your_reason": ch.reason, "confirmed_result": verdict}
        if post is not None:
            p = post.facts.get("player") or {}
            entry["observed_after"] = {"screen": post.kind, "hp": p.get("hp"), "block": p.get("block"),
                                       "energy": p.get("energy"), "gold": p.get("gold"), "round": post.combat_round}
        # Did this action move the displayed enemy intent? Only within one round (a new round has a new intent).
        if (pre is not None and post is not None and pre.in_combat and post.in_combat
                and cand["kind"] != "end_turn" and pre.combat_round == post.combat_round):
            before = (pre.facts.get("turn_outlook") or {}).get("incoming_damage_total")
            after = (post.facts.get("turn_outlook") or {}).get("incoming_damage_total")
            if before is not None and after is not None:
                entry["incoming_damage"] = {"before": before, "after": after}
                if before != after:
                    self.incoming_changes.append({"round": post.combat_round, "action": cand["description"][:120],
                                                  "incoming_before": before, "incoming_after": after})
                    self.incoming_changes = self.incoming_changes[-12:]
        self.history = (self.history + [entry])[-8:]

    def _outcome(self, seq, verdict, response, post, detail, t0=None):
        if self.rec:
            self.rec.outcome(seq, verdict=verdict, response=response,
                             timing={"since_send_s": None if t0 is None else round(self.clock() - t0, 4)},
                             observation_after=None if post is None else
                             {"kind": post.kind, "fingerprint": post.fingerprint, "facts": post.facts},
                             detail=detail)

    # ---------------------------------------------------------- same-run resume
    def _state(self) -> dict:
        v = self.last_view
        run = (v.facts.get("run") or {}) if v is not None and v.facts else {}
        c = self.combat
        return {"version": STATE_VERSION, "run_id": self.run_id, "character": run.get("character"),
                "act": run.get("act"), "floor": run.get("floor"),
                "route_plan": self.route_plan, "route_outcomes": self.route_outcomes,
                "recent_outcomes": list(self.recent_outcomes), "encounter_key": self.encounter_key,
                "history": self.history, "turn_intent": self.turn_intent,
                "incoming_changes": self.incoming_changes, "hallway_done": self.hallway_done,
                "risk_ref": self.risk_ref, "rest_checkpoints": self.rest_checkpoints,
                "coverage": self.coverage, "coverage_seen": sorted(list(k) for k in self._coverage_seen),
                "last_combat_facts": self.last_combat_facts,
                "energy_observation": self.energy_observation, "shop_entry": self.shop_entry,
                "map_memory": self.map_memory,
                "skipped_card_rewards": self._skipped_card_rewards, "relic_counters": self._relic_counters,
                "treasures_opened": self.treasures_opened,
                "combat": None if c is None else {"key": c.key, "encounter_type": c.encounter_type,
                                                  "start_hp": c.start_hp, "rounds": c.rounds,
                                                  "potions_used": c.potions_used, "act": c.act, "floor": c.floor,
                                                  "last_hp": c.last_hp, "damage": c.damage, "healed": c.healed,
                                                  "hp_tracked": c.hp_tracked, "potions_held": c.potions_held}}

    def _save_state(self):
        if self.state_path is None or self.run_id_source == "session_scoped":
            return
        try:
            os.makedirs(os.path.dirname(self.state_path) or ".", exist_ok=True)
            tmp = f"{self.state_path}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._state(), fh, ensure_ascii=False)
            os.replace(tmp, self.state_path)
        except (OSError, TypeError, ValueError) as e:
            if self.rec:
                self.rec.error("run_state_save_failed", {"error": str(e)[:300]})

    def _load_state(self, v: ScreenView):
        """Restore route and encounter memory when the saved file is verifiably the same run, earlier or here."""
        if self.run_id_source == "session_scoped":
            return
        try:
            with open(self.state_path, encoding="utf-8") as fh:
                st = json.load(fh)
        except (OSError, ValueError):
            return
        run = v.facts.get("run") or {}
        here, saved = (run.get("act"), run.get("floor")), (st.get("act"), st.get("floor"))
        why = None
        if not isinstance(st, dict) or st.get("version") != STATE_VERSION or st.get("run_id") != self.run_id:
            why = "different_run_or_version"
        elif st.get("character") != run.get("character"):
            why = "different_character"
        elif None in here or None in saved or here < saved:
            why = "saved_state_is_ahead_of_the_game_or_position_unknown"
        if why:
            if self.rec:
                self.rec.event("run_state_not_restored", {"reason": why, "saved": saved, "observed": here})
            return
        self.route_plan = st.get("route_plan")
        # A fresh API observation takes precedence over persisted energy information.
        if self.energy_observation is None:
            self.energy_observation = st.get("energy_observation")
        self.shop_entry = st.get("shop_entry")
        if self.map_memory is None:   # a map screen seen in this session is newer than the file
            self.map_memory = st.get("map_memory")
        self.route_outcomes = list(st.get("route_outcomes") or [])
        self.recent_outcomes.extend(st.get("recent_outcomes") or [])
        self.hallway_done = {int(k): n for k, n in (st.get("hallway_done") or {}).items() if str(k).isdigit()}
        self.risk_ref = st.get("risk_ref")
        self.rest_checkpoints = list(st.get("rest_checkpoints") or [])
        self.coverage = st.get("coverage") or {}
        self._coverage_seen = {tuple(k) for k in st.get("coverage_seen") or []}
        self._relic_counters = {**{str(k): n for k, n in (st.get("relic_counters") or {}).items() if type(n) is int},
                                **self._relic_counters}
        self.treasures_opened = max(self.treasures_opened, st.get("treasures_opened") or 0)
        same_place = here == saved
        c = st.get("combat")
        # Encounter memory only continues inside the very same room.
        if same_place and st.get("encounter_key") in (v.encounter_key, (c or {}).get("key")):
            self.encounter_key = st["encounter_key"]
            self._skipped_card_rewards = st.get("skipped_card_rewards") or 0
            self.history = list(st.get("history") or [])[-8:]
            self.turn_intent = st.get("turn_intent")
            self.incoming_changes = list(st.get("incoming_changes") or [])
            self.last_combat_facts = st.get("last_combat_facts")
            if c and (v.in_combat and c["key"] == v.encounter_key or v.kind in COMBAT_OVERLAY_KINDS):
                self.combat = _Combat(c["key"], c.get("encounter_type"), c.get("start_hp"), c.get("rounds"),
                                      c.get("potions_used") or 0, c.get("act"), c.get("floor"),
                                      last_hp=c.get("last_hp"), damage=c.get("damage") or 0,
                                      healed=c.get("healed") or 0,
                                      hp_tracked=c.get("hp_tracked") is True and c.get("last_hp") is not None,
                                      potions_held=c.get("potions_held"), tally=FightTally(partial=True))
                self.combat.note_hp((v.facts.get("player") or {}).get("hp"))   # what happened while unobserved
                self.seen_combat = True
        elif c:  # the fight that was open when the session stopped ended while nobody was watching
            self.route_outcomes.append({"encounter_type": c.get("encounter_type"), "result": "unobserved",
                                        "act": c.get("act"), "floor": c.get("floor"), "hp_lost": None,
                                        "hp_lost_pct": None, "hp_damage": None, "hp_healed": None,
                                        "hp_damage_pct": None, "node_class": None, "expected_pct": None,
                                        "expected_p90_pct": None})
            if c.get("encounter_type") == "monster" and c.get("act") is not None:
                self.hallway_done[c["act"]] = self.hallway_done.get(c["act"], 0) + 1
        self.resumed_from = {"act": saved[0], "floor": saved[1], "same_room": same_place,
                             "route_plan_restored": self.route_plan is not None,
                             "combat_restored": self.combat is not None}
        if self.rec:
            self.rec.event("run_state_restored", self.resumed_from)
        self.log(f"resumed run state saved at act {saved[0]} floor {saved[1]}"
                 f"{' (route plan restored)' if self.route_plan else ''}")
        self._publish_route()

    def _provenance_label(self) -> str:
        if self.policy.scripted:
            return "synthetic_scripted_model"
        return "llm_generated_synthetic_input" if self.facts_source == "synthetic" else "llm_generated"

    # ---------------------------------------------------------- public
    def run(self) -> dict:
        max_actions = self.lim.max_run_actions if self.scope == "run" else self.lim.max_actions
        stop, detail, final = None, "", None
        try:
            if self.scope == "combat":
                first = self._observe("initial")
                if not first.in_combat:
                    raise _Stop(STOP_NOT_IN_COMBAT, f"screen {first.kind}", first)
            while True:
                if max_actions is not None and self.stats.actions_sent >= max_actions:
                    raise _Stop(STOP_MAX_ACTIONS, f"reached {max_actions} actions", self.last_view)
                self._gate("step_start")
                self._check_global()
                self._step()
                if self.scope == "step":
                    raise _Stop(STOP_STEP_DONE, "", self.last_view)
        except _Stop as s:
            stop, detail, final = s.reason, s.detail, s.view or self.last_view
        except KeyboardInterrupt:
            stop, detail, final = STOP_INTERRUPTED, "Ctrl+C", self.last_view
        finally:
            if self.autobattle is not None:
                try:
                    self.autobattle.control("off")
                except GameClientError as exc:
                    stop = STOP_AUTOBATTLE_FAILED
                    detail = f"{detail}; could not turn {self._ab_label} off: {exc}".lstrip("; ")
        self._save_state()
        return self.summary(stop, detail, final)

    def _evaluation(self) -> dict:
        """Run-quality measures: dispatch reliability, combat bookkeeping, route calibration, evidence coverage."""
        s = self.stats
        by_class = {}
        for o in self.route_outcomes:
            # HP removed during the fight is what the pooled expectation measures; older records only have the net.
            realized = o.get("hp_damage_pct") if o.get("hp_damage_pct") is not None else o.get("hp_lost_pct")
            if realized is None or not o.get("node_class"):
                continue
            row = by_class.setdefault(o["node_class"], {"fights": 0, "realized_pct": 0.0, "expected_pct": 0.0,
                                                        "worse_than_p90": 0, "net_only_fights": 0})
            row["fights"] += 1
            row["net_only_fights"] += o.get("hp_damage_pct") is None
            row["realized_pct"] = round(row["realized_pct"] + realized, 1)
            row["expected_pct"] = round(row["expected_pct"] + (o.get("expected_pct") or 0), 1)
            row["worse_than_p90"] += o.get("expected_p90_pct") is not None and realized > o["expected_p90_pct"]
        coverage = {}
        for kind, c in self.coverage.items():
            n = c.get("options") or 0
            coverage[kind] = {**c, "identifier_match_pct": _per_100(c.get("identifier_matched", 0), n),
                              "qualifying_any_rung_pct": _per_100(c.get("qualifying_any_rung", 0), n),
                              "qualifying_nearby_floor_pct": _per_100(c.get("qualifying_nearby_floor", 0), n),
                              "qualifying_deck_matched_pct": _per_100(c.get("qualifying_deck_matched", 0), n),
                              "history_rate_quoted_pct": _per_100(c.get("history_rate_quoted", 0), n)}
        open_now = int(self.combat is not None)
        return {
            "dispatch_per_100_decisions": {"stale": _per_100(s.stale, s.decisions),
                                           "rejected": _per_100(s.rejections, s.decisions),
                                           "ambiguous": _per_100(s.ambiguous, s.decisions),
                                           "model_corrective_retries": _per_100(s.model_retries, s.decisions)},
            "combat_bookkeeping": {"combats_started_this_session": s.combats_started,
                                   "combats_finished_this_session": s.combats_finished, "combat_still_open": bool(open_now),
                                   "consistent": s.combats_finished + open_now - int(bool(
                                       self.resumed_from and self.resumed_from["combat_restored"])) == s.combats_started},
            "route_calibration": {"scope": "whole run when resumed from saved state, else this session",
                                  "agent_loss_scale": agent_loss_scale(self.route_outcomes), "by_class": by_class,
                                  "rest_checkpoints": self.rest_checkpoints},
            "evidence_coverage": coverage,
            "resumed_from": self.resumed_from,
        }

    def summary(self, stop, detail, final) -> dict:
        s = self.stats
        budget = getattr(self.policy.model, "budget", None)
        timing = self.policy.progress.summary()
        if self.planner is not None and self.planner.progress is not self.policy.progress:
            # The CLI shares one progress tracker; injected callers may use two.
            strategy_timing = self.planner.progress.summary()
            timing["by_purpose"].update(strategy_timing["by_purpose"])
            timing["retry_backoff_s"] = round(timing["retry_backoff_s"] + strategy_timing["retry_backoff_s"], 3)
        return {
            "stop_reason": stop, "detail": detail[:500],
            "final_screen": final.kind if final else None,
            "final_player_hp": (final.facts.get("player") or {}).get("hp") if final and final.facts else None,
            "decisions": s.decisions, "actions_sent": s.actions_sent, "actions_resolved": s.actions_resolved,
            "rejections": s.rejections, "room_not_open_retries": s.room_not_open_retries,
            "stale_decisions": s.stale, "ambiguous_responses": s.ambiguous,
            "model_corrective_retries": s.model_retries, "model_provider_retries": s.provider_retries,
            "what_if_tool_calls": s.tool_calls,
            "strategic_model_updates": s.strategic_updates,
            "strategic_updates_with_decision": s.strategic_updates_with_decision,
            "strategic_failures": s.strategic_failures, "combats_finished": s.combats_finished,
            "evaluation": self._evaluation(),
            "autobattle_combats": s.autobattle_combats,
            "recent_outcomes": list(self.recent_outcomes),
            "model_usage": budget.summary() if budget is not None else None,
            "model_timing": timing,
            "elapsed_s": round(self.clock() - self.session_start, 2),
            "run_id": self.run_id, "run_id_source": self.run_id_source,
        }


def _per_100(n, base):
    return round(n / base * 100, 2) if base else None


def _potion_names(facts) -> list | None:
    """Names of the potions held, or None when the facts do not list potions."""
    potions = (facts or {}).get("potions")
    if not isinstance(potions, list):
        return None
    return [str(p.get("name") or p.get("id") or "?") for p in potions if isinstance(p, dict)]


def _clip(s, n=1000):
    if s is None:
        return None
    s = str(s)
    return s if len(s) <= n else s[: n - 15] + " …[truncated]"


def _last_call(model):
    lc = getattr(model, "last_call", None)
    return lc.to_dict() if hasattr(lc, "to_dict") else None

def _card_zone_constraints(view: ScreenView) -> dict | None:
    """Only explicit standalone Exhaust text establishes self-exhaust here."""
    cards = list(view.facts.get("deck") or [])
    for candidate in view.candidates:
        d = candidate.get("details") or {}
        if d.get("card_name"):
            cards.append({"name": d["card_name"], "description": d.get("card_description")})
        elif d.get("name") and d.get("description"):
            cards.append(d)
    exhausting = sorted({c["name"] for c in cards if c.get("name") and
                         re.search(r"(?:^|[.!?]\s*)Exhaust\s*(?:[.!](?:\s|$)|$)", c.get("description") or "")})
    retrieval = sorted({c["name"] for c in cards if c.get("name") and
                        re.search(r"from (?:your |the )?Discard Pile", c.get("description") or "", re.I)})
    if not exhausting and not retrieval:
        return None
    return {"source": "explicit visible card descriptions; partial text checks, not a combat simulation",
            "self_exhausting_after_play": exhausting, "retrieves_from_discard": retrieval,
            "constraint": "A self-exhausting card goes to exhaust after play; discard-only retrieval cannot "
                          "recover it afterward. Exhausting another card does not imply self-exhaust. "
                          "Unlisted interactions remain unknown; inspect their text."}


def _spending_outlook(view: ScreenView, support) -> dict | None:
    """Gold in hand and empty potion slots against the shops each offered route passes.

    The route projections count HP only: a path through a shop loses the gold it is expected to
    spend there and gains nothing for what the gold buys. This states that side in plain numbers."""
    player = view.facts.get("player") or {}
    gold, slots, held = player.get("gold"), view.facts.get("max_potion_slots"), view.facts.get("potions")
    if type(gold) is not int:
        return None
    support = support if isinstance(support, dict) else {}
    paths = [p for p in (support.get("paths") or {}).get("candidates") or [] if isinstance(p, dict)]
    spend = ((support.get("hp_risk") or {}).get("shop_spend") or {}).get("mean")
    by_opening = {}
    for p in paths:
        aid, nodes = p.get("first_action_id"), p.get("nodes") or []
        if not aid:
            continue
        row = by_opening.setdefault(aid, {"action_id": aid, "paths_listed": 0, "paths_with_a_shop": 0,
                                          "rooms_to_first_shop": None})
        row["paths_listed"] += 1
        if "shop" in nodes:
            row["paths_with_a_shop"] += 1
            first = nodes.index("shop") + 1
            row["rooms_to_first_shop"] = first if row["rooms_to_first_shop"] is None else min(first, row["rooms_to_first_shop"])
    free = slots - len(held) if type(slots) is int and isinstance(held, list) else None
    visits = round(gold / spend, 1) if type(spend) in (int, float) and spend > 0 else None
    return {
        "label": "GOLD AND POTION SLOTS VS. THE SHOPS ON EACH OPENING; arithmetic on observed values, not a ranking",
        "gold": gold, "pooled_spend_per_shop_visit": spend, "gold_as_shop_visits": visits,
        "potions_held": len(held) if isinstance(held, list) else None, "free_potion_slots": free,
        "shops_by_opening": sorted(by_opening.values(), key=lambda r: r["action_id"]) or None,
        "note": "Every HP projection here ignores what gold buys: a route through a shop is charged the gold and "
                "credited nothing for the potions, removal, relic or card it turns into. Gold still held at the act "
                "boss did nothing in any fight of the act. paths_with_a_shop counts only the listed non-dominated "
                "routes; null shops_by_opening means no routes were listed."}


def _shop_packages(view: ScreenView, entry_gold, hidden=()) -> dict:
    """Partial basket comparisons; shop_plan can select any feasible offered sequence."""
    gold = (view.facts.get("player") or {}).get("gold")
    result = {"entry_gold": entry_gold, "current_gold": gold,
              "leave_now": {"action_id": "proceed", "gold_remaining": gold},
              "scope": "current prices/remaining stock, up to 3 purchases; no utility ranking; "
                       "shop_plan may include more than 3 purchases and need not match a listed package; "
                       "execution rechecks each step and abandons the plan if prices or stock change",
              "packages": [], "truncated": False}
    if type(gold) is not int:
        return result
    items = [c for c in view.candidates if c["kind"] == "shop_purchase" and c["action_id"] not in hidden
             and type(c["details"].get("price")) is int and c["details"]["price"] >= 0]
    slots = view.facts.get("max_potion_slots")
    free_slots = max(0, slots - len(view.facts.get("potions") or [])) if type(slots) is int else None
    for count in range(1, min(3, len(items)) + 1):
        for package in combinations(items, count):
            cost = sum(c["details"]["price"] for c in package)
            potions = sum(c["details"].get("category") == "potion" for c in package)
            if cost > gold or (free_slots is not None and potions > free_slots):
                continue
            if len(result["packages"]) >= 64:
                result["truncated"] = True
                return result
            result["packages"].append({"action_ids": [c["action_id"] for c in package],
                                       "total_cost": cost, "gold_remaining": gold - cost})
    return result


def _change_reasons(old, new, *, initial, combat_finished) -> list:
    if initial or old is None:
        return ["initial"]
    r = []
    if combat_finished:
        r.append("combat_finished")
    if old.get("deck") != new.get("deck"):
        r.append("deck_changed")
    if old.get("relics") != new.get("relics"):
        r.append("relic_changed")
    if old.get("potions") != new.get("potions"):
        r.append("potion_changed")
    if old.get("resources") != new.get("resources"):
        r.append("resources_changed")
    if (old.get("run") or {}).get("act") != (new.get("run") or {}).get("act"):
        r.append("act_changed")
    if old.get("opportunities") != new.get("opportunities"):
        r.append("opportunities_changed")
    return r or ["corrected_facts"]


def _stored_route_plan(plan: dict, frame, v: ScreenView, outcomes_seen: int) -> dict:
    """Snapshot what the plan assumed, so later map screens can detect when it no longer holds."""
    support = frame.decision_support or {}
    path = next((p for p in (support.get("paths") or {}).get("candidates") or []
                 if plan["path_id"] and p.get("path_id") == plan["path_id"]), None)
    run, player = v.facts.get("run") or {}, v.facts.get("player") or {}
    details = v.facts.get("screen_details") or {}
    ancient_map = details.get("map") if v.kind != "map" and isinstance(details.get("map"), dict) else None
    here = (ancient_map if ancient_map is not None else details).get("current_position") or {}
    start = [here.get("col"), here.get("row")]
    if ancient_map is not None and None in start and ancient_map.get("preview_from"):
        start = list(ancient_map["preview_from"])   # the node the act's first row hangs from
    hp, max_hp = player.get("hp"), player.get("max_hp")
    return {**plan, "act": run.get("act"), "floor": run.get("floor"),
            "coords": path["coords"] if path else None, "trajectory": path["trajectory"] if path else None,
            "start": start,
            # Planned before the ancient's relic was taken: _settle_ancient_plan rebases it on the next map screen.
            **({"made_with_ancient_choice": True} if ancient_map is not None else {}),
            "hp_pct": hp / max_hp * 100 if hp is not None and max_hp else None, "gold": player.get("gold"),
            "relics": sorted(str(r.get("id") or r.get("name")) for r in v.facts.get("relics") or []),
            "potions": [str(p.get("id") or p.get("name")) for p in v.facts.get("potions") or []],
            "outcomes_seen": outcomes_seen}
