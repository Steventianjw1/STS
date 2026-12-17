"""CombatSolver as the combat player: what the agent tells it, and whether the game copy can fight with it.

The agent does not search a fight itself. CombatSolver (Torch1230/CombatSolver, MIT), in the release that
supports the game build in use (``game.builds``), reads the exact combat state from the game, the random streams included,
searches the whole fight and plays its route. What the agent adds is a policy, in CombatSolver's own settings
(the names of its ``combat_solver_settings.json``), sent through the Autobattle bridge:

* ``session_policy``: how CombatSolver behaves while the agent runs the game. It plays only the fights the
  agent switches on, never hands a turn back to a person, sends nothing to its online statistics, and prices
  potions at its own prices.
* ``fight_policy``: what changes for one fight, sent before that fight is switched on.

What was measured, offline and before this agent played a fight with it, is CombatSolver 1.0.6's Rust kernel
(game v0.114 rules) playing its own plans, beside the search of the mod the agent used before (Spire Mentor) and
the agent's former own pilot on that mod's simulator, from the same 80 Ironclad A10 fight starts (acts 1 and 2,
three seeds each; two simulators, so the draws differ). The release for v0.113.1 (1.0.2) has no Rust kernel,
searches a decision for at most 15 seconds and lacks the kernel fixes of 1.0.3 to 1.0.6; it was not measured:

* Fights won 92.5% against that mod's 89.2% and the pilot's 88.3%, with 5.5 and 7.8 more HP at the end and 0.20
  potions drunk a fight against 0.68 and 0.35. Against that simulator on v0.113 rules the wins were level
  and the HP and potions were not.
* All of that is the foresight: the same search without the fight's random streams lost to both.
* Held potions were worth 2.8 HP and 2.9 points of wins a fight to it for 0.20 drunk, about 14 HP a potion.

Potions. CombatSolver ranks routes by survival, then victory, then HP kept minus what the potions it drank
were worth, so a potion is drunk when the fight is lost without it, or when it saves more HP than its price.
Its prices are 9, 14 or 18 HP by potion, and a potion it keeps buys about 14 HP when it is drunk, so its own
prices stand. What the agent sets:

* ``predictPotionReward``: CombatSolver reads whether this fight will drop a potion and, with a full belt,
  counts the drop against the price of the slot it frees. Not measured.
* Act bosses: CombatSolver counts HP kept at an act 1 or 2 boss at a fifth, because the game heals 80% of
  the missing HP afterwards. It keeps nearly all of its potions there (0.13 drunk a boss fight), and pricing them lower did
  not win it a fight: over 23 boss starts it won 79.7% at its own prices and at 2 and 1 HP, and 78.3% at 4 HP,
  while drinking 0.19 to 0.41 potions for 2 to 3 more HP that the game mostly heals anyway. So nothing is
  repriced unless ``[autobattle] act_boss_potion_hp`` says so; ``fight_policy`` is that setting.
* The run's last boss: nothing follows it and CombatSolver prices potions at nothing there by itself. Where the
  last act has two bosses, only the second is that fight: the first is priced like any other fight, at full HP
  (``ActEndingBossPolicy.ResolveHpRelief``, release 1.0.2).
* The fights just before the last act's boss: CombatSolver prices a potion by the fight it is in and knows
  nothing of what follows, so it drinks at 9 HP in a fight it wins anyway. In the one run followed to the end
  on v0.113.1 (traces/20261201T154649Z-b8a8f2) it drank both potions in an elite it took no damage in, two rooms
  before the two bosses, lost 75 of 82 HP to the first boss with none and died to the second with 13 HP left on
  it. So in a hallway or elite fight of the last act that is at most ``HOLD_ROWS`` map rows before the boss,
  ``[autobattle] hold_potion_hp`` is the price of every potion CombatSolver has no rule of its own for: it
  still drinks one when the fight is lost without it. One run, not a measurement.
* The first of the last act's two bosses: CombatSolver prices a potion there as in any fight, and that price
  stands for everything the potion could still do in the rest of a run. Here one fight is left, with no healing
  between the two, and in it the potion is free: kept, it is worth what a single free use saves, which is less.
  Seen live 2026-12-05 (traces/20261205T162842Z-45cdfc, Necrobinder): it kept Swift Potion and Touch of
  Insanity through the first boss, which cost 23 HP, entered the second with 43 of 66 and found no line that
  survived it, the potions included (its log: only_death_routes=True on turn 1, potion_count=0), so both were
  lost with the run. The Regent the same day drank both of its potions at the first boss at CombatSolver's own
  prices and won with 3 HP left. So ``[autobattle] last_pair_potion_hp`` prices every potion CombatSolver has
  no rule of its own for at that boss, below its own 9 to 18 HP: HP saved there reaches the last fight one for
  one. Reasoned from those two runs, not measured.
* Hallway and elite fights: CombatSolver's 9 to 18 HP kept potions through fights that cost more than that.
  In the five simulated Dread runs of 2026-12-14 (one per character, deepseek-flash) every run ended with two
  potions on the belt, and their fights searched again with each potion forced showed what was left: the
  Ironclad's Swift Potion (dear to CombatSolver) was worth 13 HP against Hunter Killer and 12 against Turret
  Operator, its Block Potion 12 against Inklets, the Silent's Orobic Acid 17 against Ruby Raiders. The owner's
  rule that day: loosen the potions in hallway fights, since Dread makes them hard; when a potion saves a lot of
  HP it is opened to the fight; the fight is searched with each potion and the results compared before it
  starts; potions are still saved for bosses. So ``[autobattle] hallway_potion_hp`` prices every potion
  CombatSolver has no rule of its own for in a hallway or elite fight (the ones held for the last act's boss
  keep ``hold_potion_hp``), and a fight entered at ``LOW_HP_SHARE`` of Max HP or less halves that price and the
  held one: that is where a hallway needs its potion. Boss fights are priced as before. Where the solver can
  be asked more than once before a fight is played (the simulator's kernel, ``sim.fights``), the comparison is
  made outright: ``potion_variations`` names the searches (the fight at these prices, with no potion, with
  each potion alone, with all of them free) and ``choose_variation`` takes the one that keeps most HP after
  the price of each potion it drinks, a fight won before one lost, and never drinks less than the solver's
  own plan at those prices does unless that costs no HP. In the game the solver is asked once, at
  these prices; asking it for each variation there needs a command the agent's mod extension does not have.
  The 8 HP is the owner's "a lot of HP" set just under CombatSolver's cheapest price, not a measurement.
* A hallway fight shortly before an elite or a boss: at ``hallway_potion_hp`` CombatSolver drinks a potion for
  8 HP saved in a fight that comes two rooms before the fight the potion was needed for. In the five Dread runs
  of 2026-12-16 25 potions went in hallway fights, 12 in elites and 2 in bosses, and four elites were met with
  an empty belt: the Ironclad drank its last potion in the Hunter Killer hallway three rooms before Infested
  Prisms, which then took 67 of its 80 HP, and the Necrobinder met the Mecha Knight with none and died. The
  owner's rule of 2026-12-17: stop using potions in hallways when an elite or boss is coming soon. So in a
  hallway (monster) fight with an elite or a boss at most ``RESERVE_ROOMS`` rooms ahead (``rooms_ahead``: by the
  stored route plan, or the boss's map rows when the plan does not cover the room), one potion is kept for it at
  ``[autobattle] reserve_potion_hp``, halved like the others at low HP; it is still drunk when the fight is lost
  without it. The kept one is the dearest to CombatSolver (``DEAR_POTIONS``), else the first on the belt; the
  others keep the hallway price. Prices go by potion, so a second copy of the kept potion is kept too.
* Battleworn Dummy, the event's fight: the dummy never attacks and flees after three turns, and the event's
  reward (a potion at 75 HP, two card upgrades at 150, a relic at 300) comes only if it dies first.
  CombatSolver counts the dummy fleeing as a loss of the fight, below any price, so it drinks whatever kills
  the dummy in time. In the Necrobinder Dread run of 2026-12-16 it drank Powdered Demise and Potion of Doom for
  the 75 HP dummy's one potion, and met the Mecha Knight elite seven floors later with no potions and died; the
  run of 2026-12-14 drank Potion of Doom and Regen Potion for the 150 HP dummy's upgrades. The owner's rule that
  day: almost never use a potion in the dummy fight, unless it is very impactful (it gets the upgrades or the
  relic). So at the potion setting every potion is locked (``potionDirectives`` Disabled), and at the other two
  a potion CombatSolver has no rule of its own for is priced at ``DUMMY_POTION_HP``, the most it takes, which no
  HP saved there can reach: it is drunk only when the dummy would flee without it. A potion with a rule of its
  own (a heal, a potion that makes potions) cannot kill the dummy and is locked there too.

The Rust kernel (releases from 1.0.4, so not on v0.113.1) is off unless ``[autobattle] rust_kernel`` turns it
on, as in CombatSolver's own unattended mode. It is what was measured, and in the mod its plans are replayed on the C# kernel before they are played,
but one solve in about 2,000 of the foresight-free run above allocated without bound, which inside the game is
a crash with nobody there to restart it.
"""
from __future__ import annotations

