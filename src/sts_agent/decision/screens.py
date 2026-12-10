"""Screen adapters: raw STS2MCP state -> allowlisted facts + supported action candidates.

Every action kind built here was checked against the STS2MCP source at commit
55e0648 (``McpMod.Actions.cs`` / ``McpMod.StateBuilder.cs``). Nothing here has
been validated against a live game. Candidate ``action_id`` values and payloads
are produced only by this module; the model only picks an id.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..game.observation import PHASE_COMBAT_ENDED, PHASE_COMBAT_READY, normalize
from .combat_preview import action_preview
from ..evidence.expert_stats import _deck_ids, _id
from ..evidence import dread as dread_rules, enemy_patterns
from .models import is_rest_destination, sha

SOURCE_INSPECTED = "source_inspected"
SYNTHETIC_ONLY = "synthetic_only"
UNSUPPORTED = "unsupported"
MOD_REVISION = "55e064850a68f3b4cde7e5fd525bf9b2dec4e885"

_FAKE_MERCHANT_NOTE = ("This is the event 'The Merchant???', not a merchant's shop: it sells only imitation relics, each "
                       "a weaker copy of the relic it is named after. An item does exactly what its description here "
                       "says, so judge it by that text and its price, never by the real relic's reputation. There is "
                       "no card removal and nothing else to buy.")

# kind -> capability. ``live_validated`` is a separate flag and is False everywhere.
CAPABILITIES: dict[str, dict] = {
    "combat": {"status": SOURCE_INSPECTED, "actions": ["play_card", "end_turn", "use_potion", "discard_potion"],
               "notes": "play_card only enqueues; resolution is observed. Targets use numeric combat_id."},
    "hand_select": {"status": SOURCE_INSPECTED, "actions": ["combat_select_card", "combat_confirm_selection"],
                    "notes": "Index = selectable hand holders (same list in state and action)."},
    "rewards": {"status": SOURCE_INSPECTED, "actions": ["claim_reward", "proceed", "discard_potion"],
                "notes": "Index = enabled reward buttons. Gold can be bundled with another reward or proceeding; "
                         "the coordinator re-observes and rebinds each step."},
    "card_reward": {"status": SOURCE_INSPECTED, "actions": ["select_card_reward", "skip_card_reward"],
                    "notes": "Index = card holders sorted by position (same in state and action)."},
    "map": {"status": SOURCE_INSPECTED, "actions": ["choose_map_node"],
            "notes": "Index = travelable nodes ordered by column (same in state and action)."},
    "event": {"status": SOURCE_INSPECTED, "actions": ["choose_event_option", "advance_dialogue"],
              "notes": "Index = event option buttons (same list in state and action)."},
    "rest_site": {"status": SOURCE_INSPECTED, "actions": ["choose_rest_option", "proceed"],
                  "notes": "State lists room options; action indexes UI buttons. Same order ASSUMED, not proven."},
    "shop": {"status": SOURCE_INSPECTED, "actions": ["shop_purchase", "proceed", "use_potion", "discard_potion"],
             "notes": "State concatenates card/relic/potion/removal entries; action indexes inventory.AllEntries. "
                      "Same order ASSUMED; the coordinator stops if a different item changes after a purchase."},
    "card_select": {"status": SOURCE_INSPECTED, "actions": ["select_card", "confirm_selection", "cancel_selection"],
                    "notes": "Grid screens do not expose which cards are currently selected."},
    "relic_select": {"status": SOURCE_INSPECTED, "actions": ["select_relic", "skip_relic_selection"],
                     "notes": "Index = relic holders (same list in state and action)."},
    "treasure": {"status": SOURCE_INSPECTED, "actions": ["claim_treasure_relic", "proceed"],
                 "notes": "The mod opens the chest as a side effect of reading state."},
    "bundle_select": {"status": SOURCE_INSPECTED,
                      "actions": ["select_bundle", "confirm_bundle_selection", "cancel_bundle_selection"],
                      "notes": "Picking a pack opens its preview; the confirm that follows is sent without a model call."},
    "crystal_sphere": {"status": SOURCE_INSPECTED, "actions": ["crystal_sphere_click_cell", "crystal_sphere_proceed"],
                       "notes": "Played without a model call: every tile is hidden, so one step at a time is offered."},
    "fake_merchant": {"status": SOURCE_INSPECTED, "actions": ["shop_purchase", "proceed"],
                      "notes": _FAKE_MERCHANT_NOTE + " Starting its fight with a Foul Potion is not offered."},
    "overlay": {"status": UNSUPPORTED, "actions": [], "notes": "Unrecognized overlay; the mod itself reports manual interaction."},
    "menu": {"status": UNSUPPORTED, "actions": [], "notes": "Menus, popups and run start are out of scope."},
    "unknown": {"status": UNSUPPORTED, "actions": [], "notes": "Unrecognized state."},
}

COMBAT_STATE_TYPES = {"monster", "elite", "boss"}
NO_TARGET_CARD_TYPES = {"None", "Self", "AllEnemies"}  # mod passes target=null; verified in ExecutePlayCard


@dataclass
class ScreenView:
    kind: str
    state_type: str | None
    ready: bool
    in_combat: bool
    terminal: str | None = None          # "defeat" | "run_over_unconfirmed"; a won run shows as "defeat" (0 HP on
                                         # its game-over screen), which the coordinator tells apart (_run_won)
    unsupported: str | None = None       # missing capability description
    facts: dict = field(default_factory=dict)
    candidates: list = field(default_factory=list)
    bindings: dict = field(default_factory=dict)
    limitations: list = field(default_factory=list)
    encounter_key: str | None = None
    combat_round: int | None = None
    shop_stock: list | None = None
    fingerprint: str = ""

    @property
    def capability(self) -> dict:
        return CAPABILITIES.get(self.kind, CAPABILITIES["unknown"])


def _s(v, n=1000):
    return v[:n] if isinstance(v, str) else None


def _i(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


class _Builder:
    def __init__(self):
        self.candidates, self.bindings = [], {}

    def add(self, action_id, kind, description, details, payload, resolution="change"):
        self.candidates.append({"action_id": action_id, "kind": kind, "description": description,
                                "details": details})
        self.bindings[action_id] = {"payload": payload, "resolution": resolution}


def _common_facts(obs: dict) -> dict:
    facts = {"run": obs["run"], "player": obs["player"], "relics": obs["relics"], "potions": obs["potions"],
             "max_potion_slots": obs["max_potion_slots"]}
    if "deck" in obs:
        facts["deck"] = obs["deck"]
    if "dread" in obs:   # a Dread run: the act's Dominion and its bosses' changes, on every screen and in fights
        facts["dread"] = dread_rules.facts(obs["dread"], obs["run"].get("act"))
    if obs.get("keyword_glossary"):
        facts["keyword_glossary"] = obs["keyword_glossary"]
    return facts


def _combat_facts(obs: dict) -> dict:
    f = _common_facts(obs)
    # In combat the piles describe the cards in play; the permanent deck would
    # only duplicate them (and omits temporary combat cards).
    f.pop("deck", None)
    f.update({"combat": obs["combat"], "hand": obs["hand"], "piles": obs["piles"],
              "enemies": _enemies_with_patterns(obs), "turn_outlook": _turn_outlook(obs)})
    return f


def _turn_outlook(obs: dict) -> dict:
    """Arithmetic over displayed values only: incoming damage vs. Block and what simple Block cards can add.

    Not a simulation. Enemy intent numbers are the game's displayed values, so they
    already contain every current modifier; nothing is added to them here.
    """
    pl = obs["player"]
    alive = [e for e in obs["enemies"] or [] if e.get("hp") is None or e["hp"] > 0]
    incoming = (None if obs["enemies"] is None or any(e["incoming_damage"] is None for e in alive)
                else sum(e["incoming_damage"] for e in alive))
    block, hp, energy = pl.get("block"), pl.get("hp"), pl.get("energy")
    options, unknown = [], []
    for c in obs["hand"] or []:
        eff = c["effects"]
        if c["can_play"] is not True or not (eff["fully_supported"] and eff["block"] is not None):
            continue
        value = next((v["preview_value"] for p in c.get("combat_previews") or [] for v in p["variables"] or []
                      if v["name"] == "Block" and v["preview_value"] is not None), None)
        if value is None or c["cost_is_x"] or c["cost"] is None:
            unknown.append(c["name"])
        else:
            options.append((c["cost"], value, c["name"]))
    best = None
    if energy is not None:
        table = {0: (0, [])}                       # energy spent -> (block, cards)
        for cost, value, name in options:
            for spent, (total, used) in sorted(table.items(), reverse=True):
                if spent + cost <= energy and total + value > table.get(spent + cost, (-1, []))[0]:
                    table[spent + cost] = (total + value, used + [name])
        best = max(table.values(), key=lambda t: t[0])

    def after(extra):
        if incoming is None or block is None or extra is None:
            return None, None, None
        unblocked = max(0, incoming - block - extra)
        left = None if hp is None else hp - unblocked
        return unblocked, left, None if left is None else left <= 0

    now, ceiling = after(0), after(best[0] if best else None)
    return {
        "label": "ARITHMETIC ON DISPLAYED VALUES, IF NOTHING ELSE CHANGES; not a simulation",
        "incoming_damage_total": incoming, "player_block": block,
        "unblocked_if_turn_ended_now": now[0], "hp_after_if_turn_ended_now": now[1],
        "lethal_if_turn_ended_now": now[2],
        "max_block_from_simple_block_cards": best[0] if best else None,
        "simple_block_cards_used": best[1] if best else None,
        "unblocked_after_that_block": ceiling[0], "hp_after_that_block": ceiling[1],
        "lethal_even_after_that_block": ceiling[2],
        "block_cards_not_counted": unknown,
        "not_counted": "powers, relics, potions, end-of-turn effects, cards whose text is not a plain 'Gain N Block', "
                       "and any change to the enemy intent caused by the cards you play",
    }


def _enemies_with_patterns(obs: dict):
    """Attach each enemy's reference move pattern and fill intent_forecast offsets 2-3 from it."""
    ref = enemy_patterns.active()
    if obs["enemies"] is None or ref is None:
        return obs["enemies"]
    out = []
    for e in obs["enemies"]:
        forecast, pattern = ref.annotate(e, ascension=obs["run"]["ascension"])
        out.append({**e, "intent_forecast": forecast, "move_pattern": pattern})
    return out


