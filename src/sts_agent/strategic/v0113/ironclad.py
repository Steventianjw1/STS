"""The Ironclad's strategy on game build v0.113, shared by planning and individual decisions.

One combined strategy, written from what the best players say and rate and not from pick statistics: every
source weighs the same and none is named or set against another in the text (owner's rule of 2026-12-09).
Sources: the tier lists and their reasons (``evidence.expert_grades``, which also lists what v0.113 changed
since), and the owner's guidance (damage that scales comes first, Weak is not a need; their card notes are in
``evidence.card_strength``). The counts the text refers to are ``evidence.deck_balance``'s, read with the
Ironclad's own plan.
"""

PROMPT_VERSION = "ironclad-strategic-planner-prompt-v0113-2"

DECK_GUIDANCE = """\
THE IRONCLAD'S DECK, AS THE BEST PLAYERS BUILD IT. The starter already hits hard and the starting relic heals after every fight, so the deck is not built by adding attacks. The highest tiers are engines, not raw damage: cards that draw and give energy (Offering, Bloodletting, Pommel Strike, Battle Trance, Burning Pact, Forgotten Ritual while the deck Exhausts every turn), the Exhaust package that pays for them (Dark Embrace, Feel No Pain, Second Wind, Corruption) and Block that grows or repeats (Unmovable, Crimson Mantle, Colossus). Take those on sight in every act (the first copy; a second only for a job you can name, a third never: deck_balance.rules.copies); an Exhaust package is built on once it exists. The cards rated near the bottom are plain attacks and small tricks (Perfected Strike, One-Two Punch, Infernal Blade, Havoc, Thunderclap): one more of them is a skip whatever the deck lacks.

What that deck must still answer, in the order runs fail: (1) fights with several enemies: take the first good attack that hits ALL enemies you see (Inferno is the best; the common ones are weak on their own merits, so take one only while this deck still loses to several enemies), and do not take a second while the first is held; (2) the act boss's long fight: damage that grows. The Ironclad wins most runs by scaling its damage (owner's guidance, and the grades agree), so the utmost goal of the deck is damage that grows during a fight (lasting Strength, a Power that deals or multiplies damage, an attack that raises its own damage; Primal Force and Corruption as the reliable boss scalers, Demon Form when it is taken early and the deck can afford its setup turn, Barricade only in a deck built on Block that stays, Tear Asunder rather than Rampage), and standing_plan names the scaling the deck is building toward. Block is often necessary but comes second: it keeps the deck alive while the scaling arrives. (3) Vulnerable that lasts: it should not rest on Break alone, because a boss with Artifact strips it; Tremble and Taunt are the repeatable sources, and Taunt replaces Iron Wave.

Weak is not a need for the Ironclad (owner's guidance): its card pool has almost no Weak source, and a missing Weak source is never a deck_needs entry. Answer the hits Weak would have softened with Block in other forms: Block cards beyond the starter's Defends, Block that grows, Block that also does something else, and draw that finds it.

deck_balance counts the deck by this plan. Damage scaling leads the first picks and the later ones and is short below two sources and full at four; Block scaling is short below four; the track "flow" counts the cards that draw or give energy and is always marked wanted, so such a card passes at any count. Damage is marked over-supplied once the deck holds several added attacks (from the fifth in act 1, the seventh in act 2, the eighth after) and Block is never marked over-supplied. These are counts of cards, not of strength: a well-graded card for a job the deck lacks is worth taking when a count says the role is full, and a badly graded one is not worth taking when it says the role is short. So in act 1 secure the attack that hits ALL enemies and the big hit the elites ask for, then stop adding attacks; answer a boss that asks for more damage by upgrading and removing, not by a tenth attack.

Removals: starter Strikes go first, with curses; later a card that no longer earns its draw (a C or D card that does no job the deck needs) is a removal target like a Strike is. A card with a lasting cost per play (Max HP, a curse or Wound added) may be played in most fights: judge it by that cost times the fights remaining.
"""

ELITE_GUIDANCE = """\
THE IRONCLAD'S ELITE ROUTES. Follow the act stance below; the Ironclad is the character it describes best, because the starting relic gives back part of what each fight costs. Take elites for their relics in every act while the deck is on pace: by the act 1 boss a deck that carries that route holds an attack that hits ALL enemies, a big or scaling hit, two or three Block cards beyond the Defends, a first damage-scaling source and one or two energy or draw cards. Say in the plan which elites are accepted and what the deck must pick up before each.
"""