from pathlib import Path

from . import builds
from .game_pin import frozen_copy

MOD_ID = "CombatSolver"
SETTINGS_FILE = "combat_solver_settings.json"   # CombatSolver's own, in the game's user folder; the agent never writes it

# Potions CombatSolver prices above its standard 9 HP (CombatSolver 1.0.6, HotCatalog.Potions.cs): 14 and 18.
# They keep their price at an act boss whatever ``act_boss_potion_hp`` is.
DEAR_POTIONS = frozenset({
    "BOTTLED_POTENTIAL", "CLARITY", "CURE_ALL", "DISTILLED_CHAOS", "LIQUID_MEMORIES", "RADIANT_TINCTURE",
    "TOUCH_OF_INSANITY", "DUPLICATOR", "GAMBLERS_BREW", "GLOWWATER_POTION", "OROBIC_ACID", "POT_OF_GHOULS",
    "SWIFT_POTION"})
# Potions CombatSolver prices by a rule of its own (a heal measured against Max HP, Max HP gained for good, a
# potion that makes potions, one the game uses by itself): never repriced.
OWN_RULE_POTIONS = frozenset({"AMBERGRIS", "BLOOD_POTION", "FRUIT_JUICE", "REGEN_POTION", "ENTROPIC_BREW",
                              "FAIRY_IN_A_BOTTLE"})
