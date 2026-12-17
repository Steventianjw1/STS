"""The Ironclad's Dread strategy: a deck plan of its own, built on fast damage, draw and Block.

It no longer starts from the standard deck guidance. That text is written for ascension 10, where the best
players' top tiers are draw, energy and Block engines; followed in Dread it built a slow deck: the simulated run
of 2026-12-10 (trace 20261210T061458Z-ce517e, lost on floor 37) held 31 cards with seven Powers, parts of four
engines and two upgrades, dealt about 23 damage a turn, rewrote its plan 18 times and bought slow relics and
Block Powers at shops. The owner's instruction that day: rebuild the Ironclad's Dread strategy around fast damage
and lean on what the experienced players say of their own runs.

The owner's corrections to the first version of this text, the same day: holding Foul Potions is right almost
every time, so nothing here speaks against it; the Ironclad does not put removing Strikes first, and its gold at
a shop goes to draw, Block and damage rather than to the removal; the deck does not need to be lean while its
draw engine works, so it has no small size targets; a shop is one collective spending decision for every
character (``decision.prompts`` and ``decision.coordinator._shop_advice``), so this text sets no order of
purchases of its own; and draw, Block and damage are the Ironclad's deck-building strategy on every screen, not
a rule for shops.

The owner's rule of 2026-12-14, after that day's Dread runs: a second copy of a card (Shrug It Off was the
example) is almost never worth a pick for the Ironclad. The text now says each card is held once, and
``evidence.deck_balance`` marks the second copy (``DeckPlan.copy_limit``).

The owner's guide of 2026-12-16 (ten winning Dread runs, ``strategic.dread.general``) makes resting the default
at a rest site for every character. This text used to say the opposite ("upgrades make the deck faster, resting
does not") and, because it wins over the general text, would have kept the Ironclad on the old rule: its rest
paragraph now follows the general one and says only what the Ironclad's healing changes. In the simulated run of
2026-12-14 the old rule had it upgrade at 67 of 83 HP in act 3 and arrive at the next rest site with 12.

Extended on 2026-12-17 with the owner's second guide (``strategic.dread.general``), again a loose reference and
not a pick list: its two Ironclad wins, a Strength attack deck and a very small Body Slam
deck, shared one idea, find one kill plan early and protect it; a card whose drawback could break that plan was
refused however strong. That is added to the kill plan paragraph. Its player's small decks are not adopted: the
owner's rule that the Ironclad has no size target while its draw works stands.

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

PROMPT_VERSION = "ironclad-dread-planner-prompt-v0113-11"

DECK_GUIDANCE = """\
THE IRONCLAD IN DREAD: A DECK THAT KILLS FAST, DRAWS WELL AND BLOCKS. This is the Ironclad's whole deck plan in a Dread run, written from experienced players' own Dread runs with it. Where the best players' guide above (graded at ascension 10, where engines lead), a card's grade or any other text in these instructions differs from this section, this section wins. The reason is the mode: every Dominion fight charges for each turn it lasts (HP every turn, debuffs, enemy Strength, Plating, dead cards drawn), so the turn the deck kills on decides what a fight costs, and the starting relic's healing repays only short fights. A deck of engine parts that needs three turns to set up loses HP in every hallway and reaches the bosses with nothing left. That is how this agent's Dread Ironclad died.

THE DECK IS BUILT ON THREE THINGS: DAMAGE, BLOCK AND DRAW. This is how the Ironclad builds its deck on every screen that changes it (card rewards, shops, events, relic picks, transforms, upgrades), not a rule for one kind of screen: whatever is taken, bought or upgraded adds damage, Block or draw (with the energy to play what is drawn), whichever of the three the last fights show shortest, and a thing that adds none of the three is left. Say in summary which of the three is short now and make it the first deck_needs entry; the sections below say what good damage, good Block and good draw are for this deck.

