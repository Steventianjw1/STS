"""Decision frame and model-choice contracts.

A ``DecisionFrame`` is everything the model may see for one choice, plus the
private execution bindings (raw HTTP payloads) that the model never sees. The
``frame_id`` is computed in code over the whole decision context, including
bindings. The model is not asked to echo it: a reply is bound to the frame that
was sent (one synchronous call per frame), and the coordinator re-checks the
screen fingerprint and binding before sending anything to the game.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

FRAME_SCHEMA_VERSION = "sts2-decision-frame-1"
MAX_HISTORY = 8

FACT_SOURCES = ("observed", "manual", "synthetic")
# Facts that seldom change from one decision to the next, most durable first. ``public()`` lists
# them before the rest so consecutive prompts share the longest possible prefix.
STABLE_FACTS_FIRST = ("dread", "act_boss", "relics", "deck", "deck_balance", "max_potion_slots", "keyword_glossary",
                      "potions", "energy_observation")


class ChoiceError(ValueError):
    """Model output violates the choice contract (retryable once)."""


def canonical(v: Any) -> str:
    return json.dumps(v, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def sha(v: Any, n: int = 20) -> str:
    return hashlib.sha256(canonical(v).encode("utf-8")).hexdigest()[:n]


@dataclass
class DecisionFrame:
    run_id: str
    run_id_source: str              # mod_compendium | session_scoped | caller_supplied
    objective: str
    screen: dict                     # kind, state_type, encounter_key, capability status
    observation_fingerprint: str
    facts_source: str                # observed | manual | synthetic
    facts: dict                      # allowlisted player-visible facts (None = unknown)
    candidates: list                 # public candidates (no payloads)
    bindings: dict                   # action_id -> {"payload": {...}, "resolution": str}  (private)
    limitations: list
    assessment: dict | None          # labeled strategic assessment / unavailability
    previous_turn_intent: str | None
    history: list                    # <= MAX_HISTORY recent decision/outcome pairs (this encounter)
    live_validated: bool = False
    schema_version: str = FRAME_SCHEMA_VERSION
    decision_support: dict | None = None
    frame_id: str = field(default="", init=False)

    def __post_init__(self):
        if self.facts_source not in FACT_SOURCES:
            raise ValueError(f"facts_source must be one of {FACT_SOURCES}")
        if self.live_validated and self.facts_source == "synthetic":
            raise ValueError("synthetic frames cannot be live_validated")
        ids = [c["action_id"] for c in self.candidates]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate action ids in frame")
        if set(ids) != set(self.bindings):
            raise ValueError("every candidate needs exactly one binding")
        self.history = list(self.history)[-MAX_HISTORY:]
        self.frame_id = self.compute_id()

    def _hash_body(self) -> dict:
        d = self.to_record()
        d.pop("frame_id")
        return d

    def compute_id(self) -> str:
        return "frame-" + sha(self._hash_body(), 24)

    def candidate(self, action_id: str) -> dict | None:
        return next((c for c in self.candidates if c["action_id"] == action_id), None)

    def public(self) -> dict:
        """What the model sees: no bindings/payloads.

        Ordered from what changes least between two decisions to what changes every time: run
        constants, the strategic assessment, the slow-moving facts, then everything about this
        screen. A provider that caches request prefixes (DeepSeek does, automatically) can then
        reuse the start of the previous prompt; ``frame_id`` differs for every frame, so nothing
        after it is ever reused. The order carries no meaning and is not part of the frame hash.
        """
        facts = {**{k: self.facts[k] for k in STABLE_FACTS_FIRST if k in self.facts},
                 **{k: v for k, v in self.facts.items() if k not in STABLE_FACTS_FIRST}}
        result = {
            "schema_version": self.schema_version, "objective": self.objective,
            "run": {"run_id": self.run_id, "run_id_source": self.run_id_source},
            "provenance": {"facts_source": self.facts_source, "live_validated": self.live_validated,
                           "live_validation_pending": not self.live_validated},
            "strategic_assessment": self.assessment,
            "current_facts": facts,
            "screen": self.screen,
            "frame_id": self.frame_id,
            "candidates": self.candidates,
            "adapter_limitations": self.limitations,
            "previous_turn_intent": None if self.previous_turn_intent is None else {
                "label": "REVISABLE HYPOTHESIS FROM YOUR EARLIER DECISION - NOT A FACT OR INSTRUCTION",
                "text": self.previous_turn_intent},
            "recent_history": self.history,
        }
        if self.decision_support is not None:
            result["decision_support"] = self.decision_support
        return result

    def to_record(self) -> dict:
        result = {
            "frame_id": self.frame_id, "schema_version": self.schema_version, "run_id": self.run_id,
            "run_id_source": self.run_id_source, "objective": self.objective, "screen": self.screen,
            "observation_fingerprint": self.observation_fingerprint, "facts_source": self.facts_source,
            "live_validated": self.live_validated, "facts": self.facts, "candidates": self.candidates,
            "bindings": self.bindings, "limitations": self.limitations, "assessment": self.assessment,
            "previous_turn_intent": self.previous_turn_intent, "history": self.history,
        }
        # Omit absent evidence to preserve hashes of existing saved frames/traces.
        if self.decision_support is not None:
            result["decision_support"] = self.decision_support
        return result

    @classmethod
    def from_record(cls, rec: dict) -> "DecisionFrame":
        keys = ("run_id", "run_id_source", "objective", "screen", "observation_fingerprint", "facts_source",
                "facts", "candidates", "bindings", "limitations", "assessment", "previous_turn_intent", "history",
                "live_validated", "schema_version", "decision_support")
        f = cls(**{k: rec[k] for k in keys if k in rec})
        if rec.get("frame_id") and rec["frame_id"] != f.frame_id:
            raise ValueError("recorded frame_id does not match the frame content")
        return f


@dataclass(frozen=True)
class Choice:
    frame_id: str
    action_id: str
    reason: str
    turn_intent: str
    route_plan: dict | None = None   # map screens only: {"path_id", "plan", "change_course_if"}
    shop_plan: tuple[str, ...] | None = None  # ordered offered actions, including action_id first
    rest_option: str | None = None  # stable campfire option ID, chosen with immediate map travel
    smith_card: str | None = None   # deck card to upgrade, chosen in the same decision that smiths
    # The run's plan as this reply rewrote it, on a frame whose screen says plan_update. Raw: the
    # planner validates it (``StrategicPlanner.adopt``), and a bad one never costs the choice.
    plan_update: Any = None
    remove_card: str | None = None  # deck card the shop's card removal takes out, chosen with the plan that buys it


def route_plan_mode(frame: "DecisionFrame") -> str | None:
    """Whether this frame's choice carries a route_plan: "optional" on a map screen, "required"
    at an ancient that shows the act map, None anywhere else.

    The ancient's relic and the act's route are one decision: the relic decides how hard a route
    the act can carry, and the route decides what the relic is worth. That holds in every act and
    whether or not projected route candidates could be loaded: the map on the screen is enough to
    plan from, so the plan does not come and go with the statistics service."""
    screen = frame.screen or {}
    if screen.get("during_combat"):
        return None
    if screen.get("kind") == "map":
        return "optional"
    details = frame.facts.get("screen_details") or {}
    if screen.get("kind") == "event" and details.get("is_ancient") is True:
        paths = (frame.decision_support or {}).get("paths")
        shown = details.get("map") if isinstance(details.get("map"), dict) else {}
        if (isinstance(paths, dict) and paths.get("candidates")) or shown.get("next_options"):
            return "required"
    return None


def plan_update_due(frame: "DecisionFrame") -> bool:
    """Whether this frame's reply also rewrites the run's plan (no planner call came before it)."""
    screen = frame.screen or {}
    return screen.get("plan_update") is True and not screen.get("during_combat")


SMITH = "SMITH"


def smiths(frame: "DecisionFrame", action_id: Any, rest_option: Any = None) -> bool:
    """Whether a choice smiths at a fire: Smith taken at the fire itself, or travel to a fire
    with rest_option SMITH. Either way the card to upgrade belongs to the same decision."""
    candidate = frame.candidate(action_id) if isinstance(action_id, str) else None
    if not candidate or (frame.screen or {}).get("during_combat"):
        return False
    if candidate.get("kind") == "choose_rest_option":
        return (candidate.get("details") or {}).get("id") == SMITH
    return is_rest_destination(candidate) and isinstance(rest_option, str) and rest_option.strip() == SMITH


def _card_key(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")


def names_card(text: Any, card: dict) -> bool:
    """Whether ``text`` names this card by its ID or its display name (case, spacing and a trailing + ignored)."""
    key = _card_key(text)
    return bool(key) and key in (_card_key(card.get("id")), _card_key(card.get("name")))


def is_rest_destination(candidate: dict | None) -> bool:
    if not candidate or candidate.get("kind") != "choose_map_node":
        return False
    kind = (candidate.get("details") or {}).get("type")
    return isinstance(kind, str) and kind.lower().replace("_", "").replace(" ", "") in (
        "restsite", "rest", "campfire")


def _no_dupes(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ChoiceError(f"duplicate key {k!r}")
        d[k] = v
    return d


def _no_const(name):
    raise ChoiceError(f"nonfinite number {name}")


_OPTIONAL_CHOICE_KEYS = ("rest_option", "smith_card", "route_plan", "shop_plan", "remove_card")


def buys_removal(frame: "DecisionFrame", plan: Any) -> bool:
    """Whether a shop plan (a list of action ids) buys the shop's card removal."""
    if (frame.screen or {}).get("kind") != "shop" or not isinstance(plan, list):
        return False
    bought = [frame.candidate(aid) for aid in plan if isinstance(aid, str)]
    return any(c and c.get("kind") == "shop_purchase" and (c.get("details") or {}).get("category") == "card_removal"
               for c in bought)