def _discard_potions(b: _Builder, obs: dict):
    for p in obs.get("potions") or []:
        if p.get("slot") is None:
            continue
        b.add(f"discard_potion_{p['slot']}", "discard_potion",
              f"Discard potion '{p['name']}' from slot {p['slot']} (frees the slot; potion is lost)",
              {"slot": p["slot"], "potion": p["name"]}, {"action": "discard_potion", "slot": p["slot"]})


# The Foul Potion (game text: "Deal 12 damage to ALL players and enemies. Can be thrown at the Merchant for 100
# Gold instead."). Held at a Merchant's shop it is offered as that throw (the owner's rule, 2026-12-10: the run
# before held two of them for the Merchant through an act and no action existed to throw them). The mod's
# ``use_potion`` is what throws it: read from its source (``ExecuteUsePotion``), it refuses outside a fight only a
# potion the game marks combat-only or one that fails the game's own usability check, and it takes the slot
# alone for a potion that is not aimed at one enemy. Not yet seen live.
FOUL_POTION = "FOUL_POTION"
_THROW_GOLD = re.compile(r"thrown at the Merchant for (\d+) Gold", re.I)
THROW_GOLD_DEFAULT = 100


def is_foul_potion(p: dict) -> bool:
    return (str(p.get("id") or "").upper().removeprefix("POTION.") == FOUL_POTION
            or str(p.get("name") or "").strip().lower() == "foul potion")


def throw_gold(p: dict) -> int:
    """The gold the Merchant pays for a thrown Foul Potion: the number in the potion's own text."""
    found = _THROW_GOLD.search(str(p.get("description") or ""))
    return int(found.group(1)) if found else THROW_GOLD_DEFAULT


def _merchant_throws(b: _Builder, obs: dict, slots=None):
    """One candidate for each held Foul Potion at a Merchant's shop. ``slots``: the belt slots the game side says
    can be thrown now (the simulator's client names them); None when it does not say (the mod)."""
    for p in obs.get("potions") or []:
        if p.get("slot") is None or not is_foul_potion(p) or (slots is not None and p["slot"] not in slots):
            continue
        gold = throw_gold(p)
        b.add(f"throw_potion_{p['slot']}", "throw_potion",
              f"Throw potion '{p['name']}' from slot {p['slot']} at the Merchant for {gold} gold (the potion is "
              "spent; the shop is shown again with the new gold)",
              {"slot": p["slot"], "potion": p["name"], "gold": gold}, {"action": "use_potion", "slot": p["slot"]})