ACT_BOSSES_HEALED = (1, 2)      # the acts whose boss the game heals after
HOLD_ROWS = 3                   # potions are held in the last act's fights this many map rows or fewer before its boss
LOW_HP_SHARE = 0.5              # a hallway or elite fight entered at this share of Max HP or less halves a potion's price
RESERVE_ROOMS = 3               # a potion is kept in a hallway fight with an elite or a boss this many rooms ahead or fewer
POLICY_KINDS = {"act_boss": "potions priced for an act boss", "held": "potions held for the last act's boss",
                "last_pair": "potions priced for the first of the two last bosses",
                "hallway": "potions opened for a hallway or elite fight",
                "reserved": "one potion kept for an elite or boss a few rooms ahead",
                "dummy_locked": "potions locked for Battleworn Dummy's potion reward",
                "dummy": "potions kept in Battleworn Dummy's fight unless the upgrades or the relic need them"}
# Battleworn Dummy's settings by its monster: the reward it gives when it dies within its three turns.
DUMMY_REWARDS = {"BATTLE_FRIEND_V1": "potion", "BATTLE_FRIEND_V2": "upgrade", "BATTLE_FRIEND_V3": "relic"}
DUMMY_POTION_HP = 100           # the highest price CombatSolver accepts


def session_policy(cfg) -> dict:
    """The settings CombatSolver runs with for as long as the agent has the game, by the names of the build's
    release: a search no longer than that release accepts, and its native kernel only where it has one."""
    ab, build = cfg.autobattle, builds.active()
    policy = {
        "solverDisabled": False,
        # The solver searches only a fight the agent has switched on, with that fight's policy in place.
        "automaticCalculationEnabled": False,
        "autoEnableFullAuto": False,
        # Nobody is at the keyboard: full-auto plays a turn it expects to lose and a route that got worse,
        # and no hint or notification waits for a click.
        "stopFullAutoOnCombatEnd": False,
        "stopFullAutoOnDeathTurn": False,
        "stopFullAutoOnWorseRecalculation": False,
        "searchCompletionNotificationsEnabled": False,
        "showActTransitionBossHpStrategyHint": False,
        "showFinalBossHpStrategyHint": False,
        "showSpeedXWarning": False,
        # An agent's runs are not a player's: no heartbeat and no run statistics leave this machine.
        "onlineStatisticsEnabled": False,
        "predictPotionReward": True,
        "potionDirectives": [],             # no potion forced or locked by an earlier session
        "potionHpThresholdOverrides": None,
        "relicStrategyEnabled": True,
        # It keeps the log of the last fight only; a run is read afterwards, so every fight's log is kept.
        "retainAllCombatLogs": True,
        # HP at an act 1 or 2 boss counts at a fifth, and nothing is saved at the run's last boss.
        "actTransitionBossHpStrategy": "ProgressionFirst",
        "finalBossHpStrategy": "ProgressionFirst",
        "maxCombatSolveSeconds": max(1, min(build.solver_max_seconds, int(ab.solve_seconds))),
    }
    if build.solver_rust_kernel:
        policy["useRustCombatKernel"] = bool(ab.rust_kernel)
    return policy


