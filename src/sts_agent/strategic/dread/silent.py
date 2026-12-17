"""The Silent's Dread strategy: its standard deck guidance, then what Dread changes.

The Dread part is written from experienced players' Dread runs with the Silent (a Shiv win at 2 HP that began
with Poison for the early fights, a loss of a deck forced around one finisher, Poison decks limited by energy
and trigger order). Those runs were on game v0.113 and v0.114, so cards are named for what they do.

Adjusted on 2026-12-16 to the owner's guide of that day (``strategic.dread.general``), whose Silent runs are a
loose reference and not a pick list: an early shop no longer stabilises act 1, a deck that truly Blocks can
take more fights (its player's own regret was having dodged too much), and act 2 still fights for card rewards.

Extended on 2026-12-17 with the owner's second guide (``strategic.dread.general``), again a loose reference and
not a pick list: its Silent wins came from Weak multipliers and from an all-Block deck, and
said the opposite of the first guide on act 1: fight hallways for card rewards rather than lean on ? rooms.
The two settle as: act 1 fights hallways once the first damage card is held, ? rooms when HP cannot take a fight.
"""
from ..v0113 import silent as standard

PROMPT_VERSION = "silent-dread-planner-prompt-v0113-7"

DREAD = """\
THE SILENT IN DREAD (added to the text above; where they differ, this wins in a Dread run).
- EARLY FIGHTS ARE THE FIRST DANGER. Stabilise immediate damage before any scaling package: an early Poison or damage card was taken because Block alone could not beat the act 1 fights with several enemies. An early shop does not stabilise act 1 as it does at ascension 10: the first card rewards do, on a route of ? rooms, rest sites and the easier fights.
- POISON IS RELATIVELY BETTER IN DREAD THAN AT ASCENSION 10, because fights last longer and enemies carry more Block, Plating or damage reduction that Poison ignores; a slow Poison Power was bought in one deck because nothing else in it would ever kill, and refused in another as too slow. Decide it by the clock: count the turn Poison kills on against the HP this act's Dominion takes by then. Poison is right when the Poison card itself kills fast or the deck truly Blocks while it ticks, and is the slow scaling that loses otherwise. Poison multipliers and triggers need their order checked before they are counted.
- SHIVS ARE THE PLAN ONCE THE MULTIPLIER ARRIVES. Shivs need three things: generation that continues through the fight, multiplication (Accuracy and its upgrades), and a finisher that turns the Shivs played into one large hit; a Shiv attack that hits ALL enemies covers groups. Move from the early Poison cards into Shivs when the multiplier is held, not before. Under a Dominion or relic that limits cards played per turn the Shiv line cannot be carried out: choose the other option where the Dominion offers one, and do not build Shivs into such an act.
- HAND AND DRAW CONTROL IS THIS CHARACTER'S ANSWER TO DEAD CARDS. Cards that draw and discard, keep the hand for next turn or discard the hand for a new one throw away Withers, Beckons and Ascender's Banes before they hurt and find the key cards. A card that redraws the whole hand keeps more options held for a turn (to throw away Withers and find Block later) than played at once. Hand space is a limit of its own once Shivs fill it.
- BUY TURNS, NOT SMALL BLOCK. Taking Strength from ALL enemies for a turn and other cards that remove the enemy's damage are worth more when a Dominion adds enemy Strength or makes you Frail, where plain Block is cut.
- ENERGY IS OFTEN THE BINDING LIMIT. A hand of good cards the deck cannot pay for is the common failure: count energy before adding a third expensive card, and value energy and zero-cost cards accordingly.
- KEEP THE ENEMY WEAK. Weak on every enemy blunts their damage and makes a deck that multiplies damage against Weak enemies one of the Silent's winning plans; the enemy that applies Weak to you or removes your Strength is killed first.
- A DECK THAT TRULY BLOCKS FIGHTS MORE. The Silent wins either by killing fast or by taking no damage while slower damage works. The second kind can afford more fights than its low HP suggests, and such a run judged afterwards that it had dodged too much: say which of the two the deck is before choosing the route.
- A deck forced around one finisher that needs the draw pile arranged exactly lacked ordinary damage and lost. Take such a card only into a deck that already wins fights without it.
"""

DECK_GUIDANCE = standard.DECK_GUIDANCE.rstrip() + "\n\n" + DREAD

ELITE_GUIDANCE = """\
THE SILENT'S ROUTES IN DREAD. Follow the Dread route section. The Silent is fragile early and nothing heals it between fights, so act 1 picks the easier hallway fights for their card rewards (a run that skips through the act stays behind for good) and takes a ? room or a rest site instead only when HP cannot take the fight. Once the deck has immediate damage and Block beyond the starter it fights more: an act 1 elite is taken with those held, HP to spare and a rest site next to it, and planning none is for a deck that never got there. In act 2 the card rewards still matter: prefer fights to events and take an elite while this act's Dominion fights are being won cheaply, more readily with a deck that truly Blocks. In act 3 look for the route with almost no fights and rest on the way up. Say in the plan which elite, if any, is accepted and what would change that.
"""