def automatic_action(view: ScreenView) -> dict | None:
    """Return a forced progress click, before filtering rejected actions.

    Discarding a potion is optional inventory management, not an alternative to
    progressing. Leaving an offer behind, cancelling a choice, and choosing how
    many cards to select remain decisions when those alternatives are available.
    """
    if not view.ready or view.unsupported or view.terminal:
        return None
    details = view.facts.get("screen_details") or {}
    candidates = [c for c in view.candidates if c["kind"] != "discard_potion"]
    if view.kind == "bundle_select" and details.get("preview_showing"):
        # The pack was chosen on the screen before; its preview only asks to confirm that choice.
        return next((c for c in candidates if c["kind"] == "confirm_bundle_selection"), None)
    if view.kind == "card_select" and details.get("preview_showing"):
        # The card choice is complete; confirm the resulting preview even if
        # the UI also offers a back button to undo that choice.
        return next((c for c in candidates if c["kind"] == "confirm_selection"), None)
    if len(candidates) != 1:
        return None
    candidate = candidates[0]
    if candidate["kind"] in ("reward_batch", "use_potion", "play_card"):
        return None

    # One supported candidate need not mean one actual choice: an unbound index,
    # unsupported target, or full potion belt can hide another available action.
    if view.kind == "map":
        if len(details.get("next_options") or []) != 1:
            return None
        if is_rest_destination(candidate):
            return None  # Travel also commits to a campfire option, even on a forced path.
    elif view.kind == "combat":
        hand, potions = view.facts.get("hand"), view.facts.get("potions")
        if (hand is None or potions is None
                or any(c.get("can_play") is not False for c in hand)
                or any(p.get("can_use_in_combat") is not False for p in potions)):
            return None
    elif view.kind == "shop":
        if any(i.get("is_stocked") and i.get("can_afford") for i in details.get("items") or []):
            return None
    else:
        key = {"event": "options", "rest_site": "options", "rewards": "items",
               "treasure": "relics", "card_reward": "cards", "card_select": "cards",
               "relic_select": "relics"}.get(view.kind)
        options = (details.get(key) or []) if key else []
        if view.kind == "event":
            options = [] if details.get("in_dialogue") else [o for o in options if not o["is_locked"]]
        elif view.kind == "rest_site":
            options = [o for o in options if o["is_enabled"]]
        if any(o.get("index") is None for o in options):
            return None
        if (view.kind == "card_select" and candidate["kind"] == "select_card"
                and details.get("screen_type") != "choose"):
            return None  # grid toggles may be unobservable and must not repeat automatically
    return candidate


def build_view(raw: dict) -> ScreenView:
    st = raw.get("state_type") if isinstance(raw.get("state_type"), str) else None
    obs = normalize(raw)
    run = obs["run"]
    floor_key = f"a{run['act']}f{run['floor']}"

    if st in COMBAT_STATE_TYPES:
        if obs["phase"] == PHASE_COMBAT_ENDED:
            v = ScreenView("combat_ended", st, False, False, facts=_common_facts(obs))
        else:
            v = _combat_view(obs, st)
        v.encounter_key = f"{floor_key}:combat"
    elif st == "hand_select":
        v = _hand_select_view(raw, obs)
        v.encounter_key = f"{floor_key}:combat"
    elif st == "game_over":
        hp = obs["player"]["hp"]
        v = ScreenView("game_over", st, False, False, facts=_common_facts(obs),
                       terminal="defeat" if hp is None or hp <= 0 else "run_over_unconfirmed")
    elif st in _ROOM_BUILDERS:
        v = _ROOM_BUILDERS[st](raw, obs)
        v.encounter_key = f"{floor_key}:room"
    else:  # menu / popup / anything unrecognized
        v = ScreenView("menu" if st == "menu" else "unknown", st, False, False, facts=_common_facts(obs))
    if v.in_combat:
        piles = obs["piles"]
        v.limitations.append("piles.draw/discard/exhaust list current pile contents grouped by identical card "
                             "with counts. Draw order is hidden (as in game): which cards are drawn next is unknown "
                             "unless a card or effect reveals it.")
        if piles["draw"] is None:
            v.limitations.append("Draw pile contents are unavailable in this state; only counts may be known.")
    elif v.kind not in ("menu", "unknown", "game_over", "combat_ended"):
        if v.facts.get("deck") is None:
            v.limitations.append("Permanent deck unavailable: this mod build does not expose it. Install the agent "
                                 "mod extension (tools/patch_mod_preview.py); do not assume deck contents.")
        else:
            v.limitations.append("facts.deck is the complete permanent deck grouped by identical card with counts.")
    cap = CAPABILITIES.get(v.kind)
    if cap and cap["status"] == UNSUPPORTED:
        v.unsupported = f"{v.kind}: {cap['notes']}"
    v.fingerprint = "view-" + sha({"st": st, "kind": v.kind, "ready": v.ready, "facts": v.facts,
                                   "candidates": v.candidates, "bindings": v.bindings,
                                   "terminal": v.terminal, "unsupported": v.unsupported})
    return v


# -- combat --------------------------------------------------------------------

