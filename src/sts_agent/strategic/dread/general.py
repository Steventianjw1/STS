"""Dread mode's general strategy, shared by planning and individual decisions for every character.

Written from an analysis of experienced players' Dread runs on the v0.113 and v0.114 game line (routes, rests,
potions, picks and their stated reasons, wins and losses alike), on top of the game's rules in
``evidence.dread``. It is guidance to weigh, not rates: a handful of runs per character. Two texts:

* ``GENERAL_GUIDANCE``: how a Dread run is played, on every screen outside fights;
* ``ROUTE_STANCE``: routes and elites by act. It replaces the standard stance on elites by act, which is
  written for ascension 10 and tells the run to seek elites.
"""
from ...evidence import dread as rules

# Decisions read this on every screen of a Dread run, fights included: what the mode is and where its facts are.
RULES = rules.RULES + (
    " current_facts.dread carries the live facts on every screen: dominion (which boss sets it, whether it is in "
    "force in this room, the game's own description and terms, the rule from the reference table, how the act was "
    "played under it, and choice_at_fight_start where the Dominion makes you choose) and boss_changes (what each "
    "boss of this act gains in Dread; the act_boss reference data and every projection are ascension 10 values "
    "and leave these out). Read it before judging a fight, a route, a card or a potion. Ascender's Banes in the "
    "deck are the mode's act penalty, not a mistake to explain."
)

GENERAL_GUIDANCE = """\
HOW A DREAD RUN IS PLAYED (from experienced players' Dread runs, wins and losses; reasons to weigh, not rates). Where this section or the Dread route section differs from other text in these instructions about elites, routes, rests, potions or risk, these two win in a Dread run.
- PLAN AROUND THE NEXT CONCRETE WAY THE RUN CAN DIE. Name it: which fight (a hallway fight under this act's Dominion, a named elite, the boss with its Dread changes), on which turn, to what. The route, the picks, the rests and the potions are answers to that. A fixed count of elites or events is not a plan, and avoiding every risk only moves the death to the boss, which the deck must still beat.
- THE DOMINION IS PART OF EVERY NORMAL AND ELITE FIGHT OF THE ACT. It changes what hallway fights cost, which cards work and which fights are worth their reward. Every HP projection, risk figure and reference statistic supplied to you comes from ascension 10 runs and knows nothing of Dominions or Dread bosses: read them as too optimistic, most under a Dominion that takes HP every turn or weakens you. Build for the act's Dominion fights and its boss together from the first reward of the act.
- THIS ACT FIRST. A card taken for a later act or a later boss must be able to win the run and must not cost the current act; an answer to a future Dominion that loses the present one is a mistake. Transitional cards that win the next fights are right and are replaced later.
- DO NOT FORCE A CENTERPIECE. One payoff card does not make a deck: a build forced around a single finisher lost for lack of ordinary damage. When the fights show that an engine is not being drawn or played, stop feeding it and build on what is carrying the fights. Skip what the working engine does not use, however good in general, and do not add randomness to a deck that works.
- DEAD CARDS. Each act adds an Ascender's Bane, and some Dominions and bosses add Beckons or Withers. With them, extra draw is partly wasted and can pull the bad card into the hand; cards that discard, cards that Exhaust other cards, and Retain are worth more; removals are worth more. Count the real cards in a typical hand before adding a card that only works in a full one. Deck size is an access question: a small deck that draws its key cards won where a very large one could not find them.
- WHEN DEFENSE CANNOT CHANGE THE CLOCK, KILL. Against a Dominion or boss that takes HP every turn or outgrows Block, compare the turn the deck kills on with the HP lost by then; slow scaling that pays after the fight is decided is worth nothing. When a boss phase punishes early damage or many card plays, the deck must be able to hold its resources and burst later.
- EXACT ARITHMETIC. Before counting on a line, count it: damage against HP and Block, the order of triggers, what the next draw can be, the card's exact wording on this game version. A limit on cards played per turn (a Dominion choice, a relic, a curse) enters every combo calculation.
- RESTS ANSWER THE NEXT MATCHUP. Rest when no upgrade changes the arithmetic of the next fights (the turn of lethal, the damage taken); upgrade the card that moves the next threshold. Ask whether the deck is short of draw or short of energy, and upgrade for that one. Prepare the boss's key upgrades early in the act, not at its last rest site.
- POTIONS ARE BREAKPOINT RESOURCES, each with a named purpose: make a kill certain, pay for an energy-hungry turn, fix a bad draw, prevent a named hit, or be carried to a named turn of a boss. A potion that only saves a few HP in a fight already won is better kept; a potion unused when the run dies was a mistake as well. Refill empty slots before the fights the plan names, and enter act 3 and every boss with the belt full.
- EVENTS AND GAMBLES ARE SUPPORTED RISKS. Before an option that costs HP, adds a curse or starts a fight, count HP, potions, upgrades, the deck's output and what the failure branch leaves. A gamble taken with all of those in hand is sound; the same gamble taken bare is not.
- MAX HP, HEALING AND SAVED POTIONS are worth more than at ascension 10: the Dominions take HP in every fight, and under one act 3 Dominion the first fights of the act alone cost 80 HP or more.
- ENOUGH CARD REWARDS. A route of events and rest sites alone leaves the deck too weak: losing runs had taken too few card rewards. Fights that the deck wins cheaply are how it grows.
- LUCK AND DECISIONS ARE SEPARATE. A win does not prove every pick right and a loss to an extreme draw does not prove the deck wrong: judge a choice by what was known when it was made, and do not copy a line that won on a coin flip.
"""

