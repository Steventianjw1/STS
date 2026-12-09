"""The Regent's strategy on game build v0.113, shared by planning and individual decisions.

One combined strategy, written from what the best players say and rate and not from pick statistics: every
source weighs the same and none is named or set against another in the text (owner's rule of 2026-12-09).
Sources: the tier lists and their reasons (``evidence.expert_grades``, which also lists what v0.113 changed
since), and the owner's guidance (Stars paid for by Star gain, Block that grows). The counts the text refers
to are ``evidence.deck_balance``'s, read with the Regent's own plan and its "stars" track.
"""

PROMPT_VERSION = "regent-strategic-planner-prompt-v0113-3"

DECK_GUIDANCE = """\
THE REGENT'S DECK, AS THE BEST PLAYERS BUILD IT. Stars are a second resource beside energy: some cards gain them, others cost them on top of their energy cost (a card's star_cost), and the starting relic gives a few at the start of each combat. Rule of thumb: a card that costs more than 3 Stars is usually weak, and the cards rated highest pay for themselves or cost no Stars (Reflect, GUARDS!!!, Big Bang, Child of the Stars, Convergence, Pillar of Creation, Tyranny, CHARGE!!, Meteor Shower, then Spectrum Shift, Orbit, Glow, Bulwark, Void Form). Orbit is a key card: runs are lost for want of it. Glow, Alignment and Spoils of Battle are rated for decks small enough to cycle, so count them at their grade only in such a deck. Cards that are weak until upgraded (Quasar, Supermassive, Photon Cut) are taken only with the upgrade in sight.

What the deck must answer, in the order runs fail: (1) act 1 fights with several enemies: Astral Pulse handles the Frog Parasite and the Eels, Collision Course the Skulking Colony; take the first of them and not a second; (2) the big attack turns: Block that grows or repeats (Plating, a Power that gains Block when Stars are spent or when the Sovereign Blade is played) leads after the first picks, and Star gain that comes on a Block card serves both needs; (3) the act boss: scaling from one of two routes. Count the pieces held and build the one that is ahead instead of splitting. Stars: Powers that pay out every time Stars are gained or spent, or that gain Stars every turn, need a steady flow in both directions, so they follow a balanced "stars" track, not the other way round. The sword: the first Forge of a combat adds Sovereign Blade to the hand and every Forge adds to its damage for that fight, so the route needs several Forge sources that are played early, and then the cards that make the Blade hit more often, hit ALL enemies or return to hand. One Forge card alone is not scaling; several are, and the route is built on once it exists, not opened late.

Keep Star gain and Star cost in balance. The deck_balance track "stars" compares the Stars the deck's cards gain in one pass through the deck with the Star costs it holds. While it is short (more than three Stars owed), a Star-cost card will often sit in hand unplayable: take Star gain first and skip further Star costs however well the card is graded. While it is over-supplied (more than three Stars spare), Stars go unspent: a strong Star-cost card or a payoff for gaining and spending Stars is then worth more than its text alone, and plain Star gain is a skip. In between, price a Star-cost card by both costs and check that the deck can pay its Stars in the turn it is drawn.

deck_balance counts the rest by this plan: few plain attacks (damage is marked over-supplied from the fourth added damage card in act 1, the fifth in act 2, the sixth after), Block never over-supplied, Block scaling short below four sources, and one more card that applies Weak beside the starter's (the track "weak" marks a fourth as too many). These are counts of cards, not of strength: a well-graded card for a job the deck lacks is worth taking when a count says the role is full, and a badly graded one is not worth taking when it says the role is short. Draw, energy and Star utility are worth adding in every act. Removals: starter Strikes first, then a card that no longer earns its draw.
"""

ELITE_GUIDANCE = """\
THE REGENT'S ELITE ROUTES. Follow the act stance below, with two things of the Regent's own. Act 1 elites are affordable, so route toward them; before one the deck should be able to spend its Stars in the first turns (a "stars" track that is not short) and hold non-starter Block for the elite's first big attack. Act 2 elites are not cheap for this character: from act 2 on plan one elite, behind a rest site, and a second only with HP to spare and Block that grows already in the deck. Nothing heals the Regent after a fight; say in the plan which elites are accepted and what the deck must pick up before each.
"""