def _combat_view(obs: dict, st: str) -> ScreenView:
    ready = obs["phase"] == PHASE_COMBAT_READY
    v = ScreenView("combat", st, ready, True, facts=_combat_facts(obs),
                   combat_round=(obs["combat"] or {}).get("round"))
    v.limitations.append("Card 'effects' fields are a partial text-parser hint; the description is authoritative.")
    if enemy_patterns.active() is None:
        v.limitations.append("Enemy reference move data is not installed (tools/fetch_monster_data.py): "
                             "intent_forecast offsets 2 and 3 are unknown.")
    else:
        v.limitations.append(
            f"intent_forecast offsets 2-3 are predictions from static {enemy_patterns.DATA_VERSION} move-pattern data, "
            "starting at move_pattern.current_move. Their numbers are base values before Strength, Weak, Vulnerable "
            "or other modifiers. The data omits conditional transitions (HP thresholds, phases, deaths, stuns, "
            "player effects). The current move is exact only when position_source is mod_next_move_id.")
    v.limitations.extend([
        "Enemy intents are simultaneous parts of the next enemy move, not successive rounds.",
        "Enemy intent damage numbers are the game's displayed values: they already include every current modifier "
        "on both sides (Strength, Weak, Vulnerable and encounter-specific statuses). Never add a status to them again. "
        "They can change when you play a card: recent_history entries report incoming_damage before and after each "
        "of your actions, and observed_incoming_changes lists every change seen in this encounter.",
        "turn_outlook compares the displayed incoming damage with your Block and with the most Block the plain "
        "'Gain N Block' cards in hand can add for the current energy. It ignores everything listed in its not_counted field.",
        "effect_preview contains game-native current-state damage/block variables for each target. "
        "Player and target status/relic modifiers are already included; do not apply them twice. "
        "This is not a simulation: triggers, status changes between hits, replay, and later actions can change outcomes. "
        "Totals and HP loss marked if_unchanged are conditional, not guaranteed. Re-evaluate after every action.",
    ])
    if any(c.get("combat_previews") is None for c in obs["hand"] or []):
        v.limitations.append("Native combat previews unavailable for some cards. Install the agent preview mod extension; "
                             "untargeted descriptions alone do not establish target-specific damage/block.")
    if not ready:
        return v
    b = _Builder()
    enemies = [e for e in obs["enemies"] or [] if e.get("combat_id") is not None and (e.get("hp") is None or e["hp"] > 0)]
    enemies.sort(key=lambda e: e["combat_id"])
    for card in obs["hand"] or []:
        idx, name, tt = card["index"], card["name"], card["target_type"]
        if card["can_play"] is not True:
            if card["can_play"] is None:
                v.limitations.append(f"Hand card [{idx}] {name}: playability unknown; not offered.")
            continue
        cost = "X" if card["cost_is_x"] else card["cost"]
        details = {"hand_index": idx, "card": name, "cost": cost, "target_type": tt,
                   "description": card["description"]}
        if tt == "AnyEnemy":
            for e in enemies:
                b.add(f"play_{idx}_t{e['combat_id']}", "play_card",
                      f"Play {name} (cost {cost}) targeting {e['name']} #{e['combat_id']} (HP {e['hp']}/{e['max_hp']}, block {e['block']})",
                      {**details, "target_combat_id": e["combat_id"],
                       "effect_preview": action_preview(card, enemies, e)},
                      {"action": "play_card", "card_index": idx, "target": str(e["combat_id"])})
            if not enemies:
                v.limitations.append(f"Hand card [{idx}] {name}: needs an enemy target but none is targetable.")
        elif tt in NO_TARGET_CARD_TYPES:
            b.add(f"play_{idx}", "play_card", f"Play {name} (cost {cost}, {tt})",
                  {**details, "effect_preview": action_preview(card, enemies)},
                  {"action": "play_card", "card_index": idx})
        else:
            v.limitations.append(f"Hand card [{idx}] {name}: target type {tt!r} has no verified execution semantics; not offered.")
    for p in obs["potions"] or []:
        if p.get("slot") is None:
            continue
        if p.get("can_use_in_combat") is not True:
            continue
        base = {"slot": p["slot"], "potion": p["name"], "target_type": p["target_type"], "description": p["description"]}
        if p["target_type"] == "AnyEnemy":
            for e in enemies:
                b.add(f"potion_{p['slot']}_t{e['combat_id']}", "use_potion",
                      f"Use potion '{p['name']}' on {e['name']} #{e['combat_id']}", {**base, "target_combat_id": e["combat_id"]},
                      {"action": "use_potion", "slot": p["slot"], "target": str(e["combat_id"])})
        else:
            b.add(f"potion_{p['slot']}", "use_potion", f"Use potion '{p['name']}' ({p['target_type']})", base,
                  {"action": "use_potion", "slot": p["slot"]})
    _discard_potions(b, obs)
    b.add("end_turn", "end_turn", "End the turn", {}, {"action": "end_turn"}, resolution="end_turn")
    v.candidates, v.bindings = b.candidates, b.bindings
    return v


def _hand_select_view(raw: dict, obs: dict) -> ScreenView:
    hs = raw.get("hand_select") if isinstance(raw.get("hand_select"), dict) else {}
    cards = [c for c in hs.get("cards") or [] if isinstance(c, dict) and _i(c.get("index")) is not None]
    selected = [{"index": _i(c.get("index")), "name": _s(c.get("name"), 120)} for c in hs.get("selected_cards") or []
                if isinstance(c, dict)]
    facts = _combat_facts(obs)
    facts["selection"] = {"mode": _s(hs.get("mode"), 40), "prompt": _s(hs.get("prompt"), 300),
                          "selectable_cards": [{"index": c["index"], "name": _s(c.get("name"), 120),
                                                "type": _s(c.get("type"), 40), "cost": _s(c.get("cost"), 8),
                                                "description": _s(c.get("description"))} for c in cards],
                          "selected_cards": selected,
                          "can_confirm": hs.get("can_confirm") if isinstance(hs.get("can_confirm"), bool) else None}
    v = ScreenView("hand_select", "hand_select", True, True, facts=facts,
                   combat_round=(obs["combat"] or {}).get("round"))
    b = _Builder()
    for c in cards:
        b.add(f"hand_select_{c['index']}", "combat_select_card",
              f"Select {c.get('name')} for: {hs.get('prompt') or 'the current prompt'}",
              {"index": c["index"], "card": c.get("name")}, {"action": "combat_select_card", "card_index": c["index"]})
    if hs.get("can_confirm") is True:
        b.add("hand_select_confirm", "combat_confirm_selection", "Confirm the current hand selection", {},
              {"action": "combat_confirm_selection"})
    v.candidates, v.bindings = b.candidates, b.bindings
    return v


# -- rooms -----------------------------------------------------------------------

def _room(kind, raw, obs, screen_facts, ready=True) -> tuple[ScreenView, _Builder]:
    f = _common_facts(obs)
    f["screen_details"] = screen_facts
    return ScreenView(kind, raw.get("state_type"), ready, False, facts=f), _Builder()


def _finish(v: ScreenView, b: _Builder, obs: dict, potions=True, potion_use_note=True) -> ScreenView:
    if potions and v.ready:
        _discard_potions(b, obs)
        if obs.get("potions"):
            v.limitations.append(
                "Potion use outside combat is not offered: the API does not distinguish combat-only from any-time "
                "potions." if potion_use_note else
                "No other potion use is offered outside combat: the API does not distinguish combat-only from "
                "any-time potions.")
    v.candidates, v.bindings = b.candidates, b.bindings
    return v


# Quest cards: cards a room gives that are not for fights and pay in a later room. The mod reports one as a reward
# of type special_card with only "Add <name> to your deck.", and the event that leads to it as "Fight to obtain the
# Key.". Seen live 2026-12-08 (traces/20261207T174818Z-75d23c, floor 22): the model chose the fight for the Lantern
# Key, won it, and left the Key behind as a card whose "text and keywords are unknown". ``card_text`` and the
# options quoted in ``pays_with`` are the game's own English text, read from v0.113.1's data file; nothing else is
# claimed about a card.
QUEST_CARDS = {
    "Lantern Key": {
        "card_text": "Unlocks a special event in the next Act.",
        "pays_with": "The event it unlocks is War Historian Repy, whose two options each spend the Key (game text): "
                     "'Unlock the Cage: Lose Lantern Key. Obtain History Course.' (a relic), or 'Unlock the Chest: "
                     "Lose Lantern Key. Procure 2 random Potions. Obtain 2 random Relics.'"},
    "Spoils Map": {"card_text": "Marks a site of extra Gold in the next Act."},
    "Byrdonis Egg": {"card_text": "Can be hatched at a Rest Site."},
}
_QUEST_REWARD = re.compile(r"^Add (.+?) to your deck\.?$")
_QUEST_EVENTS = {"THE_LANTERN_KEY": "Lantern Key"}     # event_id -> the quest card its fight is fought for


