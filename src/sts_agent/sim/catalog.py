"""The game's English text for what the simulator names by id: cards, relics, potions, powers, monsters, events.

The simulator knows a card as ``BASH`` with a cost and a damage number. The mod shows the agent a name, a type, a
rarity and the sentence on the card, so those are read here from Spire Mentor's source checkout:

* the game's own localization for the build being simulated (``sts2-pycli/localization_eng_<build>``): every
  title, and every description as the game's template ("Deal {Damage:diff()} damage.");
* the numbers a template needs. Cost, damage, Block, Star cost and keywords are asked of the simulator itself,
  for the build being simulated, plain and upgraded. Every other number ("Apply 2 Vulnerable") comes from
  Mentor's extract of the game's card data, which is of build v0.107.1 (``wiki_cards.json``).

So a card's wording, cost, damage and Block are those of the simulated build, while a secondary number of a
card that changed after v0.107.1 can be the old one, and one of a card added later is shown as "?" (``stale``
and ``unknown`` in ``coverage``). Relic and potion sentences come from the same v0.107.1 extract where it has
them, else from the build's template.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

_BBCODE = re.compile(r"\[/?[A-Za-z_]+(?:[=:][^\]]*)?\]")
_UNKNOWN = "?"
KEYWORD_FLAGS = {"ethereal": "Ethereal", "innate": "Innate", "retain": "Retain", "exhaust": "Exhaust",
                 "unplayable": "Unplayable", "sly": "Sly", "eternal": "Eternal"}
# The simulator's own names for card types and rarities, as the game shows them.
_TITLE = {"ATTACK": "Attack", "SKILL": "Skill", "POWER": "Power", "STATUS": "Status", "CURSE": "Curse",
          "QUEST": "Quest", "BASIC": "Basic", "COMMON": "Common", "UNCOMMON": "Uncommon", "RARE": "Rare",
          "ANCIENT": "Ancient", "EVENT": "Event", "TOKEN": "Token", "SPECIAL": "Special"}


def snake(name) -> str:
    """``LeafSlimeS`` -> ``LEAF_SLIME_S``; an id already in that form is returned as it is."""
    text = str(name or "")
    if text.isupper() or "_" in text:
        return text.upper()
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", text).upper()


def plain(text) -> str:
    """Game text without its colour and animation tags."""
    return _BBCODE.sub("", str(text or "")).strip()


def _split(text: str, sep: str) -> list[str]:
    """Split on ``sep`` outside braces."""
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return parts


class Renderer:
    """The game's text templates (SmartFormat) with the numbers filled in; a number nobody supplied is "?"."""

    def __init__(self, values: dict, *, upgraded: bool = False, in_combat: bool = False):
        self.values = {str(k).lower(): v for k, v in values.items()}
        self.upgraded, self.in_combat = upgraded, in_combat
        self.unknown: list[str] = []

    def value(self, name: str):
        key = name.lower()
        for candidate in (key, key.removesuffix("power"), key + "power"):
            if candidate in self.values:
                return self.values[candidate]
        if name not in self.unknown:
            self.unknown.append(name)
        return None

    def render(self, template: str) -> str:
        out, i, text = [], 0, str(template or "")
        while i < len(text):
            if text[i] != "{":
                out.append(text[i])
                i += 1
                continue
            depth, j = 1, i + 1
            while j < len(text) and depth:
                depth += {"{": 1, "}": -1}.get(text[j], 0)
                j += 1
            out.append(self._field(text[i + 1:j - 1]))
            i = j
        return "".join(out)

    def _field(self, body: str) -> str:
        head = _split(body, ":")
        name, rest = head[0].strip(), head[1:]
        if name == "singleStarIcon":
            return "Star"
        if not rest:
            return self._show(self.value(name)) if name else ""
        fn, _, arg = rest[0].partition("(")
        fn, arg = fn.strip(), arg.rstrip(")").strip()
        options = _split(":".join(rest[1:]), "|") if len(rest) > 1 else []
        if name == "IfUpgraded":
            picked = options[0] if self.upgraded else (options[1] if len(options) > 1 else "")
            return self.render(picked)
        if name == "InCombat":
            # "{InCombat:text|}": the first part is shown in a fight only
            parts = _split(":".join(rest), "|")
            return self.render(parts[0] if self.in_combat else (parts[1] if len(parts) > 1 else ""))
        if fn in ("energyIcons", "starIcons"):
            amount = arg or self._show(self.value(name))
            unit = "Energy" if fn == "energyIcons" else ("Star" if amount == "1" else "Stars")
            return f"{amount} {unit}"
        value = self.value(name)
        if fn in ("diff", "inverseDiff", "percentMore", "percentLess", ""):
            return self._show(value)
        if fn == "plural":
            one, many = (options + [""])[0], (options + ["", ""])[1]
            picked = one if value == 1 else many
            return self.render(picked.replace("{}", self._show(value)))
        if fn == "choose":
            keys = [k.strip() for k in arg.split("|")]
            index = next((n for n, k in enumerate(keys) if str(value) == k), len(keys))
            return self.render(options[min(index, len(options) - 1)]) if options else ""
        if fn in ("show", "cond"):
            parts = _split(":".join(rest[1:]), "|") if len(rest) > 1 else _split(rest[0], "|")
            truthy = bool(value) and value not in (0, "0", "false", "False")
            return self.render(parts[0] if truthy else (parts[1] if len(parts) > 1 else ""))
        if "|" in ":".join(rest):       # "{IsMultiplayer:everyone |}": the first part when the value holds
            parts = _split(":".join(rest), "|")
            truthy = bool(value) and value not in (0, "0", "false", "False")
            return self.render(parts[0] if truthy else parts[1])
        return self._show(value)

    @staticmethod
    def _show(value) -> str:
        if value is None:
            return _UNKNOWN
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        return str(value)


