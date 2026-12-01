"""CombatSolver as the combat player: what the agent tells it, and whether the game copy can fight with it.

On a build whose fights CombatSolver plays (``game.builds``: ``combat = "combat_solver"``) the agent does not
search a fight itself. CombatSolver reads the exact combat state from the game, the random streams included,
searches the whole fight and plays its route. What the agent adds is a policy, in CombatSolver's own settings
(the names of its ``combat_solver_settings.json``), sent through the Autobattle bridge:

* ``session_policy``: how CombatSolver behaves while the agent runs the game. It plays only the fights the
  agent switches on, never hands a turn back to a person, sends nothing to its online statistics, and prices
  potions the way the pilot's benches priced them.
* ``fight_policy``: what changes for one fight, sent before that fight is switched on.

Nothing here was measured in a running game. What was measured is CombatSolver's Rust kernel playing its own
plans, beside Spire Mentor's search and the pilot on Mentor's simulator, from the same 80 Ironclad A10 fight
starts (acts 1 and 2, three seeds each; two simulators, so the draws differ):

* Fights won 92.5% against Mentor's 89.2% and the pilot's 88.3%, with 5.5 and 7.8 more HP at the end and 0.20
  potions drunk a fight against 0.68 and 0.35. Against Mentor's simulator on v0.113 rules the wins were level
  and the HP and potions were not.
* All of that is the foresight: the same search without the fight's random streams lost to both.
* Held potions were worth 2.8 HP and 2.9 points of wins a fight to it for 0.20 drunk, about 14 HP a potion.

Potions. CombatSolver ranks routes by survival, then victory, then HP kept minus what the potions it drank
were worth, so a potion is drunk when the fight is lost without it, or when it saves more HP than its price.
That is the pilot's rule (a potion is kept while the fight is not in doubt, ``search._hold``) with the doubt
read off an exact search instead of a share of playouts. Its prices are 9, 14 or 18 HP by potion. The pilot's
were lower in hallways (about 4 HP on v0.111, ``decision.prompts``), but a potion this solver keeps buys about
14 HP when it is drunk, so its own prices stand. What the agent sets:

* ``predictPotionReward``: CombatSolver reads whether this fight will drop a potion and, with a full belt,
  counts the drop against the price of the slot it frees. The pilot let one potion go when the drop chance
  it counted passed 80% (``search.REPLACEMENT_DROP_PCT``); this is that rule with the roll known. Not measured.
* Act bosses: both CombatSolver and the pilot count HP kept at an act 1 or 2 boss at a fifth, because the
  game heals 80% of the missing HP afterwards (``profiles.HEALED_BOSS_HP_CARRY``). The pilot let potions go
  freely there. CombatSolver keeps nearly all of them (0.13 drunk a boss fight), and pricing them lower did
  not win it a fight: over 23 boss starts it won 79.7% at its own prices and at 2 and 1 HP, and 78.3% at 4 HP,
  while drinking 0.19 to 0.41 potions for 2 to 3 more HP that the game mostly heals anyway. So nothing is
  repriced unless ``[autobattle] act_boss_potion_hp`` says so; ``fight_policy`` is that setting.
* The run's last boss: nothing follows it and CombatSolver prices potions at nothing there by itself.

The Rust kernel is off unless ``[autobattle] rust_kernel`` turns it on, as in CombatSolver's own unattended
mode. It is what was measured, and in the mod its plans are replayed on the C# kernel before they are played,
but one solve in about 2,000 of the foresight-free run above allocated without bound, which inside the game is
a crash with nobody there to restart it.
"""
from __future__ import annotations

from pathlib import Path

from ..game import builds
from ..game.game_pin import frozen_copy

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


def plays(build=None) -> bool:
    """Whether CombatSolver plays the delegated fights of ``build`` (the build in use when None)."""
    return builds.get(build).combat == "combat_solver"


def session_policy(cfg) -> dict:
    """The settings CombatSolver runs with for as long as the agent has the game."""
    ab = cfg.autobattle
    return {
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
        # HP at an act 1 or 2 boss counts at a fifth, and nothing is saved at the run's last boss.
        "actTransitionBossHpStrategy": "ProgressionFirst",
        "finalBossHpStrategy": "ProgressionFirst",
        "maxCombatSolveSeconds": max(1, min(600, int(ab.solve_seconds))),
        "useRustCombatKernel": bool(ab.rust_kernel),
    }


def is_act_boss(encounter_type, act) -> bool:
    return str(encounter_type or "").lower() == "boss" and act in ACT_BOSSES_HEALED


def fight_policy(encounter_type, act, potions, act_boss_hp: int = 0) -> dict:
    """What CombatSolver is told for one fight: the potion prices that differ from its own.

    ``encounter_type`` is the room as the mod reports it ("monster", "elite", "boss"), ``act`` the act number
    and ``potions`` the potions on the belt as observed (dicts with the game's ``id``). ``act_boss_hp`` is the
    HP, lasting beyond the fight, that an ordinary potion must save before it is drunk at an act 1 or 2 boss;
    0 leaves CombatSolver's prices. Always sets the overrides, so the prices of the fight before never carry
    into this one.
    """
    prices = {}
    if act_boss_hp > 0 and is_act_boss(encounter_type, act):
        for potion in potions or []:
            pid = str((potion or {}).get("id") or "").upper()
            if pid and pid not in DEAR_POTIONS and pid not in OWN_RULE_POTIONS:
                prices[pid] = min(100, int(act_boss_hp))
    return {"potionHpThresholdOverrides": prices or None}


def describe(policy: dict) -> str:
    """A fight's policy in a line, for the log."""
    prices = policy.get("potionHpThresholdOverrides")
    if not prices:
        return "potions at CombatSolver's own prices"
    return "potions priced for an act boss: " + ", ".join(f"{pid} {hp} HP" for pid, hp in sorted(prices.items()))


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