def quest_card(name) -> dict | None:
    """What a quest card does, as the model is shown it; None for any other card."""
    entry = QUEST_CARDS.get(str(name or "").strip())
    if not entry:
        return None
    return {"name": str(name).strip(), "card_text": entry["card_text"],
            **({"pays_with": entry["pays_with"]} if entry.get("pays_with") else {}),
            "note": "A quest card: its text has no effect in a fight, and it stays in the deck until the room that "
                    "uses it. It is the reward the fight or event that offers it was entered for."}


def _quest_line(quest: dict) -> str:
    return (f"{quest['name']} is a quest card (game text: '{quest['card_text']}'). "
            + (quest["pays_with"] + " " if quest.get("pays_with") else ""))


def _rewards(raw, obs):
    r = raw.get("rewards") if isinstance(raw.get("rewards"), dict) else {}
    items = [{"index": _i(x.get("index")), "type": _s(x.get("type"), 40), "description": _s(x.get("description")),
              "gold_amount": _i(x.get("gold_amount")), "potion_name": _s(x.get("potion_name"), 120),
              "potion_description": _s(x.get("potion_description"))}
             for x in r.get("items") or [] if isinstance(x, dict)]
    for x in items:
        found = _QUEST_REWARD.match(x["description"] or "") if x["type"] == "special_card" else None
        quest = quest_card(found.group(1)) if found else None
        if quest:
            x["quest_card"] = quest
    v, b = _room("rewards", raw, obs, {"items": items, "can_proceed": r.get("can_proceed")})
    for x in items:
        if x["index"] is None:
            continue
        quest = x.get("quest_card")
        b.add(f"reward_{x['index']}", "claim_reward", f"Claim reward: {x['description'] or x['type']}"
              + (f" ({quest['name']}: {quest['card_text']})" if quest else ""), x,
              {"action": "claim_reward", "index": x["index"]})
        if quest:
            v.limitations.append(_quest_line(quest) + "It is what the fight or event before this screen was entered "
                                 "for: leaving it behind gives that reward up, and gains only one card fewer in "
                                 "the deck until the room that uses it.")
    if r.get("can_proceed") is True:
        b.add("proceed", "proceed", "Leave the rewards screen (unclaimed rewards are left behind)", {}, {"action": "proceed"})
    gold = [c for c in b.candidates if c["kind"] == "claim_reward" and c["details"]["type"] == "gold"]
    if gold:
        # Only gold precedes the final action: other rewards may open a picker.
        tails = [c for c in b.candidates if c not in gold]
        if len(gold) > 1:
            tails.append(None)
        for tail in tails:
            steps = gold + ([tail] if tail else [])
            aid = "collect_gold_then_" + (tail["action_id"] if tail else "finish")
            b.add(aid, "reward_batch", "Collect all gold; then " + (tail["description"] if tail else "stay on rewards"),
                  {"steps": [{"action_id": c["action_id"], "description": c["description"], "details": c["details"]}
                             for c in steps]}, None)
            b.bindings[aid] = {"steps": [c["action_id"] for c in steps], "resolution": "reward_batch"}
    return _finish(v, b, obs)


def _card_info(c):
    return {"index": _i(c.get("index")), "id": _s(c.get("id"), 80), "name": _s(c.get("name"), 120),
            "type": _s(c.get("type"), 40), "cost": _s(c.get("cost"), 8), "rarity": _s(c.get("rarity"), 40),
            # the Regent's second cost; the mod sends it only for a card that has one
            **({"star_cost": str(c["star_cost"])[:8]} if isinstance(c.get("star_cost"), (int, str))
               and not isinstance(c.get("star_cost"), bool) else {}),
            "is_upgraded": c.get("is_upgraded") if isinstance(c.get("is_upgraded"), bool) else None,
            "description": _s(c.get("description"))}


def _copies(deck, card_id) -> dict:
    """How many of an offered card the permanent deck holds (upgraded copies included), as the fields a card
    reward and a shop card carry; the counts are None when the deck is not observed."""
    owned = deck.count(_id(card_id)) if deck is not None and _id(card_id) else None
    return {"owned_copies": owned, "copies_after_pick": owned + 1 if owned is not None else None,
            "is_duplicate": owned > 0 if owned is not None else None, "tags": ["duplicate"] if owned else []}


def _copy_warning(c) -> str:
    return (f" [DUPLICATE: {c['owned_copies']} already in deck; would be copy {c['copies_after_pick']}]"
            if c.get("is_duplicate") else "")


def _card_reward(raw, obs):
    r = raw.get("card_reward") if isinstance(raw.get("card_reward"), dict) else {}
    cards = [_card_info(c) for c in r.get("cards") or [] if isinstance(c, dict)]
    deck = _deck_ids(obs.get("deck"))
    for c in cards:
        c.update(_copies(deck, c["id"]))
    v, b = _room("card_reward", raw, obs, {"cards": cards, "can_skip": r.get("can_skip")})
    for c in cards:
        if c["index"] is not None:
            warning = _copy_warning(c)
            b.add(f"take_card_{c['index']}", "select_card_reward", f"Add {c['name']} to the deck{warning}", c,
                  {"action": "select_card_reward", "card_index": c["index"]})
    if r.get("can_skip") is True:
        b.add("skip_card_reward", "skip_card_reward", "Skip this card reward", {}, {"action": "skip_card_reward"})
    return _finish(v, b, obs, potions=False)


def _pt(p):
    return {"col": _i(p.get("col")), "row": _i(p.get("row")), "type": _s(p.get("type"), 40)} if isinstance(p, dict) else None


