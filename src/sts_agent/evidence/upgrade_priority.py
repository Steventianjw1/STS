"""The cards an upgrade can go to on this screen, as rows the upgrade evidence is attached to.

``expert_stats`` adds what each upgrade changes (the card catalog), the owner's notes and the best players'
notes. No upgrade statistics are read: how often players upgraded a card is not shown to the model.
"""
from __future__ import annotations

from .expert_stats import _id


def build_upgrade_evidence(view):
    """One row per card an upgrade could go to: the offered cards at a reward or shop, else the deck's cards,
    each with its action identifiers and whether it is upgraded already."""
    deck = view.facts.get("deck")
    result = {"tool": "get_card_upgrade_priority", "schema_version": 2, "status": "unavailable", "cards": [],
              "label": "WHAT AN UPGRADE CHANGES, CARD BY CARD, WITH THE OWNER'S AND THE BEST PLAYERS' NOTES; "
                       "evidence to weigh, not a ranking",
              "limitations": ["upgrade_effect comes from the card catalog of the newest game build: trust the kind "
                              "and size of each change and read absolute numbers from your own card's text.",
                              "A card without upgrade_effect has an unknown upgrade, not a worthless one."]}
    if view.kind in ("card_reward", "shop"):
        entries = []
        for c in view.candidates:
            d = c["details"]
            cid = d.get("id") if c["kind"] == "select_card_reward" else d.get("card_id") if c["kind"] == "shop_purchase" else None
            if cid:
                entries.append({"id": cid, "is_upgraded": d.get("is_upgraded"), "action_id": c["action_id"]})
    else:
        entries = deck if isinstance(deck, list) else []
        if not isinstance(deck, list):
            result["reason"] = "observed_permanent_deck_unknown"
    for entry in entries:
        cid = _id(entry.get("id"))
        upgraded = entry.get("upgraded", entry.get("is_upgraded"))
        card = {"id": cid, "count": entry.get("count", 1), "upgraded": upgraded,
                "action_ids": [entry["action_id"]] if "action_id" in entry else [c["action_id"] for c in view.candidates
                               if c["kind"] in ("select_card", "select_card_reward", "shop_purchase")
                               and _id(c["details"].get("id") or c["details"].get("card_id")) == cid
                               and (upgraded is None or c["details"].get("is_upgraded") is None
                                    or c["details"]["is_upgraded"] == upgraded)]}
        if upgraded is True:
            card["status"] = "already_upgraded"
        elif not cid:
            card.update({"status": "unavailable", "reason": "unmatched_card_id"})
        result["cards"].append(card)
    return result