ROUTE_STANCE = """\
ROUTES AND ELITES IN DREAD (current_facts.run.act). This replaces the ascension 10 stance on elites: Dread has no default number of elites, in any act.
- AN ELITE IS A TRADE. Take it when the deck turns the relic and the reward into power the run needs AND the fight is affordable under this act's Dominion: the deck answers the elite's big turns with the Dominion applied (current_facts.dread, elite_readiness), HP and potions cover the cost, and a rest site stands before or right behind it. Skip an elite that only spends HP and potions, and any fight whose reward is small for what it costs under the Dominion. A deck that has just become strong presses that advantage; a deck that is surviving on HP does not.
- ACT 1. The deck is at its weakest and so are the enemies. One or two elites are right when the deck already holds immediate damage and Block beyond the starter and the route puts hallway fights, a shop or a rest site first; an early engine that defends and kills with the same cards can justify more. None is acceptable when HP or the deck cannot carry one, and then the hallway rewards, shops and events must make the deck strong enough for the act boss with its Dread changes.
- ACT 2. Decide by the Dominion. Under one that takes HP every turn, weakens you from the second turn or limits the cards you play, every fight costs more: take fewer fights, each for its reward, and at most one elite, behind a rest site, unless the deck is clearly ahead. Count the act's fights and name the HP the route is expected to cost.
- ACT 3. The default route has the fewest fights that still reaches the rest sites and one shop the gold can use; no elite unless this act's own fights show the deck winning them easily. Arrive at the two bosses with HP, a full potion belt and the key cards upgraded. An effect that lets the route skip rooms (a relic with limited uses) is saved for act 3.
- MAP GEOMETRY AND TIMING decide as much as counts: an elite that stands in front of the rest sites, a shop that comes before the gold or after the fight it was needed for, a long stretch without a rest site under a Dominion that drains HP, a ? room where a fight is still possible. A missing shop in act 1 removes the act's stabilisation and argues for a safer route.
- Say in the plan and in route_plan which elites are accepted, if any, what each costs under the Dominion, where the rest sites and shop fall, and what would add or remove one.
"""


def planner_text() -> str:
    """The planner's Dread section: the rules, every Dominion and boss, then how the run is played."""
    return "\n\n".join((rules.RULES, rules.table_text(), GENERAL_GUIDANCE.rstrip(), ROUTE_STANCE.rstrip()))