class Catalog:
    """Names and descriptions for the simulator's ids, in the fields the mod reports."""

    def __init__(self, rs, source, version: str):
        self.rs, self.version = rs, version
        source = Path(source)
        folder = source / "sts2-pycli" / f"localization_eng_{version}"
        if not folder.is_dir():
            folder = source / "sts2-pycli" / "localization_eng"
        self._folder, self._loc = folder, {}
        game = source / "sts2-rs" / "crates" / "sts2-workbench" / "data" / "game"
        self._wiki_cards = {c["loc_key"]: c for c in self._json(game / "wiki_cards.json") or [] if c.get("loc_key")}
        self._owned = {snake(o["class_name"]): plain(o.get("description"))
                       for o in self._json(game / "wiki_owned.json") or [] if o.get("class_name")}
        self._old_cards = self._json(source / "sts2-pycli" / "localization_eng" / "cards.json") or {}
        self._forms = {kind: dict(rs.list_registry_id_forms(kind)) for kind in ("card", "relic_id", "potion")}
        self._kinds = {cid: (kind, rarity) for cid, kind, rarity in rs.card_kinds()}
        self._source_kinds = None
        self._source = source
        self._facts: dict = {}          # card id (+"+1") -> the simulator's own numbers for it
        self._cards: dict = {}
        self._ancients = None       # Ancient -> the relics of its pools
        self.coverage = {"stale": set(), "unknown": set()}

    @staticmethod
    def _json(path):
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def loc(self, table: str) -> dict:
        if table not in self._loc:
            self._loc[table] = self._json(self._folder / f"{table}.json") or {}
        return self._loc[table]

    # -- ids -----------------------------------------------------------------
    def card_id(self, name) -> str:
        """The simulator's id for a card it names as ``CARD.SLICE``, ``Slice`` or ``SLICE``."""
        name = str(name or "").removeprefix("CARD.")
        return self._forms["card"].get(name) or snake(name)

    def game_card_id(self, name) -> str:
        """The game's id for it: the simulator adds ``_CARD`` to a card named like its Power."""
        cid = self.card_id(name)
        cards = self.loc("cards")
        if f"{cid}.title" not in cards and f"{cid.removesuffix('_CARD')}.title" in cards:
            return cid.removesuffix("_CARD")
        return cid

    def relic_id(self, name) -> str:
        name = str(name or "").removeprefix("RELIC.")
        return self._forms["relic_id"].get(name) or snake(name)

    def potion_id(self, name) -> str:
        name = str(name or "").removeprefix("POTION.")
        return self._forms["potion"].get(name) or snake(name)

    # -- cards ---------------------------------------------------------------
    def _sim_facts(self, cid: str, upgraded: bool) -> dict:
        key = cid + ("+1" if upgraded else "")
        if key not in self._facts:
            facts = {}
            try:
                state = self.rs.build_scenario_state(1, "Ironclad", [key], 80, 80, [], "NIBBITS_WEAK", 0,
                                                     game_version=self.version)
                piles = self.rs.state_to_dict(state)["deck"]
                facts = next((c for pile in ("hand", "draw_pile", "discard_pile") for c in piles.get(pile) or []
                              if c.get("id") == cid), {})
            except Exception:       # a card the simulator cannot deal (a token of another system): text only
                facts = {}
            self._facts[key] = facts
        return self._facts[key]

    def _kind(self, cid: str) -> tuple:
        if cid in self._kinds:
            return self._kinds[cid]
        if self._source_kinds is None:      # cards of a build after the simulator's first: read from its card files
            self._source_kinds = {}
            folder = self._source / "sts2-rs" / "crates" / "sts2-content" / "src" / "cards"
            for path in folder.glob("*/*.rs"):
                text = path.read_text(encoding="utf-8", errors="replace")
                kind, rarity = re.search(r"card_type:\s*CardType::(\w+)", text), re.search(r"rarity:\s*CardRarity::(\w+)", text)
                if kind and rarity:
                    self._source_kinds[path.stem.upper()] = (kind.group(1).upper(), rarity.group(1).upper())
        return self._source_kinds.get(cid) or self._source_kinds.get(cid.removesuffix("_CARD")) or (None, None)

    def card(self, name, upgraded=False, *, facts: dict | None = None, in_combat: bool = False) -> dict:
        """A card as the mod reports one: id, name, type, rarity, cost, description, keywords.

        ``facts`` is the simulator's row for a card in a fight (its live cost); without it the card's own
        numbers for this build are asked of the simulator."""
        cid, upgraded = self.card_id(name), bool(upgraded)
        key = (cid, upgraded)
        if facts is None and key in self._cards:
            return dict(self._cards[key])
        gid = self.game_card_id(cid)
        cards, wiki = self.loc("cards"), self._wiki_cards.get(gid) or {}
        base = self._sim_facts(cid, upgraded)
        row = facts or base
        kind, rarity = self._kind(cid)
        values = {}
        for var in wiki.get("vars") or []:
            if var.get("type"):
                amount = var.get("upgraded_value") if upgraded and var.get("upgraded_value") is not None else var.get("base_value")
                values[var["type"]] = amount
        template = cards.get(f"{gid}.description")
        changed = template is not None and self._old_cards.get(f"{gid}.description") not in (None, template)
        if base.get("base_damage"):
            values["Damage"] = base["base_damage"]
        if base.get("base_block"):
            values["Block"] = base["base_block"]
        if "calculated_value" in base:
            for name_ in ("CalculatedDamage", "CalculatedBlock"):
                values.setdefault(name_, base["calculated_value"])
        hits = values.get("Repeat")
        if hits is None and "twice" in str(self._old_cards.get(f"{gid}.description") or ""):
            hits = 2        # the newer template counts the hits the older one spelled out
        if hits is not None:
            values.setdefault("HitCount", hits)
        renderer = Renderer(values, upgraded=upgraded, in_combat=in_combat)
        if template is None:
            description = wiki.get("upgraded_description_plain" if upgraded else "description_plain") or ""
        else:
            description = plain(renderer.render(template))
            if renderer.unknown and not changed and wiki.get("description_plain"):
                # the same sentence as in the extract: its rendered text carries numbers the template alone lacks
                description = wiki.get("upgraded_description_plain" if upgraded else "description_plain") or description
                renderer.unknown = []
        if renderer.unknown:
            self.coverage["unknown"].add(gid)
        elif changed and any(v.get("type") not in ("Damage", "Block") for v in wiki.get("vars") or []):
            self.coverage["stale"].add(gid)
        cost = row.get("cost_override", row.get("base_cost"))
        x_cost = base.get("base_cost") == -1 and "unplayable" not in (base.get("flags") or [])
        flags = [KEYWORD_FLAGS[f] for f in row.get("flags") or base.get("flags") or [] if f in KEYWORD_FLAGS]
        for word in wiki.get("keywords") or []:
            if word not in flags and not facts:
                flags.append(word)
        title = cards.get(f"{gid}.title") or wiki.get("title") or gid.replace("_", " ").title()
        card = {"id": gid, "name": title + ("+" if upgraded else ""),
                "type": _TITLE.get(kind or "", wiki.get("type")), "rarity": _TITLE.get(rarity or "", wiki.get("rarity")),
                "cost": "X" if x_cost else (None if cost is None or cost < 0 else str(cost)),
                "is_upgraded": upgraded, "description": description,
                "keywords": [{"name": word, "description": plain(self.loc("card_keywords").get(f"{word.upper()}.description"))}
                             for word in flags]}
        if "base_star_cost" in row:
            card["star_cost"] = str(row.get("star_cost_live", row["base_star_cost"]))
        if facts is None:
            self._cards[key] = dict(card)
        return card

    # -- relics, potions, powers, monsters -------------------------------------
    def _owned_text(self, table: str, key: str) -> str:
        template = self.loc(table).get(f"{key}.description")
        if key in self._owned and self._owned[key]:
            return self._owned[key]
        if template is None:
            return ""
        return plain(Renderer({}).render(template))

    def relic(self, name) -> dict:
        key = self.relic_id(name)
        title = self.loc("relics").get(f"{key}.title") or key.replace("_", " ").title()
        return {"id": key, "name": title, "description": self._owned_text("relics", key)}

    def potion(self, name) -> dict:
        key = self.potion_id(name)
        title = self.loc("potions").get(f"{key}.title") or key.replace("_", " ").title()
        return {"id": key, "name": title, "description": self._owned_text("potions", key)}

    def power(self, name, amount=None) -> dict:
        key = snake(name)
        powers = self.loc("powers")
        key = key if f"{key}.title" in powers else key + "_POWER"
        title = powers.get(f"{key}.title") or snake(name).replace("_", " ").title()
        text = powers.get(f"{key}.description") or ""
        return {"id": key, "name": title, "description": plain(Renderer({"Amount": amount}).render(text))}

    def monster(self, kind) -> dict:
        key = snake(kind)
        return {"id": key, "name": self.loc("monsters").get(f"{key}.name") or key.replace("_", " ").title()}

    def move(self, kind, move) -> str | None:
        return self.loc("monsters").get(f"{snake(kind)}.moves.{snake(move)}.title")

    def encounter(self, encounter_id) -> str:
        key = str(encounter_id or "")
        return self.loc("encounters").get(f"{key}.title") or key.replace("_", " ").title()

    def enchantment(self, name, amount=None) -> dict:
        key = snake(name)
        table = self.loc("enchantments")
        return {"id": key, "name": table.get(f"{key}.title") or key.replace("_", " ").title(),
                "description": plain(Renderer({"Amount": amount}).render(table.get(f"{key}.description") or ""))}

    # -- events, ancients, intents ------------------------------------------------
    def _named(self, value):
        """A template value that names another text ("LEG_SWEEP.title") as that text."""
        if isinstance(value, str) and value.endswith(".title"):
            for table in ("cards", "relics", "potions", "enchantments", "powers"):
                if value in self.loc(table):
                    return plain(self.loc(table)[value])
        return value

    def text(self, table: str, key: str, values: dict | None = None) -> str | None:
        """A line of the game's text with its numbers filled in; None when the game has no such line or a
        number it needs was not supplied."""
        template = self.loc(table).get(key)
        if template is None:
            return None
        renderer = Renderer({k: self._named(v) for k, v in (values or {}).items()})
        out = plain(renderer.render(template))
        return None if renderer.unknown else out

    def event_text(self, key: str, values: dict | None = None) -> str | None:
        found = self.text("events", key, values)
        return found if found is not None else self.text("ancients", key, values)

    def event_option(self, info: dict) -> tuple:
        """(title, description) of an event option in the game's words, from the simulator's row for it; the
        simulator's own shorthand where the game's line is missing or needs a number the row lacks."""
        key, values = info.get("loc_key") or "", info.get("vars") or {}
        title = self.event_text(key + ".title", {**values, **(info.get("title_vars") or {})}) if key else None
        description = self.event_text(key + ".description", values) if key else None
        return title or info.get("label") or "", description if description is not None else info.get("description") or ""

    def ancient(self, relics) -> str | None:
        """The Ancient ("OROBAS") whose relic pool holds most of ``relics``, read from the simulator's own offer
        tables; None when they name none."""
        if self._ancients is None:
            self._ancients = {}
            path = self._source / "sts2-rs" / "crates" / "sts2-core" / "src" / "boss_ancient_offers.rs"
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            for found in re.finditer(r"fn roll_(\w+)\([^{]*\{\s*use RelicId::\{([^}]*)\}", text):
                self._ancients[found.group(1).upper()] = {snake(name.strip()) for name in found.group(2).split(",")
                                                          if name.strip()}
        ids = {self.relic_id(r) for r in relics or []}
        name, pool = max(self._ancients.items(), key=lambda kv: len(kv[1] & ids), default=(None, set()))
        return name if pool & ids else None

    def intent(self, kind, damage=None, hits=None) -> dict:
        """An enemy intent as the mod reports one: type, label ("7" or "7x2"), title and description."""
        key = {"STATUS_CARD": "STATUS"}.get(snake(kind), snake(kind))
        hits = hits if isinstance(hits, int) and hits > 1 else None
        label = "" if damage is None else f"{damage}x{hits}" if hits else str(damage)
        values = {"Damage": damage, "Repeat": hits or 1, "IsMultiplayer": False, "CardCount": ""}
        table = self.loc("intents")
        return {"type": "Status" if key == "STATUS" else str(kind), "label": label,
                "title": plain(table.get(f"{key}.title")) or str(kind),
                "description": " ".join(plain(Renderer(values).render(table.get(f"{key}.description") or "")).split())}