def _map_details(m):
    opts = []
    for o in m.get("next_options") or []:
        if isinstance(o, dict):
            opts.append({**_pt(o), "index": _i(o.get("index")),
                         "leads_to": [_pt(c) for c in o.get("leads_to") or []]})
    nodes = [{**_pt(n), "children": [c for c in n.get("children") or [] if isinstance(c, list)]}
             for n in m.get("nodes") or [] if isinstance(n, dict)]
    bosses = [{"id": _s(x.get("id"), 120), "name": _s(x.get("name"), 120), "col": _i(x.get("col")), "row": _i(x.get("row"))}
              for x in m.get("bosses") or [] if isinstance(x, dict)]
    return {"current_position": _pt(m.get("current_position")),
            "visited": [_pt(x) for x in m.get("visited") or []],
            "next_options": opts, "nodes": nodes, "bosses": bosses}


def _preview_map(m):
    """Map seen from a non-map screen: first nodes come from the graph, not travel buttons.

    Starts from the current position, else the parentless starting point. Indices are
    None because these nodes cannot be travelled to from the current screen.
    """
    details = _map_details(m)
    nodes = {(n["col"], n["row"]): n for n in details["nodes"]}
    here = details["current_position"]
    start = (here["col"], here["row"]) if here else None
    if start not in nodes:
        children = {tuple(c) for n in details["nodes"] for c in n["children"] if len(c) == 2}
        roots = [k for k in nodes if k not in children]
        start = min(roots, key=lambda k: (k[1] if k[1] is not None else 0)) if len(roots) >= 1 else None
    first = [nodes[tuple(c)] for c in (nodes[start]["children"] if start in nodes else []) if tuple(c) in nodes]
    details["next_options"] = [{"col": n["col"], "row": n["row"], "type": n["type"], "index": None,
                                "leads_to": [], "preview": True} for n in sorted(first, key=lambda n: n["col"] or 0)]
    details["preview_from"] = list(start) if start else None
    return details


def _map(raw, obs):
    m = raw.get("map") if isinstance(raw.get("map"), dict) else {}
    details = _map_details(m)
    opts = details["next_options"]
    v, b = _room("map", raw, obs, details, ready=bool(opts))
    for o in opts:
        if o["index"] is not None:
            b.add(f"map_{o['index']}", "choose_map_node",
                  f"Travel to {o['type']} at column {o['col']}, row {o['row']}", o,
                  {"action": "choose_map_node", "index": o["index"]})
    return _finish(v, b, obs)


def _event(raw, obs):
    e = raw.get("event") if isinstance(raw.get("event"), dict) else {}
    opts = [{"index": _i(o.get("index")), "title": _s(o.get("title"), 200), "description": _s(o.get("description")),
             "is_locked": o.get("is_locked") is True, "is_proceed": o.get("is_proceed") is True,
             "was_chosen": o.get("was_chosen") is True, "relic_name": _s(o.get("relic_name"), 120),
             "relic_description": _s(o.get("relic_description"))}
            for o in e.get("options") or [] if isinstance(o, dict)]
    # Preserve stable option IDs when a mod build exposes them. Existing builds
    # provide titles only; the statistics adapter then requires an exact match.
    for option, raw_option in zip(opts, (o for o in e.get("options") or [] if isinstance(o, dict))):
        option_id = _s(raw_option.get("option_id"), 120)
        if option_id:
            option["option_id"] = option_id
    # The mod can report a dialogue that is over: at the act 2 ancient Tezcatara it kept in_dialogue true with the
    # three relic options already on screen, and advancing changed nothing. Options that can be chosen win.
    in_dialogue = (e.get("in_dialogue") is True
                   and not any(o["index"] is not None and not o["is_locked"] and not o["is_proceed"] for o in opts))
    details = {"event_id": _s(e.get("event_id"), 80), "event_name": _s(e.get("event_name"), 120),
               "is_ancient": e.get("is_ancient") if isinstance(e.get("is_ancient"), bool) else None,
               "in_dialogue": in_dialogue, "body": _s(e.get("body"), 2000), "options": opts}
    if details["is_ancient"] and isinstance(e.get("agent_map"), dict):
        details["map"] = _preview_map(e["agent_map"])  # patched mod only; read-only planning view
    quest = quest_card(_QUEST_EVENTS.get(details["event_id"] or ""))
    if quest:
        details["quest_card"] = quest
    v, b = _room("event", raw, obs, details, ready=in_dialogue or bool(opts))
    if quest:
        v.limitations.append(f"What this event's fight is fought for: the card {quest['name']}. " + _quest_line(quest)
                             + "After the fight it is a reward to claim (\"Add " + quest["name"] + " to your "
                             "deck.\"). Choose the fight only if you mean to claim it; the fight's HP is otherwise "
                             "spent for an ordinary card reward.")
    if in_dialogue:
        b.add("advance_dialogue", "advance_dialogue", "Advance the dialogue", {}, {"action": "advance_dialogue"})
    else:
        for o in opts:
            if o["index"] is None or o["is_locked"]:
                continue
            b.add(f"event_{o['index']}", "choose_event_option", f"Choose: {o['title']}", o,
                  {"action": "choose_event_option", "index": o["index"]})
    return _finish(v, b, obs)


def _rest(raw, obs):
    r = raw.get("rest_site") if isinstance(raw.get("rest_site"), dict) else {}
    opts = [{"index": _i(o.get("index")), "id": _s(o.get("id"), 40), "name": _s(o.get("name"), 120),
             "description": _s(o.get("description")), "is_enabled": o.get("is_enabled") is True}
            for o in r.get("options") or [] if isinstance(o, dict)]
    available = [o for o in opts if o["index"] is not None and o["is_enabled"]]
    can_proceed = r.get("can_proceed") is True
    v, b = _room("rest_site", raw, obs, {"options": opts, "can_proceed": r.get("can_proceed")},
                 ready=bool(available) or can_proceed)
    for o in available:
        b.add(f"rest_{o['index']}", "choose_rest_option", f"Rest site: {o['name']}", o,
              {"action": "choose_rest_option", "index": o["index"]})
    if can_proceed:
        b.add("proceed", "proceed", "Leave the rest site", {}, {"action": "proceed"})
    v.limitations.append(CAPABILITIES["rest_site"]["notes"])
    return _finish(v, b, obs)


_SHOP_KEYS = ("category", "price", "is_stocked", "can_afford", "on_sale", "card_id", "card_name", "card_type",
              "card_cost", "card_rarity", "card_description", "relic_id", "relic_name", "relic_description",
              "potion_id", "potion_name", "potion_description")


