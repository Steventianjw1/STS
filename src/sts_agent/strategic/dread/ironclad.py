"""The Ironclad's Dread strategy: a deck plan of its own, built on fast damage.

It no longer starts from the standard deck guidance. That text is written for ascension 10, where the best
players' top tiers are draw, energy and Block engines; followed in Dread it built a slow deck: the simulated run
of 2026-12-10 (trace 20261210T061458Z-ce517e, lost on floor 37) held 31 cards with seven Powers, parts of four
engines, all five Strikes and two upgrades, dealt about 23 damage a turn, rewrote its plan 18 times, bought slow
relics and Block Powers at shops with the removal affordable, and kept two Foul Potions for gold no action can
collect while refusing a Flex Potion and a Radiant Tincture. The owner's instruction that day: rebuild the
Ironclad's Dread strategy around fast damage and lean on what the experienced players say of their own runs.

Sources, none named in the text (owner's rule of 2026-12-09): the players' narrated Dread run with the Ironclad on
v0.114 (a win on Block that becomes damage, five elites in act 1 and none in act 3, Bludgeon and Mangle taken
when immediate damage limited the deck, Stone Armor, Demon Form and Rampage refused as too slow or unwanted,
Strike removal, an Attack Potion and draw bought at the shop, the potion belt refilled for the two last bosses),
their accounts of the character on v0.111 (fights with several enemies and boss damage as the two ways it loses,
Strength that needs attacks to turn into kills, Block that must lead somewhere, Body Slam in very small decks,
Bludgeon and Breakthrough as damage a deck sometimes needs), and that simulated loss. One Dread win is a narrow
base: the numbers here are reasoned, not measured. ``evidence.deck_balance`` counts a Dread Ironclad deck by the
same plan (``DREAD_PLANS_V0113``).
"""

PROMPT_VERSION = "ironclad-dread-planner-prompt-v0113-4"

