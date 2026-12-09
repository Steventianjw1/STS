"""The Regent's Dread strategy: its standard deck guidance, then what Dread changes.

The Dread part is written from experienced players' Dread runs with the Regent (a win that concentrated on a
few Powers set up on turn one and skipped most of act 3, and early losses to act 1 fights). Those runs were
on game v0.113 and v0.114, so cards are named for what they do.
"""
from ..v0113 import regent as standard

PROMPT_VERSION = "regent-dread-planner-prompt-v0113-2"

DREAD = """\
THE REGENT IN DREAD (added to the text above; where they differ, this wins in a Dread run).
- ACT 1 KILLS THE REGENT FIRST. Early damage and Block come before anything clever: a deck that skips them dies in the first act. Keep Weak and Vulnerable on the enemy through the fight, keep Star gain and Star cost in balance from the first picks, and refuse cards that look strong and do nothing in the first act (expensive Star costs with no income, payoffs with nothing to pay them).
- A FEW HIGH-IMPACT POWERS, SET UP ON TURN ONE. The deck that won concentrated on a small number of Powers that each change the fight (a Forge or sword Power, a Power that deals damage every turn, a Power that pays for cards created during the fight, a form that multiplies the turn) and upgraded them so that turn one could play them; cards created during a fight feed relics and Powers that count cards played or created. Under a Dominion that leaves only the first turn clean, that turn-one setup is the plan, and the choice between limiting cards per turn and a weak first turn is made for it.
- IMMEDIATE OUTPUT AND DRAW-ORDER RESILIENCE OVER GREEDY LINES when a Dominion removes Strength and Dexterity or adds Frail: a fight with a large reward was refused because the modifier, Frail and a bad draw could together cost about 50 HP.
- ONE STRONG POWER PAIR IS NOT A BOSS PLAN. A scaling form with one support Power was judged not enough for a boss that fills the draws with dead cards; a second source of damage that pays every turn was added for that boss. Check the plan against the act 3 bosses while there is still time to add to it.
- UPGRADES AND REST SITES go to the Powers the turn-one setup needs. A full heal before the last stretch was taken over one more upgrade.
- GAMBLES NEED SUPPORT. An event fight for a large reward was taken at high HP with a damage potion, an attack that hits ALL enemies and upgrades in hand, not bare.
- KEEP ROUTE SKIPS FOR ACT 3. A relic that lets the route jump rooms was saved and then spent to pass almost every act 3 fight.
"""

DECK_GUIDANCE = standard.DECK_GUIDANCE.rstrip() + "\n\n" + DREAD

ELITE_GUIDANCE = """\
THE REGENT'S ROUTES IN DREAD. Follow the Dread route section. Nothing heals the Regent after a fight. In act 1 take an elite only when the deck can spend its Stars in the first turns and holds non-starter Block and damage for the elite's big turn, with a rest site next to it; two elites in a row with no potions and no rest site between them is refused. In act 2 skip fights that pay little under the Dominion and plan at most one elite behind a rest site. In act 3 pass every fight the route allows. Say in the plan which elites are accepted and what the deck must hold before each.
"""