def parse_choice(text: Any, frame: DecisionFrame, *, require_rest_option: bool = True,
                 require_smith_card: bool = True, require_remove_card: bool = True) -> Choice:
    """``require_rest_option`` / ``require_smith_card`` / ``require_remove_card`` False accept travel to a fire
    without its option, Smith without its card, and a shop plan that buys the card removal without the card it
    takes out: the fire, its upgrade grid, or the removal's picker then asks on arrival."""
    if not isinstance(text, str):
        raise ChoiceError(f"expected text, got {type(text).__name__}")
    body = text.strip()
    if not (body.startswith("{") and body.endswith("}")):
        raise ChoiceError("response must be one bare JSON object, without prose or code fences")
    try:
        data = json.loads(body, object_pairs_hook=_no_dupes, parse_constant=_no_const)
    except json.JSONDecodeError as e:
        # The one malformed shape seen live (5 of 5): a reply that closes its nested route_plan object
        # and stops, leaving the outer object open. Supplying that brace guesses nothing about content.
        try:
            if e.pos != len(body):
                raise e
            data = json.loads(body + "}", object_pairs_hook=_no_dupes, parse_constant=_no_const)
        except json.JSONDecodeError:
            raise ChoiceError(f"malformed JSON: {e}") from None
    if not isinstance(data, dict):
        raise ChoiceError("response must be a JSON object")
    want = {"action_id", "reason", "turn_intent"}
    # An echoed frame_id is tolerated and ignored (older prompts asked for it; copying a
    # long opaque id only produced avoidable rejections).
    data.pop("frame_id", None)
    # The plan written with the choice is checked by the planner afterwards. Rejecting the reply for it
    # would resend the whole frame for a room that was validly chosen; the old plan stands instead.
    plan_update = data.pop("plan_update", None) if plan_update_due(frame) else None
    # An optional key sent as null or "" counts as left out: that is not worth a second model call.
    for k in _OPTIONAL_CHOICE_KEYS:
        if k in data and data[k] in (None, ""):
            del data[k]
    is_map = (frame.screen or {}).get("kind") == "map"
    at_fire = is_map and is_rest_destination(frame.candidate(data.get("action_id")))
    if at_fire and (require_rest_option or "rest_option" in data):
        want = want | {"rest_option"}
    if smiths(frame, data.get("action_id"), data.get("rest_option")) and (require_smith_card or "smith_card" in data):
        want = want | {"smith_card"}
    plan_mode = route_plan_mode(frame)
    if plan_mode == "required" or (plan_mode == "optional" and "route_plan" in data):
        want = want | {"route_plan"}
    if (frame.screen or {}).get("kind") == "shop" and "shop_plan" in data:
        want = want | {"shop_plan"}
    removal = "shop_plan" in want and buys_removal(frame, data["shop_plan"])
    if removal and (require_remove_card or "remove_card" in data):
        want = want | {"remove_card"}
    elif not removal:
        data.pop("remove_card", None)     # named without the removal being bought: nothing to apply it to
    if set(data) != want:
        missing, extra = want - set(data), set(data) - want
        raise ChoiceError(f"keys must be exactly {sorted(want)}"
                          + (f"; missing {sorted(missing)}" if missing else "")
                          + (f"; unexpected {sorted(extra)}" if extra else ""))
    for k in want - {"route_plan", "shop_plan"}:
        if not isinstance(data[k], str):
            raise ChoiceError(f"{k} must be a string")
    if frame.candidate(data["action_id"]) is None:
        raise ChoiceError(f"action_id {data['action_id'][:80]!r} was not offered in this frame")
    reason = data["reason"].strip()
    if not reason:
        raise ChoiceError("reason must not be empty")
    intent = data["turn_intent"].strip()
    rest_option = data["rest_option"].strip() if "rest_option" in want else None
    if rest_option is not None and not re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}", rest_option):
        raise ChoiceError("rest_option must be a stable uppercase campfire option ID, such as HEAL or SMITH")
    shop_plan = _shop_plan(data["shop_plan"], frame, data["action_id"]) if "shop_plan" in want else None
    # A shop plan is carried out in its own order (the removal after the other purchases): its first step is the choice.
    return Choice(frame.frame_id, shop_plan[0] if shop_plan else data["action_id"], reason, intent,
                  _route_plan(data["route_plan"], frame, data["action_id"]) if "route_plan" in want else None,
                  shop_plan,
                  rest_option, _smith_card(data["smith_card"], frame) if "smith_card" in want else None,
                  plan_update=plan_update,
                  remove_card=_deck_card(data["remove_card"], frame, "remove_card", "remove") if "remove_card" in want else None)


