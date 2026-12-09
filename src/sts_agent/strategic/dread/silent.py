"""The Silent's Dread strategy: its standard deck guidance, then what Dread changes.

The Dread part is written from experienced players' Dread runs with the Silent (a Shiv win at 2 HP that began
with Poison for the early fights, a loss of a deck forced around one finisher, Poison decks limited by energy
and trigger order). Those runs were on game v0.113 and v0.114, so cards are named for what they do.
"""
from ..v0113 import silent as standard

PROMPT_VERSION = "silent-dread-planner-prompt-v0113-2"

DREAD = """\
THE SILENT IN DREAD (added to the text above; where they differ, this wins in a Dread run).
- EARLY FIGHTS ARE THE FIRST DANGER. Stabilise immediate damage before any scaling package: an early Poison or damage card was taken because Block alone could not beat the act 1 fights with several enemies. With no shop in act 1 to stabilise the deck, prefer the safer route.
- POISON IS RELATIVELY BETTER IN DREAD THAN AT ASCENSION 10, because fights last longer and enemies carry more Block, Plating or damage reduction that Poison ignores; a slow Poison Power was bought in one deck because nothing else in it would ever kill, and refused in another as too slow. Decide it by the clock: count the turn Poison kills on against the HP this act's Dominion takes by then. Poison multipliers and triggers need their order checked before they are counted.
- SHIVS ARE THE PLAN ONCE THE MULTIPLIER ARRIVES. Shivs need three things: generation that continues through the fight, multiplication (Accuracy and its upgrades), and a finisher that turns the Shivs played into one large hit; a Shiv attack that hits ALL enemies covers groups. Move from the early Poison cards into Shivs when the multiplier is held, not before. Under a Dominion or relic that limits cards played per turn the Shiv line cannot be carried out: choose the other option where the Dominion offers one, and do not build Shivs into such an act.
- HAND AND DRAW CONTROL IS THIS CHARACTER'S ANSWER TO DEAD CARDS. Cards that draw and discard, keep the hand for next turn or discard the hand for a new one throw away Withers, Beckons and Ascender's Banes before they hurt and find the key cards. A card that redraws the whole hand keeps more options held for a turn (to throw away Withers and find Block later) than played at once. Hand space is a limit of its own once Shivs fill it.
- BUY TURNS, NOT SMALL BLOCK. Taking Strength from ALL enemies for a turn and other cards that remove the enemy's damage are worth more when a Dominion adds enemy Strength or makes you Frail, where plain Block is cut.
- ENERGY IS OFTEN THE BINDING LIMIT. A hand of good cards the deck cannot pay for is the common failure: count energy before adding a third expensive card, and value energy and zero-cost cards accordingly.
- A deck forced around one finisher that needs the draw pile arranged exactly lacked ordinary damage and lost. Take such a card only into a deck that already wins fights without it.
"""

DECK_GUIDANCE = standard.DECK_GUIDANCE.rstrip() + "\n\n" + DREAD

ELITE_GUIDANCE = """\
THE SILENT'S ROUTES IN DREAD. Follow the Dread route section. The Silent is fragile early and nothing heals it between fights, so act 1 leans on events, shops and the easier fights until the deck has immediate damage and Block beyond the starter; an act 1 elite is taken only with those held, HP to spare and a rest site next to it, and act 1 may plan none. In act 2 take an elite only when this act's Dominion fights are being won cheaply. In act 3 look for the route with almost no fights. Say in the plan which elite, if any, is accepted and what would change that.
"""