def is_act_boss(encounter_type, act) -> bool:
    return str(encounter_type or "").lower() == "boss" and act in ACT_BOSSES_HEALED


def holds_potions(encounter_type, act, rows_to_boss) -> bool:
    """Whether potions are held in this fight for the bosses that end the run: a hallway or elite fight of the
    last act, ``HOLD_ROWS`` map rows or fewer before its boss. ``rows_to_boss`` None (the map was not seen) is no."""
    return (str(encounter_type or "").lower() in ("monster", "elite") and type(act) is int
            and act > max(ACT_BOSSES_HEALED) and type(rows_to_boss) is int and 0 < rows_to_boss <= HOLD_ROWS)


def first_of_two_bosses(encounter_type, act, bosses_after) -> bool:
    """Whether this fight is a boss of the last act with another boss behind it (``bosses_after``: how many of
    the act's bosses the map shows after this room; None, the map was not seen, is no)."""
    return (str(encounter_type or "").lower() == "boss" and type(act) is int and act > max(ACT_BOSSES_HEALED)
            and type(bosses_after) is int and bosses_after > 0)


def dummy_reward(enemies) -> str | None:
    """The reward of the Battleworn Dummy fight these enemies make ("potion", "upgrade", "relic": one of
    ``DUMMY_REWARDS``'s values), or None for any other fight. ``enemies`` as observed (dicts with
    ``monster_id``, or an ``entity_id`` that starts with it)."""
    for enemy in enemies or []:
        for key in ("monster_id", "entity_id"):
            name = str((enemy or {}).get(key) or "").upper()
            reward = next((r for m, r in DUMMY_REWARDS.items() if name == m or name.startswith(m + "_")), None)
            if reward:
                return reward
    return None


def reserves_potion(encounter_type, rooms_ahead) -> bool:
    """Whether one potion is kept in this fight for an elite or a boss coming soon: a hallway (monster) fight
    with one of those ``RESERVE_ROOMS`` rooms ahead or fewer. ``rooms_ahead`` None (not known) is no."""
    return (str(encounter_type or "").lower() == "monster" and type(rooms_ahead) is int
            and 0 < rooms_ahead <= RESERVE_ROOMS)


def reserved_potion(potions) -> str | None:
    """The potion a hallway fight keeps for the elite or boss ahead (``reserves_potion``): the dearest to
    CombatSolver, else the first on the belt; one with a rule of its own is never repriced, so never kept."""
    ids = [pid for pid in (str((potion or {}).get("id") or "").upper() for potion in potions or [])
           if pid and pid not in OWN_RULE_POTIONS]
    return next((pid for pid in ids if pid in DEAR_POTIONS), ids[0] if ids else None)


def policy_kind(encounter_type, act, *, act_boss_hp: int = 0, hold_hp: int = 0, rows_to_boss=None,
                pair_hp: int = 0, bosses_after=None, hallway_hp: int = 0, reserve_hp: int = 0, rooms_ahead=None,
                dummy: str | None = None) -> str | None:
    """Which of the agent's own potion prices this fight gets (a key of ``POLICY_KINDS``); None: CombatSolver's.
    ``dummy`` is the reward of a Battleworn Dummy fight (``dummy_reward``); ``rooms_ahead`` the rooms from this
    one to the next elite or boss (``reserves_potion``)."""
    if dummy:
        return "dummy_locked" if dummy == "potion" else "dummy"
    if act_boss_hp > 0 and is_act_boss(encounter_type, act):
        return "act_boss"
    if hold_hp > 0 and holds_potions(encounter_type, act, rows_to_boss):
        return "held"
    if pair_hp > 0 and first_of_two_bosses(encounter_type, act, bosses_after):
        return "last_pair"
    if reserve_hp > 0 and reserves_potion(encounter_type, rooms_ahead):
        return "reserved"
    if hallway_hp > 0 and str(encounter_type or "").lower() in ("monster", "elite"):
        return "hallway"
    return None