def _deck_card(value: str, frame: DecisionFrame, key: str, verb: str) -> str:
    """A deck card named in a reply, as its card ID. Checked against the observed deck only; an unobserved deck
    (unpatched mod) leaves the name as written."""
    name = value.strip()
    if not name:
        raise ChoiceError(f"{key} must name the deck card to {verb}")
    deck = frame.facts.get("deck")
    if not isinstance(deck, list):
        return name[:120]
    held = [c for c in deck if isinstance(c, dict) and names_card(name, c)]
    if not held:
        raise ChoiceError(f"{key} {name[:80]!r} is not a card in current_facts.deck; use the id of a deck card")
    return str(held[0].get("id") or held[0].get("name"))


def _smith_card(value: str, frame: DecisionFrame) -> str:
    """The deck card named for the upgrade, as its card ID.

    Checked against the observed deck only: which cards the fire accepts is known when its picker
    opens, and a card it does not offer is chosen again there. An unobserved deck (unpatched mod)
    leaves the name as written."""
    name = value.strip()
    if not name:
        raise ChoiceError("smith_card must name the deck card to upgrade")
    deck = frame.facts.get("deck")
    if not isinstance(deck, list):
        return name[:120]
    held = [c for c in deck if isinstance(c, dict) and names_card(name, c)]
    if not held:
        raise ChoiceError(f"smith_card {name[:80]!r} is not a card in current_facts.deck; use the id of a deck card")
    card = next((c for c in held if c.get("upgraded") is False), held[0])   # a copy still to upgrade, if any
    return str(card.get("id") or card.get("name"))


