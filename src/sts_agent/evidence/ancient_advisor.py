"""Ancient offers: each option's relic effects compared with the current deck and state.

Evidence only; the model chooses. Effects are text-derived from the Spire Codex relic
catalog with explicit patterns. Expert behaviour comes from indexed Spire Codex runs of
the selected cohort (offer-conditioned: take rates, head-to-head, similar situations).
"""
from __future__ import annotations

import re


_NUM = r"(\d+)"
EFFECT_PATTERNS = (  # (tag, regex on the rendered, tag-stripped description, lower case)
    ("removes_cards", r"remove " + _NUM + r" cards? from your deck"),
    ("removes_cards", r"remove (a) card from your deck"),
    ("hp_loss", r"lose " + _NUM + r" hp"),
    ("max_hp_gain", r"gain " + _NUM + r" max hp"),
    ("max_hp_gain", r"raise your max hp by " + _NUM),
    ("max_hp_loss", r"lose " + _NUM + r" max hp"),
    ("gold_gain", r"gain " + _NUM + r" gold"),
    ("gold_loss", r"lose " + _NUM + r" gold"),
    ("upgrades", r"upgrade " + _NUM + r" (?:random )?cards?"),
    ("transforms", r"transform " + _NUM + r" cards?"),
    ("adds_cards", r"add " + _NUM + r" .{0,60}?to your deck"),
    ("adds_curse", r"(curse)"),
    ("potions", r"(potion)"),
    ("enchants", r"(enchant)"),
    ("heal", r"heal " + _NUM),
)


def _plain(text):
    return " ".join(re.sub(r"\[[^\]]*\]|<[^>]*>", "", text or "").split()).lower()


def relic_effects(relic):
    """Text-derived tags with amounts where the pattern captures a number."""
    text = _plain(relic.get("description"))
    tags = {}
    for tag, pattern in EFFECT_PATTERNS:
        m = re.search(pattern, text)
        if m and tag not in tags:
            value = m.group(1)
            tags[tag] = int(value) if value.isdigit() else (1 if value == "a" else True)
    tags["upon_pickup"] = "upon pickup" in text
    return tags


def deck_facts(deck, cards):
    """Counts the advice compares against; None when the permanent deck is not observed."""
    if not isinstance(deck, list):
        return None
    out = {"size": 0, "starter_cards": 0, "curses": 0, "upgradable": 0, "attacks": 0, "skills": 0,
           "powers": 0, "unknown_card_ids": []}
    for entry in deck:
        count = entry.get("count", 1)
        out["size"] += count
        cid = re.sub(r"^CARD\.", "", str(entry.get("id", "")).upper())
        card = cards.get(cid)
        if card is None:
            out["unknown_card_ids"].append(entry.get("id"))
            continue
        if card.get("rarity") == "Basic":
            out["starter_cards"] += count
        if card.get("type") == "Curse" or card.get("rarity") == "Curse":
            out["curses"] += count
        if entry.get("upgraded", entry.get("is_upgraded")) is not True and card.get("upgrade"):
            out["upgradable"] += count
        for kind, key in (("Attack", "attacks"), ("Skill", "skills"), ("Power", "powers")):
            if card.get("type") == kind:
                out[key] += count
    return out


def state_comparison(effects, deck, *, hp, max_hp, gold, expert_marks):
    """Concrete before/after numbers for each effect against the current state."""
    out = {}
    if "removes_cards" in effects and deck:
        n = effects["removes_cards"] if isinstance(effects["removes_cards"], int) else 1
        out["removal"] = {"cards_removed": n, "starter_or_curse_cards_in_deck": deck["starter_cards"] + deck["curses"],
                          "deck_size_after": deck["size"] - n}
    if max_hp and hp is not None:
        loss = effects.get("hp_loss") if isinstance(effects.get("hp_loss"), int) else 0
        gain = effects.get("max_hp_gain") if isinstance(effects.get("max_hp_gain"), int) else 0
        drop = effects.get("max_hp_loss") if isinstance(effects.get("max_hp_loss"), int) else 0
        if loss or gain or drop:
            new_max = max_hp + gain - drop
            new_hp = max(0, min(new_max, hp - loss + gain))
            out["hp"] = {"hp_before_pct": round(hp / max_hp * 100, 1), "hp_after": new_hp, "max_hp_after": new_max,
                         "hp_after_pct": round(new_hp / new_max * 100, 1) if new_max else None,
                         "expert_marks": expert_marks.get("hp")}
    if gold is not None and ("gold_gain" in effects or "gold_loss" in effects):
        delta = (effects.get("gold_gain") or 0) - (effects.get("gold_loss") or 0)
        out["gold"] = {"gold_after": gold + (delta if isinstance(delta, int) else 0),
                       "expert_marks": expert_marks.get("gold")}
    if "upgrades" in effects and deck:
        out["upgrades"] = {"upgrades": effects["upgrades"], "upgradable_cards_in_deck": deck["upgradable"]}
    if "transforms" in effects and deck:
        out["transforms"] = {"transforms": effects["transforms"], "starter_cards_in_deck": deck["starter_cards"]}
    return out


def labels(options):
    """Descriptive labels (what an option is most of); never a ranking."""
    def best(label, key, positive=True):
        scored = [(key(o), o) for o in options if key(o) is not None]
        scored = [(v, o) for v, o in scored if (v > 0 if positive else True)]
        if scored:
            top = max(v for v, _ in scored)
            for v, o in scored:
                if v == top:
                    o.setdefault("labels", []).append(label)
    best("largest_hp_cost", lambda o: o["effects"].get("hp_loss") if isinstance(o["effects"].get("hp_loss"), int) else None)
    best("removes_most_cards", lambda o: o["effects"].get("removes_cards") if isinstance(o["effects"].get("removes_cards"), int) else None)
    best("safest_route_outlook",
         lambda o: -x if (x := (o.get("route_outlook") or {}).get("lowest_death_risk_before_boss_pct")) is not None else None,
         positive=False)
    best("best_boss_arrival_outlook",
         lambda o: (o.get("route_outlook") or {}).get("best_expected_boss_arrival_hp_pct"), positive=False)
