"""The Ironclad's Dread strategy: its standard deck guidance, then what Dread changes.

The Dread part is written from experienced players' Dread runs with the Ironclad (one win built on Block that
becomes damage with five early elites and none in act 3; losses of Exhaust and resource decks that never
solved damage). Those runs were on game v0.113 and v0.114, so cards are named for what they do.
"""
from ..v0113 import ironclad as standard

PROMPT_VERSION = "ironclad-dread-planner-prompt-v0113-3"

DREAD = """\
THE IRONCLAD IN DREAD (added to the text above; where they differ, this wins in a Dread run).
- The healing after every fight is worth more here, because every Dominion fight takes HP, and it is why the Ironclad can fight more than the other characters. It does not replace an answer to the fight.
- BLOCK THAT BECOMES DAMAGE WON DREAD. A deck whose Block cards are also its damage (large Block from few cards, upgraded Defends, Shrug It Off and other Block that draws, then Body Slam as the hit) defends and kills with the same cards, which is what a Dominion that taxes both asks for; such a start justified several early elites. Its weakness is drawing the two halves together: a card that puts a key card back on top of the draw pile (Headbutt) and upgrades that add draw are part of the engine, not extras. Read each piece's text on this game version before counting on it.
- IMMEDIATE DAMAGE IS STILL NEEDED. Runs with a working Exhaust or energy engine lost because nothing in the deck killed: an engine that draws and gains energy needs a payoff that ends fights. Solve damage (one big hit or damage that grows quickly) before feeding the engine, and take the big hit when damage is what limits the next fights.
- SLOW POWERS ARE JUDGED BY THE DOMINION. A Power that needs a setup turn and pays late (Demon Form, slow Block Powers) was refused in a deck that was winning with fast Block and damage. Take one in Dread only when the deck can play it in the first two turns and survive that turn under this act's Dominion; under a Dominion that takes HP every turn or weakens you on turn 2, prefer scaling that pays the turn it is played.
- Strength and Dexterity loss, Weak and Frail from a Dominion cut many small hits and small Blocks most: few large cards and Block that does not depend on Dexterity hold their value. Enemy Strength from a Dominion makes multi-hit enemies the dangerous ones: Weak is still not a need, so answer them with more Block per card and faster kills.
- Cheap debuffs (Taunt and the like) strip Artifact before the Vulnerable that matters.
- ACT 3: no elites, refill the potion belt, and prepare access to the key attack (its upgrade, the card that returns it, draw) before the two bosses.
"""

DECK_GUIDANCE = standard.DECK_GUIDANCE.rstrip() + "\n\n" + DREAD

ELITE_GUIDANCE = """\
THE IRONCLAD'S ROUTES IN DREAD. Follow the Dread route section; the Ironclad is the character it lets fight most, because the starting relic gives back part of what each fight costs. In act 1 take elites while the deck holds immediate damage and Block beyond the Defends, and more of them when an engine that both defends and kills is already working; press that advantage while it lasts instead of routing for a card the deck may never see. In act 2 judge each elite under the Dominion and the boss the deck still has to answer. In act 3 plan no elite. Say in the plan which elites are accepted and what the deck must hold before each.
"""