DECK_GUIDANCE = """\
THE IRONCLAD IN DREAD: A SMALL DECK THAT KILLS FAST. This is the Ironclad's whole deck plan in a Dread run, written from experienced players' own Dread runs with it. Where the best players' guide above (graded at ascension 10, where engines lead), a card's grade, the shop's order of purchases or any other text in these instructions differs from this section, this section wins. The reason is the mode: every Dominion fight charges for each turn it lasts (HP every turn, debuffs, enemy Strength, Plating, dead cards drawn), so the turn the deck kills on decides what a fight costs, and the starting relic's healing repays only short fights. A deck of engine parts that needs three turns to set up loses HP in every hallway and reaches the bosses with nothing left. That is how this agent's Dread Ironclad died.

ONE KILL PLAN, KEPT. From the first rewards of act 1 the deck has one way of ending fights, made of cards it HOLDS. standing_plan names it: the first deck_needs entry is what that plan still lacks, and engine lists its pieces once two are held. Judge every later choice (card, shop, removal, upgrade, potion, event) by one question: does the deck kill sooner, or draw its kill cards sooner, with it? Keep the plan from one revision to the next. Rewrite it only when this run's fights show it is not being drawn or played, or the deck now holds a clearly stronger kill plan, and say which in change_note. One costly fight, a new act's Dominion or a strong offer for a different engine is not a reason: answer those inside the plan (an upgrade, a removal, a potion, one card), not with a new goal. The kill plans these runs were won with, chosen by what the first rewards offer:
- BIG HITS INTO VULNERABLE. Bash, Uppercut or another source of Vulnerable, then heavy attacks (Bludgeon, Mangle, any large single hit), one attack that hits ALL enemies for the fights with several, and upgrades on the heaviest cards. This is the default, because almost every reward can feed it.
- BLOCK THAT BECOMES DAMAGE. Body Slam with large Block from few cards (Expect a Fight as v0.113 reworked it, upgraded Defends, Shrug It Off) and Headbutt to put the key card back on top of the draw pile. It defends and kills with the same cards and justified several early elites. Its weakness is drawing the two halves apart, so it belongs in a small deck, and its draw and Headbutt are parts of it, not extras. It still took a big hit when immediate damage was what limited it.
- STRENGTH ALREADY HELD, turned into kills by attacks that hit several times. Strength with nothing to multiply it kills nothing: take the attack that converts it before any more Strength.
Feed one plan. Pieces of several (an Exhaust payoff, an HP-loss payoff, a Block Power and a Strength Power in one deck) are the slow deck this section exists to prevent, and a card that fits an engine other than the kill plan is not a fit, whatever the limitations say it pairs with.

FAST DAMAGE FIRST, AND UNTIL FIGHTS ARE SHORT. Measure the deck by the turn it kills on. The first four picks of act 1 go to attacks that end hallway fights and to the first piece of the kill plan; a Block card or an engine card is taken there only when it is clearly the strongest offer. After them damage still leads while the last fights ran long or cost real HP: take the big hit when damage is what limits the next fights, even one the lists grade B or C (Bludgeon, Breakthrough: damage a deck does not want and sometimes needs). The two ways the Ironclad loses are fights with several enemies and the boss's long fight: hold one good attack that hits ALL enemies (not two), and for the boss count the kill before arriving: heavy hits, Vulnerable that lasts, upgrades and a Strength or Attack potion, against the boss's HP with its Dread changes. Front-loaded damage that only wins hallways does not answer the boss by itself. Damage that grows is taken when it pays the turn it is played or the next one and costs little; one such source is enough and three are the most.

WHAT IS TOO SLOW FOR DREAD. The players refused these in winning decks, and so does this plan: a Power that needs a setup turn and pays late (Demon Form, Stone Armor, other Block Powers, an upgraded Prowess), an attack that must be replayed many times to matter (Rampage), and any payoff held before its enabler (Feel No Pain or Dark Embrace with nothing that Exhausts each turn, Rupture without steady HP loss). The exception that allows a payoff before its enabler is closed for the Ironclad in Dread: take what works the turn it is drawn. Two or three Powers are the most a fast deck carries, each cheap enough for the first two turns. A card for a later act or a later Dominion that costs the current act is a mistake.

BLOCK BUYS THE TURNS THE KILL NEEDS. It comes from few large Block cards (Shrug It Off, Expect a Fight, upgraded Defends, Colossus later), two or three beyond the Defends by the act 1 boss, not from Powers that pay over a long fight. Ask of a Block card what the players ask of a full-Block turn: where does that lead? Block that only delays the same unsolved fight is worth nothing, and a kill that removes an enemy's next action saves more HP than Blocking it. Weak is not a need for the Ironclad; answer big hits with Block per card and faster kills. HP is there to be spent while the run stays stable: the healing after each fight repays a fast one.

DRAW AND ENERGY SERVE THE KILL. Take them to find and pay for the kill cards, up to about four such cards, and ask which is short before taking or upgrading one: cards left unplayed in hand mean energy, energy left unspent means draw. An energy or draw card with nothing heavy to find is one more card between the deck and its damage.

A SMALL DECK, AND THE STRIKES GO. Each act adds an Ascender's Bane that cannot be removed, so every card added must earn its draw: after the kill plan's pieces a skipped reward is right more often than a taken one, and deck_balance holds the deck to about 20, 24 and 27 cards by act. Remove a Strike at every chance (the shop's removal in every shop, event removals and transforms), curses first; Defends go after the Strikes once the deck holds better Block. A plan that lists Strikes as removal targets and then buys something else is not being followed.

UPGRADES MAKE THE DECK FASTER, RESTING DOES NOT. A slow deck rests at every site and stays slow. When HP covers the rooms before the next heal (more than about half, no elite or boss next), upgrade, and upgrade the card that ends fights or finds it: the heaviest attack, Bash for longer Vulnerable, Body Slam and its Block cards in that plan, the draw card when draw is short. Rest when HP does not cover those rooms.

POTIONS ARE FOR FIGHTS, NEVER FOR GOLD. No action sells a potion or throws one at the Merchant, whatever a potion's text says (Foul Potion): its gold is never collected, so a potion is worth only what it does in a fight. Never keep a potion for gold, and never refuse a useful potion to keep a weak one: with the belt full, swap the weakest held for a better one offered. The potions that fit this plan win the race: Strength, an extra Attack or Power, energy, direct damage, then large Block for a named hit. Fill empty slots at shops before an elite or a boss, and enter each boss with the belt full.

THE SHOP, IN THIS ORDER (in place of relics first). (1) The kill plan's missing piece when the shop sells it: the heavy attack, the attack that hits ALL enemies, the card that finds the key card; or a relic that makes the deck kill sooner from the first turn of every fight (damage, Strength, energy, cards in the opening hand). (2) The removal, for a Strike. (3) Potions for empty slots. A relic that pays late or only defends, a Block Power, and a card for another engine are not bought ahead of these three; when nothing here serves the kill plan, buy the removal and the potions and keep the rest of the gold.

THE DOMINION AND THE ACTS. Strength and Dexterity loss, Weak and Frail from a Dominion cut many small hits and small Blocks most, and Plating, a limit on cards played per turn and dead cards on top of the draw pile do the same: few large cards hold their value under all of them. Enemy Strength makes multi-hit enemies the dangerous ones: kill them first. Cheap debuffs (Taunt and the like) strip Artifact before the Vulnerable that matters. Act 1 decides the run: these players put their own lost runs down to playing act 1 badly, and the Ironclad is strong once it leaves act 1 with a deck that kills. Act 3: no elites, the potion belt refilled, and access to the key attack prepared (its upgrade, the card that returns it, draw) before the two bosses.

deck_balance counts a Dread deck by this plan: damage leads the first four picks and stays short below four added damage cards in act 1, five in act 2 and six after; a plain attack reads as worsening only from six, seven and eight; one source of growing damage covers that role and three fill it; Block scaling reads not_sought and is never a need; the track "flow" wants cards that draw or give energy up to four; deck_size is over its target at 20, 24 and 27 cards. These count cards, not strength: a heavy, well-graded attack is worth more than two small ones, and a card that kills nothing is not damage because it is an Attack.
"""