ONE KILL PLAN, KEPT. From the first rewards of act 1 the deck has one way of ending fights, made of cards it HOLDS. standing_plan names it: the first deck_needs entry is what that plan still lacks, and engine lists its pieces once two are held. Judge every later choice (card, shop, upgrade, potion, event) by one question: does the deck kill sooner, draw its kill cards sooner, or survive until the kill, with it? Keep the plan from one revision to the next. Rewrite it only when this run's fights show it is not being drawn or played, or the deck now holds a clearly stronger kill plan, and say which in change_note. One costly fight, a new act's Dominion or a strong offer for a different engine is not a reason: answer those inside the plan (an upgrade, a potion, one card), not with a new goal. The kill plans these runs were won with, chosen by what the first rewards offer:
- BIG HITS INTO VULNERABLE. Bash, Uppercut or another source of Vulnerable, then heavy attacks (Bludgeon, Mangle, any large single hit), one attack that hits ALL enemies for the fights with several, and upgrades on the heaviest cards. This is the default, because almost every reward can feed it.
- BLOCK THAT BECOMES DAMAGE. Body Slam with large Block from few cards (Expect a Fight as v0.113 reworked it, upgraded Defends, Shrug It Off) and Headbutt to put the key card back on top of the draw pile. It defends and kills with the same cards and justified several early elites. Its weakness is drawing the two halves apart, so its draw and Headbutt are parts of it, not extras. It still took a big hit when immediate damage was what limited it.
- STRENGTH ALREADY HELD, turned into kills by attacks that hit several times. Strength with nothing to multiply it kills nothing: take the attack that converts it before any more Strength.
Protect the plan: a card whose drawback can break it (one that stops the draw the plan runs on, or can discard or Exhaust its key card) is refused however strong. Feed one plan. Pieces of several (an Exhaust payoff, an HP-loss payoff, a Block Power and a Strength Power in one deck) are the slow deck this section exists to prevent, and a card that fits an engine other than the kill plan is not a fit, whatever the limitations say it pairs with.

FAST DAMAGE FIRST, AND UNTIL FIGHTS ARE SHORT. Measure the deck by the turn it kills on. The first four picks of act 1 go to attacks that end hallway fights and to the first piece of the kill plan; a Block card or an engine card is taken there only when it is clearly the strongest offer. After them damage still leads while the last fights ran long or cost real HP: take the big hit when damage is what limits the next fights, even one the lists grade B or C (Bludgeon, Breakthrough: damage a deck does not want and sometimes needs). The two ways the Ironclad loses are fights with several enemies and the boss's long fight: hold one good attack that hits ALL enemies (not two), and for the boss count the kill before arriving: heavy hits, Vulnerable that lasts, upgrades and a Strength or Attack potion, against the boss's HP with its Dread changes. Front-loaded damage that only wins hallways does not answer the boss by itself. Damage that grows is taken when it pays the turn it is played or the next one and costs little; one such source is enough and three are the most.

WHAT IS TOO SLOW FOR DREAD. The players refused these in winning decks, and so does this plan: a Power that needs a setup turn and pays late (Demon Form, Stone Armor, other Block Powers, an upgraded Prowess), an attack that must be replayed many times to matter (Rampage), and any payoff held before its enabler (Feel No Pain or Dark Embrace with nothing that Exhausts each turn, Rupture without steady HP loss). The exception that allows a payoff before its enabler is closed for the Ironclad in Dread: take what works the turn it is drawn. Two or three Powers are the most a fast deck carries, each cheap enough for the first two turns. A card for a later act or a later Dominion that costs the current act is a mistake.

BLOCK BUYS THE TURNS THE KILL NEEDS. It comes from few large Block cards (Shrug It Off, Expect a Fight, upgraded Defends, Colossus later), two or three different ones beyond the Defends by the act 1 boss, not from Powers that pay over a long fight. Ask of a Block card what the players ask of a full-Block turn: where does that lead? Block that only delays the same unsolved fight is worth nothing, and a kill that removes an enemy's next action saves more HP than Blocking it. Weak is not a need for the Ironclad; answer big hits with Block per card and faster kills. HP is there to be spent while the run stays stable: the healing after each fight repays a fast one.