def low_on_hp(hp, max_hp) -> bool:
    """Whether a fight is entered at ``LOW_HP_SHARE`` of Max HP or less; unknown HP is no."""
    return type(hp) is int and type(max_hp) is int and max_hp > 0 and hp <= LOW_HP_SHARE * max_hp


def fight_policy(encounter_type, act, potions, act_boss_hp: int = 0, *, hold_hp: int = 0, rows_to_boss=None,
                 pair_hp: int = 0, bosses_after=None, hallway_hp: int = 0, reserve_hp: int = 0, rooms_ahead=None,
                 hp=None, max_hp=None, dummy: str | None = None) -> dict:
    """What CombatSolver is told for one fight: the potion prices that differ from its own.

    ``encounter_type`` is the room as the mod reports it ("monster", "elite", "boss"), ``act`` the act number
    and ``potions`` the potions on the belt as observed (dicts with the game's ``id``). ``act_boss_hp`` is the
    HP, lasting beyond the fight, that an ordinary potion must save before it is drunk at an act 1 or 2 boss;
    0 leaves CombatSolver's prices. ``hold_hp`` is the price of a potion in a fight just before the last act's
    boss (``holds_potions``, by ``rows_to_boss``, the map rows from this room to that boss); 0 holds nothing.
    ``pair_hp`` is the price at the first of the last act's two bosses (``first_of_two_bosses``, by
    ``bosses_after``); 0 leaves CombatSolver's prices there. ``hallway_hp`` is the price in every other hallway
    or elite fight; 0 leaves CombatSolver's prices there. ``reserve_hp`` is the price of the one potion a hallway
    fight keeps for an elite or a boss ``rooms_ahead`` rooms away (``reserves_potion``, ``reserved_potion``); the
    others there cost ``hallway_hp`` (CombatSolver's own when that is 0); 0 keeps none. ``hp`` and ``max_hp`` are
    the player's as the fight opens: at ``LOW_HP_SHARE`` of Max HP or less the hallway, held and kept prices are
    halved. ``dummy`` is
    the reward of a Battleworn Dummy fight (``dummy_reward``): its potions are locked or priced out.
    Always sets the overrides and the directives, so those of the fight before never carry into this one.
    """
    prices, locked = {}, []
    ids = [pid for pid in (str((potion or {}).get("id") or "").upper() for potion in potions or []) if pid]
    kind = policy_kind(encounter_type, act, act_boss_hp=act_boss_hp, hold_hp=hold_hp, rows_to_boss=rows_to_boss,
                       pair_hp=pair_hp, bosses_after=bosses_after, hallway_hp=hallway_hp, reserve_hp=reserve_hp,
                       rooms_ahead=rooms_ahead, dummy=dummy)
    if kind == "act_boss":
        prices = {pid: min(100, int(act_boss_hp)) for pid in ids
                  if pid not in DEAR_POTIONS and pid not in OWN_RULE_POTIONS}
    elif kind == "last_pair":
        prices = {pid: min(100, int(pair_hp)) for pid in ids if pid not in OWN_RULE_POTIONS}
    elif kind in ("held", "hallway"):
        price = int(hold_hp if kind == "held" else hallway_hp)
        price = max(1, price // 2) if low_on_hp(hp, max_hp) else price
        prices = {pid: min(100, price) for pid in ids if pid not in OWN_RULE_POTIONS}
    elif kind == "reserved":
        halve = (lambda price: max(1, price // 2)) if low_on_hp(hp, max_hp) else (lambda price: price)
        kept = reserved_potion(potions)
        prices = {pid: min(100, halve(int(hallway_hp))) for pid in ids if pid not in OWN_RULE_POTIONS} if hallway_hp > 0 else {}
        if kept:
            prices[kept] = min(100, halve(int(reserve_hp)))
    elif kind in ("dummy_locked", "dummy"):
        for potion in potions or []:
            pid, slot = str((potion or {}).get("id") or "").upper(), (potion or {}).get("slot")
            if not pid:
                continue
            if kind == "dummy" and pid not in OWN_RULE_POTIONS:
                prices[pid] = DUMMY_POTION_HP
            elif type(slot) is int:
                locked.append({"slot": slot, "potionId": pid, "directive": "Disabled"})
    return {"potionHpThresholdOverrides": prices or None, "potionDirectives": locked}


def potion_variations(belt, prices) -> list[tuple[str, dict]]:
    """The searches that are compared before a hallway or elite fight is played, for a solver that can be
    asked more than once: (name, the settings that differ from the fight's own policy).

    ``belt`` is the potion in each slot (None for an empty one) and ``prices`` the fight's prices by those same
    names; a potion without a price there is CombatSolver's own to decide in every search. The first is the
    fight as priced; then with no potion allowed, with each potion alone (forced, the others not allowed), and,
    when two or more are priced, with all of them free. [] when the belt holds nothing that is priced.
    """
    slots = [(slot, name) for slot, name in enumerate(belt or []) if name and name in (prices or {})]
    if not slots:
        return []
    names = [name for _, name in slots]

    def only(forced) -> list[dict]:
        return [{"slot": slot, "potionId": name, "directive": "Force" if slot == forced else "Disabled"}
                for slot, name in slots]

    out = [("priced", {}), ("none", {"potionDirectives": only(None)})]
    out += [(f"only {name}" + (f" in slot {slot}" if names.count(name) > 1 else ""),
             {"potionDirectives": only(slot)}) for slot, name in slots]
    if len(slots) > 1:
        out.append(("free", {"potionHpThresholdOverrides": {**prices, **{name: 0 for name in names}}}))
    return out


def choose_variation(endings: dict, prices) -> str | None:
    """Which of the compared searches is played. ``endings`` is by name {"won", "hp", "potions"}: whether the
    plan wins the fight, the HP it ends with, and the potions it drinks by the names ``prices`` uses (one
    without a price there costs nothing). Its first entry is the fight as priced, which is CombatSolver's own
    judgment at those prices (it also knows what the comparison does not: a full belt and a potion this fight
    will drop). Another search replaces it only by drinking at least as many potions, or by ending with at
    least as much HP on fewer. Of those the one played wins the fight before one that loses it, then keeps
    most HP after the price of every potion it drinks; a potion that saves exactly its price is drunk.
    None when there is nothing to choose from."""
    if not endings:
        return None
    first = next(iter(endings))
    base = endings[first]

    def open_to(name) -> bool:
        end = endings[name]
        return (name == first or len(end.get("potions") or []) >= len(base.get("potions") or [])
                or (bool(end.get("won")) >= bool(base.get("won")) and int(end.get("hp") or 0) >= int(base.get("hp") or 0)))

    def worth(name) -> tuple:
        end = endings[name]
        won, hp = bool(end.get("won")), int(end.get("hp") or 0)
        paid = sum(int((prices or {}).get(potion, 0)) for potion in end.get("potions") or [])
        return (won, hp - paid, hp) if won else (False, 0, 0)

    return max((name for name in endings if open_to(name)), key=worth)


# A relic can ask for cards as a fight opens, before the first play phase (Gambling Chip, v0.113: "At the start of
# each combat, discard any number of cards then draw that many", shown as the hand selection "Choose any number of
# cards to replace."). CombatSolver 1.0.2 plays from the first play phase on and does not answer that prompt: seen
# live 2026-12-06 (traces/20261205T144910Z-4c1d5e, first fight after the relic was taken, the first act 3 boss) its
# fight log stayed empty and the session stopped with "CombatSolver did not take the fight". The agent answers it.
OPENING_REPLACE_PROMPT = "to replace"
_PLAIN_BASICS = ("strike", "defend")


def opening_replacements(selection) -> list[int]:
    """The hand indexes to redraw at an opening "replace" prompt, highest first; [] for any other prompt.

    Replaced: cards that do nothing in hand (Curse, Status) and the starter Strikes and Defends, which are the
    weakest draws of any deck that has grown past its starter. Everything else is kept. Highest index first, so
    an index is still right whether or not the game renumbers the hand after each pick.
    """
    selection = selection if isinstance(selection, dict) else {}
    if OPENING_REPLACE_PROMPT not in str(selection.get("prompt") or "").lower():
        return []
    picks = [card["index"] for card in selection.get("selectable_cards") or []
             if isinstance(card, dict) and type(card.get("index")) is int
             and (str(card.get("type") or "").lower() in ("curse", "status")
                  or str(card.get("name") or "").rstrip("+").strip().lower() in _PLAIN_BASICS)]
    return sorted(picks, reverse=True)


# A relic can also ask for a card before every play phase (Toasty Mittens, v0.113: "At the start of your turn,
# Exhaust 1 card from your Hand and gain 1 Strength", shown as the hand selection "Choose a card to Exhaust." with
# nothing to confirm). CombatSolver 1.0.2 does not answer it either: seen live 2026-12-08
# (traces/20261207T171414Z-b2f51c, first fight after the relic was taken) its fight log stayed empty through five
# sessions. The agent answers it while the solver is not playing; a card's own Exhaust choice, which the solver
# makes as it plays the card, is left to it.
TURN_START_EXHAUST_PROMPT = "choose a card to exhaust"
_PAYS_WHEN_EXHAUSTED = "when this card is exhausted"


def turn_start_exhaust(selection) -> int | None:
    """The hand index to give up at a turn-start "Choose a card to Exhaust." prompt; None for any other prompt
    or an empty hand.

    Given up first: a card that does nothing in hand (Curse, Status), then one that pays for being Exhausted,
    then a starter Strike, then a starter Defend. A hand with none of those gives up its cheapest card that is
    not a Power (a Power only when there is nothing else); ties go to the last card in hand.
    """
    selection = selection if isinstance(selection, dict) else {}
    if (TURN_START_EXHAUST_PROMPT not in str(selection.get("prompt") or "").lower()
            or selection.get("can_confirm") is True or selection.get("selected_cards")):
        return None

    def rank(card) -> tuple:
        kind, name = str(card.get("type") or "").lower(), str(card.get("name") or "").rstrip("+").strip().lower()
        cost = str(card.get("cost") or "")
        tier = (0 if kind in ("curse", "status") else
                1 if _PAYS_WHEN_EXHAUSTED in str(card.get("description") or "").lower() else
                2 if name == "strike" else 3 if name == "defend" else 5 if kind == "power" else 4)
        return (tier, int(cost) if cost.isdigit() else 9, -card["index"])

    cards = [card for card in selection.get("selectable_cards") or []
             if isinstance(card, dict) and type(card.get("index")) is int]
    return min(cards, key=rank)["index"] if cards else None


def describe(policy: dict, kind: str | None = None) -> str:
    """A fight's policy in a line, for the log. ``kind``: which of the agent's prices it carries (``policy_kind``)."""
    prices = policy.get("potionHpThresholdOverrides") or {}
    locked = [d.get("potionId") for d in policy.get("potionDirectives") or [] if d.get("directive") == "Disabled"]
    if not prices and not locked:
        return "potions at CombatSolver's own prices"
    return (POLICY_KINDS.get(kind, POLICY_KINDS["act_boss"]) + ": "
            + ", ".join([f"{pid} {hp} HP" for pid, hp in sorted(prices.items())] + [f"{pid} locked" for pid in locked]))


def mod_dir(cfg) -> Path:
    return frozen_copy(cfg.pinned_game_dir) / "mods" / MOD_ID


def status(cfg) -> tuple[bool, str]:
    """(ready, why): whether the game copy holds CombatSolver and the mods it needs. Files only, nothing is run."""
    build, mods = builds.active(), frozen_copy(cfg.pinned_game_dir) / "mods"
    dll = next((p for p in (mods / f"{MOD_ID}.dll", mods / MOD_ID / f"{MOD_ID}.dll") if p.is_file()), None)
    if dll is None:
        return False, (f"CombatSolver is not installed in {mods}; put release {build.solver_release} "
                       f"(github.com/Torch1230/CombatSolver) in {mods / MOD_ID}")
    missing = [f"{name} {version} or later" for name, version in build.solver_requires
               if not any(mods.glob(f"**/*{name.split('-')[-1]}*.dll"))]
    if missing:
        return False, f"CombatSolver is at {dll}, but {mods} lacks {', '.join(missing)}"
    return True, f"CombatSolver at {dll} plays the delegated fights of {build.key}"
