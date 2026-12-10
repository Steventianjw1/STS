"""A rule policy that stands in for the model, so a simulated run needs no API key.

It answers a decision the way a model does (the frame's JSON in, a choice out) with a few fixed rules. It is
there to carry a run through every screen, not to play well: it reads no strategy text, plans no route and
weighs nothing against the deck. A run it plays says the plumbing works and nothing about the agent's strength.
"""
from __future__ import annotations

import json
import random
from types import SimpleNamespace

from ..decision.models import SMITH, is_rest_destination, route_plan_mode, smiths

VERSION = "1"
_RARITY = {"rare": 3.0, "uncommon": 2.0, "common": 1.0}
_BASIC = ("strike", "defend")


class RuleModel:
    """Scores the offered actions with fixed rules and takes the best; ties go to chance, by seed."""

    provider = "offline_rules"
    is_scripted = True

    def __init__(self, *, seed: int = 0):
        self._random = random.Random(seed)

    def identity(self) -> dict:
        return {"provider": self.provider, "model": f"rule-policy-{VERSION}", "scripted": True,
                "note": "fixed rules, not an LLM"}

    def complete(self, *, system: str, user: str) -> str:
        public = json.loads(user)
        if "frame_id" not in public:
            raise RuntimeError("the rule policy answers decisions only; run it without the strategic planner")
        offered = public["candidates"]
        facts = public.get("current_facts") or {}
        frame = SimpleNamespace(screen=public.get("screen") or {}, facts=facts, candidates=offered,
                                decision_support=public.get("decision_support"),
                                candidate=lambda action: next((c for c in offered if c["action_id"] == action), None))
        player = facts.get("player") or {}
        health = (player.get("hp") or 0) / max(1, player.get("max_hp") or 1)
        deck = [c for c in facts.get("deck") or [] if isinstance(c, dict)]
        size = sum(int(c.get("count") or 1) for c in deck)
        scored = [(self._score(c, health, size, int(player.get("gold") or 0)), self._random.random(), c)
                  for c in offered]
        pick = max(scored, key=lambda row: row[:2])[2]
        reply = {"frame_id": public["frame_id"], "action_id": pick["action_id"],
                 "reason": f"Rule policy: {pick.get('kind')}.", "turn_intent": ""}
        if route_plan_mode(frame) == "required":
            reply["route_plan"] = {"path_id": "", "plan": "The rule policy plans no route.", "change_course_if": ""}
        if is_rest_destination(pick):
            reply["rest_option"] = "HEAL" if health < 0.65 else SMITH
        if smiths(frame, pick["action_id"], reply.get("rest_option")):
            plain = [c for c in deck if not c.get("upgraded")] or deck
            best = max(plain, key=lambda c: (_RARITY.get(str(c.get("rarity")).lower(), 0.5), str(c.get("id"))),
                       default=None)
            if best is None:
                reply.pop("rest_option", None)
                if pick.get("kind") == "choose_rest_option":
                    reply["smith_card"] = "none"
                elif "rest_option" not in reply:
                    reply["rest_option"] = "HEAL"
            else:
                reply["smith_card"] = str(best.get("id") or best.get("name"))
        return json.dumps(reply)

    def _score(self, candidate: dict, health: float, deck_size: int, gold: int) -> float:
        kind, details = candidate.get("kind"), candidate.get("details") or {}
        if kind == "discard_potion":
            return -10.0
        if kind == "choose_map_node":
            room = str(details.get("type") or "").lower().replace("_", "").replace(" ", "")
            if room in ("restsite", "rest", "campfire"):
                return 4.0 if health < 0.6 else 1.5
            if room == "elite":
                return 3.0 if health > 0.75 else -1.0
            if room == "treasure":
                return 3.5
            if room == "shop":
                return 2.5 if gold >= 150 else 0.5
            return 2.0 if room in ("unknown", "event") else 1.0
        if kind == "choose_rest_option":
            option = str(details.get("id") or "").upper()
            return {"HEAL": 3.0 if health < 0.65 else 1.0, SMITH: 2.0}.get(option, 0.0)
        if kind == "select_card_reward":
            worth = _RARITY.get(str(details.get("rarity")).lower(), 1.0)
            return worth - (1.0 if details.get("is_duplicate") else 0.0)
        if kind == "skip_card_reward":
            return 2.5 if deck_size >= 24 else 0.0
        if kind == "choose_event_option":
            if details.get("is_locked"):
                return -5.0
            text = f"{details.get('title')} {details.get('description')}".lower()
            costs_health = "lose" in text and "hp" in text or "damage" in text
            return 0.2 if costs_health else 1.0     # any open option, one that costs health last
        if kind == "shop_purchase":
            if not details.get("can_afford") or details.get("is_stocked") is False:
                return -5.0
            return {"card_removal": 3.0, "relic": 2.0}.get(details.get("category"), -1.0)
        if kind == "proceed":
            return 0.5
        text = f"{kind} {candidate.get('action_id')}".lower()
        if "confirm" in text:
            return 5.0      # a pick that can be closed is closed
        if "cancel" in text or "skip" in text:
            return 0.0
        name = str(details.get("id") or details.get("name") or "").lower()
        if any(word in name for word in _BASIC) or str(details.get("type")).lower() == "curse":
            return 1.5      # where a card is picked to lose, a starter card or a curse goes first
        return 1.0
