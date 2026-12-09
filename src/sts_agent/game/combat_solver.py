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
POLICY_KINDS = {"act_boss": "potions priced for an act boss", "held": "potions held for the last act's boss",
                "last_pair": "potions priced for the first of the two last bosses"}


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


def policy_kind(encounter_type, act, *, act_boss_hp: int = 0, hold_hp: int = 0, rows_to_boss=None,
                pair_hp: int = 0, bosses_after=None) -> str | None:
    """Which of the agent's own potion prices this fight gets (a key of ``POLICY_KINDS``); None: CombatSolver's."""
    if act_boss_hp > 0 and is_act_boss(encounter_type, act):
        return "act_boss"
    if hold_hp > 0 and holds_potions(encounter_type, act, rows_to_boss):
        return "held"
    if pair_hp > 0 and first_of_two_bosses(encounter_type, act, bosses_after):
        return "last_pair"
    return None


def fight_policy(encounter_type, act, potions, act_boss_hp: int = 0, *, hold_hp: int = 0, rows_to_boss=None,
                 pair_hp: int = 0, bosses_after=None) -> dict:
    """What CombatSolver is told for one fight: the potion prices that differ from its own.

    ``encounter_type`` is the room as the mod reports it ("monster", "elite", "boss"), ``act`` the act number
    and ``potions`` the potions on the belt as observed (dicts with the game's ``id``). ``act_boss_hp`` is the
    HP, lasting beyond the fight, that an ordinary potion must save before it is drunk at an act 1 or 2 boss;
    0 leaves CombatSolver's prices. ``hold_hp`` is the price of a potion in a fight just before the last act's
    boss (``holds_potions``, by ``rows_to_boss``, the map rows from this room to that boss); 0 holds nothing.
    ``pair_hp`` is the price at the first of the last act's two bosses (``first_of_two_bosses``, by
    ``bosses_after``); 0 leaves CombatSolver's prices there.
    Always sets the overrides, so the prices of the fight before never carry into this one.
    """
    prices = {}
    ids = [pid for pid in (str((potion or {}).get("id") or "").upper() for potion in potions or []) if pid]
    kind = policy_kind(encounter_type, act, act_boss_hp=act_boss_hp, hold_hp=hold_hp, rows_to_boss=rows_to_boss,
                       pair_hp=pair_hp, bosses_after=bosses_after)
    if kind == "act_boss":
        prices = {pid: min(100, int(act_boss_hp)) for pid in ids
                  if pid not in DEAR_POTIONS and pid not in OWN_RULE_POTIONS}
    elif kind in ("held", "last_pair"):
        hp = hold_hp if kind == "held" else pair_hp
        prices = {pid: min(100, int(hp)) for pid in ids if pid not in OWN_RULE_POTIONS}
    return {"potionHpThresholdOverrides": prices or None}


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
    prices = policy.get("potionHpThresholdOverrides")
    if not prices:
        return "potions at CombatSolver's own prices"
    return (POLICY_KINDS.get(kind, POLICY_KINDS["act_boss"]) + ": "
            + ", ".join(f"{pid} {hp} HP" for pid, hp in sorted(prices.items())))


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
