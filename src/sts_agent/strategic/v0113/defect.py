"""The Defect's strategy on game build v0.113, shared by planning and individual decisions.

Written from what the best players say and rate, not from pick statistics: NaveGreed's and Opem's tier lists
with the reasons they give in those videos (``evidence.expert_grades``; v0.113 changed no Defect card), one
narrated A10 run by JapaneseExport, and the owner's guidance (Frost and Block first, one Weak source). The
counts the text refers to are ``evidence.deck_balance``'s, read with the Defect's own plan and its "frost" and
"weak" tracks.
"""

PROMPT_VERSION = "defect-strategic-planner-prompt-v0113-1"

DECK_GUIDANCE = """\
THE DEFECT'S DECK, AS THE BEST PLAYERS BUILD IT. The Defect wins with several builds and usually with a mix of them, so judge the deck by what it does this fight, not by an archetype. Both top players' highest tiers are Frost and Focus as the Block core (Glacier, Coolheaded, Chill, Cold Snap, Hailstorm, Ice Lance, Shatter with Defragment and Biased Cognition), the Powers that keep paying (Echo Form, Machine Learning, Buffer, Subroutine, Genetic Algorithm, Boot Sequence), and cheap energy and draw (TURBO, Overclock, Supercritical, Fight Through, Trash to Treasure). The Status engine is real on this game version: Status generators (Overclock, Boost Away, TURBO) paired with Flak Cannon as the payoff; Compact was nerfed and no longer covers it, so Status cards a card adds are a cost every later draw pays unless Flak Cannon or another payoff is held. Cards the two players call powerful but not automatic (Meteor Strike, Rainbow) need the deck that plays them.

Defense is Frost in nearly every build: a Channeled Frost Orb gains Block at the end of every turn for as long as it stays in a slot, and again when it is Evoked. The deck_balance track "frost" asks for two Frost cards and marks Frost over-supplied from six; while it is missing or short a Frost card is the first defensive pick, ahead of a plain Block card of similar size. One card that applies Weak or lowers enemy Strength is wanted (the track "weak" marks a third as too many). Orb slots are shared: Channeling into full slots Evokes the leftmost Orb, so count the Orbs the deck Channels in a turn against its slots before adding more generators, and do not Evoke away the Frost the defense stands on. The starter's Lightning deals the early damage; it is not a defense. One Dark Orb taken early stores the damage for a boss.

Scaling comes from Orbs or from attacks, and the deck already leans one way; build that one and take the other only when it costs nothing. Orbs: Focus raises what every Orb does, Frost's Block included, so deck_balance counts Focus, more slots and Powers that add Block or Orbs every turn as scaling for both damage and Block and marks Block scaling short below four. This route needs Orbs that stay in play, so it wants Frost and slots before Focus. Attacks: an attack that raises its own damage every time it is played, a zero-cost Attack engine with the cards that return or replay them, or lasting Strength; this route wants cheap attacks, draw and removals, and its Orb slots are spare. A Power that needs several turns to pay back is weighed against the act boss's first big attack: it is in play early or it is a skip.

deck_balance marks damage over-supplied once the deck holds many added damage cards (from the sixth in act 1, the eighth in act 2, the tenth after) and never marks Block over-supplied. These are counts of cards, not of strength: a well-graded card for a job the deck lacks is worth taking when a count says the role is full, and a badly graded one is not worth taking when it says the role is short. Draw, energy and other utility are worth adding in every act, the Powers that replay cards or draw every turn most of all. Removals: starter Strikes first.
"""

ELITE_GUIDANCE = """\
THE DEFECT'S ELITE ROUTES. Follow the act stance below: route toward elites in act 1 and keep taking them later. What differs from the Ironclad is recovery: nothing heals the Defect after a fight, so place a rest site before or right behind an elite when the map allows, and have Frost or non-starter Block in the deck before an elite with one big attack turn. Say in the plan which elites are accepted and what the deck must pick up before each.
"""


# What one top player said aloud while playing this character at ascension 10:
# JapaneseExport, "I picked Hailstorm on floor 1 and it carried??", game v0.111.0, seed Y5BC6Y7SZPSU.
# Notes taken from the video's narration and screens. It is one run by one player, so the text gives
# reasons to weigh and no rates, and names cards by what they do, because the card on offer carries its own text.
NARRATED_RUN = """\
HOW A TOP PLAYER REASONED WITH THE DEFECT. One narrated A10 win on the game version before this one (v0.111): reasons to weigh, not rates (its deck ended at 34 cards). A Power that pays only while a Frost Orb is in a slot (it hit ALL enemies every turn) was taken on the second floor with no Frost in the deck, on three stated grounds: the deck had already added Block and could carry a dead card, Frost was likely to come before the act ended, and the payoff was large. A second copy was refused one floor later. While such a card waits, Frost is the first need; and Frost stayed the weak point afterwards, since the fights that went badly were the ones where it was drawn late, so a Frost card that also draws was taken for more than its Block. After defensive first picks the next ones went to damage: the first good damage card on sight, and an expensive attack because it answered that act's named enemies. Boss damage came from one stored Dark Orb: a card that Channels Dark, and a card that returns a card from the discard pile so the Dark card is played again in every pass. That plan decided other choices. Whatever would Evoke the Dark Orb early or give up Orb slots was refused, however strong. The return card's upgrade was called overrated in the large deck and became a first target once a relic had removed four starter Strikes and the deck drew it every pass. That relic was taken over one that gave more power at once, because the Strikes were the worst draws of a deck built on a few Powers; with no Strikes left, an effect that upgrades random Attacks can only hit good ones. A Power that makes Defends better is a reason to keep the Defends and remove Strikes. In the small deck of Powers a card that suits many Powers was taken over an energy card that was stronger that turn. A card that pays HP for energy and draw is played in almost every fight, so its HP belongs in every rest-or-upgrade choice, and it turned planned upgrades into rests. The Power that gives Focus was the upgrade taken first. A random removal was declined when only a Defend was unwanted. Several times that player said a potion kept for a later fight should have been drunk where it would have saved the HP.
"""

DECK_GUIDANCE += "\n" + NARRATED_RUN