def parse_tool_request(text: Any) -> dict | None:
    """``{"tool": name, "args": {...}}`` -> the request; anything else (including a choice) -> None."""
    if not isinstance(text, str):
        return None
    body = text.strip()
    if not (body.startswith("{") and body.endswith("}")):
        return None
    try:
        data = json.loads(body)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("tool"), str) or "action_id" in data:
        return None
    args = data.get("args")
    return {"tool": data["tool"][:40], "args": args if isinstance(args, dict) else {}}


def _shop_plan(plan, frame, action_id):
    if (not isinstance(plan, list) or not plan or len(plan) > len(frame.candidates)
            or not all(isinstance(aid, str) for aid in plan)):
        raise ChoiceError("shop_plan must be a nonempty ordered list of offered action ids")
    if plan[0] != action_id or len(set(plan)) != len(plan):
        raise ChoiceError("shop_plan must start with action_id and contain no repeated actions")
    cost, potion_count = 0, 0
    for i, aid in enumerate(plan):
        candidate = frame.candidate(aid)
        if candidate is None or candidate["kind"] not in ("shop_purchase", "proceed", "throw_potion"):
            raise ChoiceError(f"shop_plan action {aid[:80]!r} is not an offered shop action")
        if candidate["kind"] == "proceed":
            if i != len(plan) - 1:
                raise ChoiceError("leaving the shop must be the last shop_plan action")
            continue
        if candidate["kind"] == "throw_potion":
            continue
        details = candidate["details"]
        price = details.get("price")
        if type(price) is not int or price < 0:
            raise ChoiceError("shop_plan purchases require known nonnegative prices")
        cost += price
        potion_count += details.get("category") == "potion"
    gold = (frame.facts.get("player") or {}).get("gold")
    if cost and (type(gold) is not int or cost > gold):
        raise ChoiceError("shop_plan total cost exceeds known current gold")
    slots, potions = frame.facts.get("max_potion_slots"), frame.facts.get("potions")
    if type(slots) is int and isinstance(potions, list) and potion_count > max(0, slots - len(potions)):
        raise ChoiceError("shop_plan potion purchases exceed free potion slots")
    # The order the shop is worked in: every other purchase, then the card removal (its picker opens and is
    # answered with remove_card), then leaving. Leaving ends every plan: the list is the whole visit, so a plan
    # written without it is not asked about again.
    def is_removal(aid) -> bool:
        return (frame.candidate(aid)["details"] or {}).get("category") == "card_removal"

    # A plan that throws a potion at the Merchant is those throws and nothing more: the gold they bring changes
    # what the shop can sell, so the shop is shown again with it and the purchases are planned then.
    throws = [aid for aid in plan if frame.candidate(aid)["kind"] == "throw_potion"]
    if throws:
        return tuple(throws)
    leave = next((c["action_id"] for c in frame.candidates if c["kind"] == "proceed"), None)
    buys = [aid for aid in plan if frame.candidate(aid)["kind"] == "shop_purchase"]
    ordered = [aid for aid in buys if not is_removal(aid)] + [aid for aid in buys if is_removal(aid)]
    return tuple(ordered + ([leave] if leave else []))


def _route_plan(plan, frame, action_id):
    keys = {"path_id", "plan", "change_course_if"}
    if not isinstance(plan, dict) or set(plan) != keys or not all(isinstance(plan[k], str) for k in keys):
        raise ChoiceError(f"route_plan must be an object with exactly string keys {sorted(keys)}")
    plan = {k: plan[k].strip() for k in keys}
    if not plan["plan"]:
        raise ChoiceError("route_plan.plan must not be empty")
    if plan["path_id"]:
        paths = ((frame.decision_support or {}).get("paths") or {}).get("candidates") or []
        path = next((p for p in paths if p.get("path_id") == plan["path_id"]), None)
        if path is None:
            raise ChoiceError("route_plan.path_id must be one of decision_support.paths.candidates, or empty")
        # A path seen from an ancient has no travel action yet: its first node is chosen on the map that follows.
        if path.get("first_action_id") not in (None, action_id):
            raise ChoiceError(f"route_plan.path_id starts with {path.get('first_action_id')}, "
                              f"but action_id is {action_id}")
    return plan