A WORKING DRAW ENGINE IS WHAT LETS THE DECK GROW. Draw, with the energy to play what it finds, is the third thing this deck is built on beside damage and Block: take the cards that draw (and the energy cards that pay for them) at any count, each a card the deck does not hold yet, and ask which is short before taking or upgrading one: cards left unplayed in hand mean energy, energy left unspent means draw. The deck does not need to be lean while its draw works: a large deck that draws many cards a turn finds its kill cards and its Block as surely as a small one, so deck size by itself is never a reason to skip a card that adds damage, Block or draw, and the deck has no size target before act 3. What a large deck cannot afford is cards that do none of those three. Removing Strikes is not a priority: a removal is taken when it comes free or when nothing for sale adds draw, Block or damage, and curses go before Strikes.

EACH CARD ONCE. A second copy of a card the deck already holds is almost never worth a pick, a good one included: a second Shrug It Off, a second Pommel Strike, a second heavy attack. The copy held does the card's job, and the reward is better spent on a different card that adds damage, Block or draw, or skipped. deck_balance marks a second copy as worsening (copies) and the limitations list it under STRONGLY ADVISED AGAINST: leave it, at a reward and at a shop. The only cards left out are the few with no downside to holding them in numbers (Offering).

REST SITES. The Dread section's rule on rests holds for the Ironclad: rest when the HP is needed, and otherwise, in acts 1 and 2, upgrade a key card of the kill plan, which needs HP with the potions held or the deck's own strength to cover the rooms before the next heal. The healing after each fight widens that cover for a deck whose fights are short, and only for such a deck, so a fast Ironclad upgrades more often than the other characters do; with an elite or a boss next, in act 3, or at about half HP or less, it rests. The upgrade goes to the card that ends fights or finds it: the heaviest attack, Bash for longer Vulnerable, Body Slam and its Block cards in that plan, the draw card when draw is short.

POTIONS. The potions that fit this plan win the race: Strength, an extra Attack or Power, energy, direct damage, then large Block for a named hit. Fill empty slots before an elite or a boss, and enter each boss with the belt full.

AT A SHOP nothing changes: the gold is one spending decision over everything for sale (the shop section's rule, for every character), and it buys the same three things as every other choice, damage, Block or draw, as a card, a relic or a potion; the removal is weighed with them and is not ahead of them.

THE DOMINION AND THE ACTS. Strength and Dexterity loss, Weak and Frail from a Dominion cut many small hits and small Blocks most, and Plating, a limit on cards played per turn and dead cards on top of the draw pile do the same: few large cards hold their value under all of them. Enemy Strength makes multi-hit enemies the dangerous ones: kill them first. Cheap debuffs (Taunt and the like) strip Artifact before the Vulnerable that matters. Act 1 decides the run: these players put their own lost runs down to playing act 1 badly, and the Ironclad is strong once it leaves act 1 with a deck that kills. Act 3: no elites, the potion belt refilled, and access to the key attack prepared (its upgrade, the card that returns it, draw) before the two bosses.

deck_balance counts a Dread deck by this plan: damage leads the first four picks and stays short below four added damage cards in act 1, five in act 2 and six after; Block is short below two added Block cards in act 1, three in act 2 and four after; a plain attack reads as worsening only from six, seven and eight added damage cards; one source of growing damage covers that role and three fill it; Block scaling (Powers) reads not_sought and is never a need by itself; the track "flow" wants a card that draws or gives energy at any count; a second copy of any card but a no-downside one reads as worsening (copies), whatever it fills; deck_size has no target before act 3. These count cards, not strength: a heavy, well-graded attack is worth more than two small ones, and a card that kills nothing is not damage because it is an Attack.
"""

ELITE_GUIDANCE = """\
THE IRONCLAD'S ROUTES IN DREAD. Follow the Dread route section; the Ironclad is the character it lets fight most, because the starting relic gives back part of what each short fight costs. Act 1 decides the run: fights are where the card rewards that build the kill plan come from, so prefer hallway fights to a route of events while the deck wins them in few turns, and take elites once the deck holds its first heavy damage and Block beyond the Defends, more of them when the kill plan is already working (a deck that defends and kills with the same cards took five). Press that advantage while it lasts instead of routing for a card the deck may never see. In act 2 judge each elite under the Dominion and the boss the deck still has to answer. In act 3 plan no elite. Say in the plan which elites are accepted and what the deck must hold before each.
"""