def _fake_merchant(raw, obs):
    """The event 'The Merchant???' is played as a shop: the mod reports it as ``fake_merchant`` with the same item
    fields under ``fake_merchant.shop``, and takes the shop's own ``shop_purchase`` and ``proceed`` (read from the
    mod build's strings; the state seen live 2026-12-06, Necrobinder act 2 floor 28, six relics, where the run
    stopped as an unsupported screen)."""
    fm = raw.get("fake_merchant") if isinstance(raw.get("fake_merchant"), dict) else {}
    shop = dict(fm["shop"]) if isinstance(fm.get("shop"), dict) else {}
    if fm.get("started_fight") is True:
        shop.pop("error", None)     # the merchant was fought and beaten: nothing is for sale, the room is left
    elif isinstance(fm.get("error"), str):
        shop.setdefault("error", fm["error"])
    return _shop(raw, obs, shop, event={"event_id": _s(fm.get("event_id"), 80), "event_name": _s(fm.get("event_name"), 120),
                                        "merchant_defeated": fm.get("started_fight") is True, "note": _FAKE_MERCHANT_NOTE})


def _shop(raw, obs, s=None, event=None):
    if s is None:
        s = raw.get("shop") if isinstance(raw.get("shop"), dict) else {}
    items, deck = [], _deck_ids(obs.get("deck"))
    for x in s.get("items") or []:
        if isinstance(x, dict):
            it = {"index": _i(x.get("index"))}
            for k in _SHOP_KEYS:
                val = x.get(k)
                it[k] = val if isinstance(val, (int, bool)) or val is None else _s(val)
            if it["category"] == "card":
                # A card for sale is marked like a card reward. Seen live 2026-12-05 (traces/20261205T144910Z-4c1d5e,
                # floor 46): a second Pagestorm and a third Grave Warden were bought from a shop that said of neither
                # that the deck held it.
                it.update(_copies(deck, it["card_id"]))
            items.append(it)
    not_ready = isinstance(s.get("error"), str)
    details = {"items": items, "can_proceed": s.get("can_proceed")}
    if event:
        details["event"] = event
    v, b = _room("shop", raw, obs, details, ready=not not_ready)
    slots, potions = obs["max_potion_slots"], obs["potions"]
    potions_full = slots is not None and potions is not None and len(potions) >= slots
    for it in items:
        if it["index"] is None or it["is_stocked"] is not True or it["can_afford"] is not True:
            continue
        if it["category"] == "potion" and potions_full:
            continue
        label = it["card_name"] or it["relic_name"] or it["potion_name"] or it["category"]
        b.add(f"buy_{it['index']}", "shop_purchase",
              f"Buy {it['category']} '{label}' for {it['price']} gold{_copy_warning(it)}", it,
              {"action": "shop_purchase", "index": it["index"]}, resolution=f"shop:{it['index']}")
    # Reading a regular shop opens its inventory and can disable the room's
    # proceed button. The mod's proceed action closes that inventory first.
    if not not_ready:
        if not event:
            throwable = s.get("throwable_potion_slots")
            _merchant_throws(b, obs, throwable if isinstance(throwable, list) else None)
        b.add("proceed", "proceed", "Leave the event" if event else "Leave the shop", {}, {"action": "proceed"})
    v.shop_stock = [(it["index"], it["is_stocked"]) for it in items]
    v.limitations.append(CAPABILITIES["fake_merchant" if event else "shop"]["notes"])
    if potions_full:
        v.limitations.append("Potion slots are full. A potion purchase requires a free slot.")
    throws = [c for c in b.candidates if c["kind"] == "throw_potion"]
    if throws:
        total = sum(c["details"]["gold"] for c in throws)
        gold = (obs.get("player") or {}).get("gold")
        reach = [it for it in items if it["is_stocked"] is True and type(it.get("price")) is int
                 and type(gold) is int and gold < it["price"] <= gold + total]
        names = ", ".join(f"{it['card_name'] or it['relic_name'] or it['potion_name'] or 'card removal'} "
                          f"({it['price']} gold)" for it in reach)
        v.limitations.append(
            "A HELD FOUL POTION CAN BE THROWN AT THE MERCHANT HERE: "
            + "; ".join(f"{c['action_id']} gives {c['details']['gold']} gold" for c in throws)
            + ". The gold counts like any other in this visit's one spending decision. Items priced above the "
            "current gold are not offered until the gold is there: throw first, and the shop is shown again with "
            "everything the new gold can buy."
            + (f" Stocked here and within reach only after throwing: {names}." if names
               else " Nothing stocked here is out of reach now and within reach after throwing.")
            + " Kept, the potion stays for a later Merchant.")
    return _finish(v, b, obs, potion_use_note=not throws)


def _card_select(raw, obs):
    cs = raw.get("card_select") if isinstance(raw.get("card_select"), dict) else {}
    stype = _s(cs.get("screen_type"), 60)
    cards = [_card_info(c) for c in cs.get("cards") or [] if isinstance(c, dict)]
    preview = [_card_info(c) for c in cs.get("preview_cards") or [] if isinstance(c, dict)]
    details = {"screen_type": stype, "prompt": _s(cs.get("prompt"), 300), "cards": cards,
               "preview_showing": cs.get("preview_showing") is True, "preview_cards": preview,
               "can_confirm": cs.get("can_confirm"), "can_cancel": cs.get("can_cancel"),
               "can_skip": cs.get("can_skip")}
    v, b = _room("card_select", raw, obs, details)
    if stype == "transform" and details["preview_showing"]:
        # These UI samples cycle while waiting for confirmation (observed with
        # Astrolabe). They are not committed cards and must not keep readiness,
        # resolution, and fresh-binding checks from settling on the confirm.
        details["preview_cards"] = []
        v.limitations.append("Transform preview cards change while awaiting confirmation and are omitted; "
                             "the resulting cards are unknown until the selection is confirmed.")
    if obs["combat"] is not None:  # a picker opened during a fight (potion, card effect): the fight is still on
        v.facts["combat_context"] = {"label": "THIS PICKER IS OPEN DURING A COMBAT; current combat state",
                                     **{k: val for k, val in _combat_facts(obs).items()
                                        if k in ("combat", "hand", "piles", "enemies", "turn_outlook")}}
    choose = stype == "choose"
    if not details["preview_showing"]:
        for c in cards:
            if c["index"] is None:
                continue
            verb = "Choose" if choose else "Toggle selection of"
            b.add(f"select_card_{c['index']}", "select_card", f"{verb} {c['name']}", c,
                  {"action": "select_card", "index": c["index"]}, resolution="change" if choose else "toggle")
    if not choose and cs.get("can_confirm") is True:
        b.add("confirm_selection", "confirm_selection", "Confirm the current selection", {}, {"action": "confirm_selection"})
    if cs.get("can_cancel") is True:
        b.add("cancel_selection", "cancel_selection",
              "Skip this choice" if choose else ("Cancel the preview" if details["preview_showing"] else "Close/cancel this selection"),
              {}, {"action": "cancel_selection"})
    if not choose:
        v.limitations.append("This grid does not expose which cards are currently selected; selecting a selected "
                             "card deselects it. Toggles you sent are listed in recent_history.")
    return _finish(v, b, obs, potions=False)


