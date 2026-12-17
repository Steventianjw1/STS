"""The Necrobinder's Dread strategy: its standard deck guidance, then what Dread changes.

The Dread part is written from experienced players' Dread runs with the Necrobinder, the character with the
most Dread evidence (wins with a 35-card Osty deck and with concentrated burst under Withers, losses of a
76-card deck that could not find its cards and of early decks short of damage to ALL enemies). Those runs
were on game v0.113 and v0.114, so cards are named for what they do.

Adjusted on 2026-12-16 to the owner's guide of that day (``strategic.dread.general``), whose Necrobinder runs
are a loose reference and not a pick list: both aimed at one large turn with a damage multiplier in place of
slow scaling, kept a branch open for more elites, and did not route to a second shop for a removal alone.

Extended on 2026-12-17 with the owner's second guide (``strategic.dread.general``), again a loose reference and
not a pick list: its player calls the Necrobinder the hardest character by a lot. Both of its
wins also went for one huge multiplier, upgraded rather than rested in act 2, added one efficient Block card for
the long act 3 fights, dropped elites as soon as HP was low, and refused curses and debt for relics.
"""
from ..v0113 import necrobinder as standard

PROMPT_VERSION = "necrobinder-dread-planner-prompt-v0113-7"

DREAD = """\
THE NECROBINDER IN DREAD (added to the text above; where they differ, this wins in a Dread run).
- ONE LARGE TURN WITH A MULTIPLIER, NOT SLOW SCALING. The decks that won aimed to kill in the first turns: energy, a way to fetch or replay the key card, a damage multiplier and one large hit, with a second finisher behind it. Always look for the multiplier. Doom or growth that needs many turns to matter was refused as too slow, and damage that works at once is taken early because the first fights need it.
- OSTY'S ATTACKS CARRY DREAD. Osty's damage does not use your Strength, so it pushes through a Dominion that removes Strength or makes you Weak; Osty attacks, the cards that make him attack again and the support that draws and replays them recur in the decks that went furthest. That is not "take every attack": each one is judged by whether the deck can reach and pay for it.
- SPEED OF SETUP AND ORDER OF PLAY MATTER MORE THAN RAW BLOCK. Removing or transforming Strikes lets Osty be built up in the first turns. Under a Dominion with a penalty for kills or for a turn, sequence the kill and the Block around it (finish an enemy with the Block for its explosion already gained). Keep Weak on the enemy.
- SCALING MUST FIT THE ROUTE. An attack that grows each time it is played cannot grow on a route that dodges fights: take a Power that scales inside each fight instead when the plan is to skip hallways. Timing of the big single cards (the hit that kills when the enemy is low, the card that calls it) is planned, not hoped for.
- CONCENTRATED BURST UNDER DEAD DRAWS. Against a boss or Dominion that fills the draws with dead cards, blocking does not win: two copies of the multiplier for the first attack of the turn, a card that makes the enemy take more damage, and one large attack, with two ways to strip Artifact first. Copying a slow Power was refused there as too slow.
- ACCESS AND REUSE ARE PART OF THE DAMAGE PLAN: cards that fetch from the draw or discard pile, return a card to the hand, or replay the first card each turn make the one big attack arrive on the turn it is needed. Random card play wastes the multiplier on a weak card and was refused.
- DECK SIZE. A deck of about 35 cards won and a deck of 76 could not find its key cards at the last boss: every added card is weighed against access, and removals keep their priority from act 2 on.
- KILL ORDER. An enemy that downgrades or damages the deck's cards is killed first. Early fights with several enemies need damage to ALL enemies before the first of them, or the route avoids them.
- A card that makes the first turn safe or keeps key cards for the right turn is worth more under a Dominion that punishes turn 2.
- ONE EFFICIENT BLOCK CARD FOR ACT 3. A burst deck treats Block as a lost cause in hallways, yet the act 3 boss that binds cards runs long fights where staying alive matters more than burst: before act 3, hold one efficient Block card or a Power that Blocks every turn.
- FIND THE LINE THAT DOES NOT DIE before the line that deals most, in every fight; a card whose effect stops at low HP is tracked even in easy fights.
"""

DECK_GUIDANCE = standard.DECK_GUIDANCE.rstrip() + "\n\n" + DREAD

ELITE_GUIDANCE = """\
THE NECROBINDER'S ROUTES IN DREAD. Follow the Dread route section. The Necrobinder has the lowest HP of the five and nothing heals it after a fight, and it is the hardest character to win Dread with, so every elite is chosen, and dropped as soon as HP runs low: in act 1 take one when the deck holds its hallway answers (Weak, Block beyond the Defends, damage to ALL enemies or Doom on ALL enemies for groups) and Osty's HP can absorb the elite's big turns, with a rest site next to it. Act 1 may plan none, on a route that keeps a branch open where elites can be added if a reward, an event or potions make the deck stronger. From act 2 route to a shop when the gold has a named purchase (a second shop for a removal alone is not worth a worse route), and take an elite only when the Dominion's fights are being won cheaply. A route that skips most fights is right only for a deck whose scaling does not need fights to grow. In act 3 plan no elite unless the deck is clearly winning, and keep the potions for the two bosses. Say in the plan which elites are accepted, where the shop and rest sites fall, and what would change it.
"""
