"""The Defect's Dread strategy: its standard deck guidance, then what Dread changes.

The Dread part is written from experienced players' Dread runs with the Defect (an Orb deck that stored damage
in a Dark Orb behind Frost and Focus, a zero-cost Attack deck, and losses that took too few card rewards or
reached the last boss with the engine obstructed). Those runs were on game v0.113 and v0.114, so cards are
named for what they do.

Adjusted on 2026-12-16 to the owner's guide of that day (``strategic.dread.general``), whose Defect runs are a
loose reference and not a pick list: elites are still taken in acts 1 and 2, and the Defect rests freely.

Extended on 2026-12-17 with the owner's second guide (``strategic.dread.general``), again a loose reference and
not a pick list: both its Defect wins came without Focus, one with no Orbs at all, and both
turned on Powers; the hallways under a Dominion were its hardest fights. Orbs are now one way to build the deck,
not the plan by default.
"""
from ..v0113 import defect as standard

PROMPT_VERSION = "defect-dread-planner-prompt-v0113-6"

DREAD = """\
THE DEFECT IN DREAD (added to the text above; where they differ, this wins in a Dread run).
- TAKE ENOUGH CARD REWARDS. The Defect's losing Dread runs had routed through events and taken too few cards: the starter does not scale, and the deck needs its damage plan and its Frost before act 2. Fights the deck wins cheaply are worth taking for the reward; a ? room is fine where the fight would cost real HP under the Dominion, whose hallways were often harder than the boss.
- POWERS MAKE A DEFECT DECK STRONG, NOT ORBS FOR THEIR OWN SAKE. Decks without Focus, and one with no Orbs at all, won on Powers that make every later turn stronger, draw and energy. Build the plan the rewards offer; an Orb card earns its place by what it does for that plan.
- A BOSS-KILLING PLAN COMES BEFORE MORE ORB VALUE. The plan that worked stores damage in one Dark Orb and Evokes it on purpose (a card that Channels Dark, a card that Evokes for a multiple, a card that returns either from the discard pile for access); a strong Lightning card was passed over for the Dark card because the deck still had nothing that killed a boss.
- DEFENSE EXISTS TO BUY THAT ORB TIME. Frost, Focus and Powers that add Block every turn are played first so the Dark Orb can grow; a turn spent attacking instead of setting them up is the mistake. A Focus potion is kept for the fight where the Orbs decide it.
- ORB SLOTS CUT BOTH WAYS. More slots help a payoff that counts Orbs and keep Frost in play, and they delay the Evoke of a Dark Orb that sits behind them: count how the deck Evokes before adding slots, and what else changes that count.
- LIMITS ON CARDS PLAYED PER TURN (a Dominion choice, a relic that wants few plays, a curse) enter every combo: a line of many cheap cards cannot be carried out under them, and a deck of a few Powers and Orbs loses little.
- SKIP WHAT THE ENGINE DOES NOT USE. A Power that needs Frost held for many turns and cheap energy cards were refused as too slow for the deck in hand; random card play was refused in a deck that worked. Under a Dominion that takes HP every turn, a Power that pays back after four turns is too late.
- THE ZERO-COST ATTACK LINE is a real second plan, also as a late change of course: zero-cost Attacks with the card that returns them all, Strikes removed to concentrate the deck. It suits act 1, where energy is tight, and is weak to limits on cards per turn.
- Powers are the upgrade targets at rest sites once the deck is built on them, and relics that upgrade cards free the rest sites for resting. Rest freely when HP is low: the winning runs reached the last boss at full HP with a full potion belt.
"""

DECK_GUIDANCE = standard.DECK_GUIDANCE.rstrip() + "\n\n" + DREAD

ELITE_GUIDANCE = """\
THE DEFECT'S ROUTES IN DREAD. Follow the Dread route section. Nothing heals the Defect after a fight and its deck is slow to start, so act 1 needs fights for their card rewards more than it needs elites: prefer hallway fights the deck wins cheaply, and take an elite once Frost or non-starter Block and a real damage source are held, with a rest site next to it. In act 2 elites are still taken while the Block engine is in play early enough under this act's Dominion; question one when the Dominion is harsh and no potion is held. In act 3 plan no elite and arrive at the bosses with potions for the setup turns. Say in the plan which elites are accepted and what the deck must hold before each.
"""