def _relic_select(raw, obs):
    r = raw.get("relic_select") if isinstance(raw.get("relic_select"), dict) else {}
    relics = [{"index": _i(x.get("index")), "id": _s(x.get("id"), 80), "name": _s(x.get("name"), 120),
               "rarity": _s(x.get("rarity"), 40), "description": _s(x.get("description"))}
              for x in r.get("relics") or [] if isinstance(x, dict)]
    v, b = _room("relic_select", raw, obs, {"prompt": _s(r.get("prompt"), 300), "relics": relics,
                                            "can_skip": r.get("can_skip")})
    for x in relics:
        if x["index"] is not None:
            b.add(f"relic_{x['index']}", "select_relic", f"Take relic {x['name']}", x,
                  {"action": "select_relic", "index": x["index"]})
    if r.get("can_skip") is True:
        b.add("skip_relic", "skip_relic_selection", "Skip the relic choice", {}, {"action": "skip_relic_selection"})
    return _finish(v, b, obs, potions=False)


def _bundle_select(raw, obs):
    """Choose one of several packs of cards (Neow's Scroll Boxes). A pick opens a preview with Confirm and Back."""
    r = raw.get("bundle_select") if isinstance(raw.get("bundle_select"), dict) else {}
    bundles = [{"index": _i(x.get("index")),
                "cards": [_card_info(c) for c in x.get("cards") or [] if isinstance(c, dict)]}
               for x in r.get("bundles") or [] if isinstance(x, dict)]
    preview = r.get("preview_showing") is True
    v, b = _room("bundle_select", raw, obs, {"prompt": _s(r.get("prompt"), 300), "bundles": bundles,
                                             "preview_showing": preview, "can_confirm": r.get("can_confirm"),
                                             "can_cancel": r.get("can_cancel")})
    if preview:
        if r.get("can_confirm") is True:
            b.add("confirm_bundle", "confirm_bundle_selection", "Confirm the chosen pack", {},
                  {"action": "confirm_bundle_selection"})
        if r.get("can_cancel") is True:
            b.add("cancel_bundle", "cancel_bundle_selection", "Go back to the packs", {},
                  {"action": "cancel_bundle_selection"})
    else:
        for x in bundles:
            if x["index"] is not None:
                names = ", ".join(str(c["name"]) for c in x["cards"]) or "unknown cards"
                b.add(f"bundle_{x['index']}", "select_bundle", f"Take the pack: {names} (all of its cards are added)", x,
                      {"action": "select_bundle", "index": x["index"]})
    return _finish(v, b, obs, potions=False)


def _crystal_sphere(raw, obs):
    """The Crystal Sphere minigame. Every tile is hidden and alike, so there is nothing to judge: one step at a
    time is offered, which the coordinator sends as forced progress. Reveal around the clickable tile nearest the
    middle with the tool the game has selected, and leave once the game allows it."""
    r = raw.get("crystal_sphere") if isinstance(raw.get("crystal_sphere"), dict) else {}
    cells = [(c["x"], c["y"]) for c in r.get("clickable_cells") or []
             if isinstance(c, dict) and type(c.get("x")) is int and type(c.get("y")) is int]
    leave = r.get("can_proceed") is True
    revealed = r.get("revealed_items") if isinstance(r.get("revealed_items"), list) else []
    v, b = _room("crystal_sphere", raw, obs,
                 {"divinations": _s(r.get("divinations_left_text"), 80), "tool": _s(r.get("tool"), 20),
                  "revealed_items": [_s(str(x), 200) for x in revealed[:20]], "can_proceed": leave},
                 ready=leave or bool(cells))
    if leave:
        b.add("proceed", "proceed", "Leave the Crystal Sphere", {}, {"action": "crystal_sphere_proceed"})
    elif cells:
        mid_x, mid_y = ((_i(r.get("grid_width")) or 11) - 1) / 2, ((_i(r.get("grid_height")) or 11) - 1) / 2
        x, y = min(cells, key=lambda c: (abs(c[0] - mid_x) + abs(c[1] - mid_y), c))
        b.add("reveal", "crystal_sphere_click_cell", f"Reveal the tiles around ({x}, {y})", {"x": x, "y": y},
              {"action": "crystal_sphere_click_cell", "x": x, "y": y})
    return _finish(v, b, obs, potions=False)


def _treasure(raw, obs):
    t = raw.get("treasure") if isinstance(raw.get("treasure"), dict) else {}
    relics = [{"index": _i(x.get("index")), "id": _s(x.get("id"), 80), "name": _s(x.get("name"), 120),
               "rarity": _s(x.get("rarity"), 40), "description": _s(x.get("description"))}
              for x in t.get("relics") or [] if isinstance(x, dict)]
    # Nothing to take and no way out yet: the chest is still opening. An empty chest (Silver Crucible empties the
    # first one) reports just {"can_proceed": false}, with no message, for some seconds; seen live 2026-12-08
    # (traces/20261208T093834Z-9d5226, 7 s), where it was read as a ready screen without actions and the
    # session stopped.
    opening = not relics and t.get("can_proceed") is not True
    v, b = _room("treasure", raw, obs, {"relics": relics, "can_proceed": t.get("can_proceed")}, ready=not opening)
    for x in relics:
        if x["index"] is not None:
            b.add(f"treasure_{x['index']}", "claim_treasure_relic", f"Take relic {x['name']}", x,
                  {"action": "claim_treasure_relic", "index": x["index"]})
    if t.get("can_proceed") is True:
        b.add("proceed", "proceed", "Leave the treasure room", {}, {"action": "proceed"})
    return _finish(v, b, obs)


def _unsupported(kind):
    def f(raw, obs):
        return ScreenView(kind, raw.get("state_type"), False, False, facts=_common_facts(obs))
    return f


_ROOM_BUILDERS = {
    "rewards": _rewards, "card_reward": _card_reward, "map": _map, "event": _event, "rest_site": _rest,
    "shop": _shop, "card_select": _card_select, "relic_select": _relic_select, "treasure": _treasure,
    "bundle_select": _bundle_select, "crystal_sphere": _crystal_sphere,
    "fake_merchant": _fake_merchant, "overlay": _unsupported("overlay"),
}


def capability_table() -> list[dict]:
    return [{"screen": k, "status": v["status"], "live_validated": False, "actions": v["actions"], "notes": v["notes"]}
            for k, v in CAPABILITIES.items()]