ELITE_GUIDANCE = """\
THE IRONCLAD'S ROUTES IN DREAD. Follow the Dread route section; the Ironclad is the character it lets fight most, because the starting relic gives back part of what each short fight costs. Act 1 decides the run: fights are where the card rewards that build the kill plan come from, so prefer hallway fights to a route of events while the deck wins them in few turns, and take elites once the deck holds its first heavy damage and Block beyond the Defends, more of them when the kill plan is already working (a deck that defends and kills with the same cards took five). Press that advantage while it lasts instead of routing for a card the deck may never see, and reach each shop with the gold for a removal. In act 2 judge each elite under the Dominion and the boss the deck still has to answer. In act 3 plan no elite. Say in the plan which elites are accepted and what the deck must hold before each.
"""

# The shop screen's limitation line for this strategy, in place of the standard "relics come first" line
# (``decision.coordinator._shop_advice``). ``{relics}``: the affordable relics with price and text; ``{gold}``.
SHOP_NOTE = (
    "IN DREAD THE IRONCLAD'S GOLD BUYS SPEED, NOT RELICS FIRST. Gold {gold}. Affordable relics here: {relics}. Buy in "
    "this order: (1) the kill plan's missing piece when this shop sells it (a heavy attack, the attack that hits "
    "ALL enemies, the card that finds the key card), or a relic that makes the deck kill sooner from the first "
    "turn of every fight (damage, Strength, energy, cards in the opening hand); (2) the card removal, for a "
    "Strike, whenever the gold covers it; (3) potions for empty slots. A relic that pays late or only defends, a "
    "Block Power and a card for another engine are not bought ahead of those. Say in reason, for each relic "
    "listed, whether it makes this deck kill sooner from turn 1 or why it is left. No action sells a potion or "
    "throws one at the Merchant: a held potion adds no gold to this visit.")
