"""Deck balance: how the cards added to the deck spread over damage, Block and the scaling of each.

A deck that wins needs four things at once and not too much of any one: damage, Block, something
that makes its damage grow during a fight, and something that makes its Block grow or repeat.
This module counts the observed deck in those four roles and says which are missing, short,
over-supplied or full, and what each offered card would do to that picture.

What the deck should take first changes over the run (``phase``), with the character and with the
game build (``DeckPlan``, one per character and build in ``PLANS_BY_BUILD``; ``plan_for`` answers for
the build in use, ``game.builds``). On v0.107.1 Ironclad's plan is the one every character had
before: the first picks of act 1 go to damage, because the starter deck kills too slowly for the
act 1 elites and boss, and from act 2 on Block scaling and a thin deck decide fights. The other
four follow the owner's guidance for each. The Regent's numbers were set by simulated runs
(``pilot.runs``); the Silent's, Defect's and Necrobinder's follow what the decks of the highest-rated
players hold and what those players take (``pilot.players``) and were then checked in simulated runs.
What was measured is recorded with the plans. A character also has ``tracks``: counts of what its
own mechanic needs (the Silent's Weak, the Necrobinder's Weak and Osty, the Regent's Stars gained
against Stars spent, the Defect's Frost and Weak), each with a status like a role's.

The counts are explicit rules over each card's own type and text as the game shows it (and, for
the Regent's Star amounts, the card's id); they need no catalog and no network. They count
cards, not strength: relics, upgrades and card quality are not weighed, so the result is
evidence for a judgment and never a score.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from ..game import builds, modes
from ..game.characters import character_key
from . import expert_grades

FRONT = ("damage", "block")
SCALING = ("damage_scaling", "block_scaling")
ROLES = FRONT + SCALING
# What each starter deck holds of the two front-line roles, by the rules of ``card_roles`` (read from untouched
# decks at the first floor of live runs). A starter attack or Block card the deck no longer holds, removed or
# transformed, is taken off that role's added cards before the role is rated.
STARTER_FRONT = {"IRONCLAD": {"damage": 6, "block": 4}, "SILENT": {"damage": 6, "block": 6},
                 "DEFECT": {"damage": 5, "block": 4}, "REGENT": {"damage": 5, "block": 4},
                 "NECROBINDER": {"damage": 5, "block": 5}}
MAX_NAMES = 10              # card names listed per role

EARLY, BUILD, LATE = "early_damage", "act1_build", "late_purity"


@dataclass(frozen=True)
class DeckPlan:
    """What one character's deck takes first, and when another card of a role stops helping."""
    early_roles: tuple = ("damage", "damage_scaling")   # what the first picks of act 1 go to
    early_picks: int = 3            # act 1 cards added beyond the starter before ``early_roles`` stop coming first
    front_min: int = 4              # damage or Block is over-supplied from this many added cards ...
    front_lead: int = 2             # ... when it also holds this many more than the other
    scaling_full: int = 2           # lasting sources of one kind of scaling beyond which another adds little
    late_first: tuple = ("block_scaling",)   # roles that lead from ``thin_from_act`` on while missing or short
    thin_from_act: int | None = 2   # the act from which a card that fills nothing is skipped; None: no such act
    build_first: tuple = ()         # roles that lead before ``thin_from_act``, after the first picks, while missing or short
    caps: dict = field(default_factory=dict)        # front-line role -> added cards from which it is over-supplied by itself:
                                                    # one number, or one per act (the last stands for later acts)
    never_over: tuple = ()          # front-line roles that are never over-supplied
    front_floor: dict = field(default_factory=dict)     # front-line role -> added cards below which it is short:
                                                        # one number, or one per act (the last stands for later acts)
    plain_from: tuple = ()          # added damage cards, per act, from which one more plain attack is late; empty:
                                    # ``PLAIN_ATTACK_FROM`` in act 1 and any count from act ``PLAIN_ATTACK_ACT``
    scaling_min: dict = field(default_factory=dict)     # scaling role -> lasting sources below which it is still short;
                                                        # 0: the plan does not seek the role (never missing or short)
    deck_target: int | None = None  # deck size the plan holds to: at or above it only a card that fills a need is added
    deck_targets: dict = field(default_factory=dict)    # act -> the deck size held to in that act (replaces ``deck_target``)
    removals_from_act: int | None = None    # from this act the shop's card removal is bought before a card (``pilot.runs``)
    skip_neutral_from_act: int | None = None    # from this act a card that fills nothing is skipped unless it is strong
    copy_limit: int | None = None   # copies of one card from which another is advised against; None: ``COPY_LIMIT``
    tracks: tuple = ()              # the character's own tracks, most urgent first (``_TRACKS``)
    targets: dict = field(default_factory=dict)     # numbers the tracks read (see each track)
    note: str = ""                  # the plan in one sentence, shown with the evidence


# ---------------------------------------------------------------------------
# Game build v0.111 (v0.111.0 and its hotfix v0.111.1)
# ---------------------------------------------------------------------------
#
# Every character's plan is refitted to what this build's best players' decks hold and take. Player
# evidence is ``pilot.players``, read 2026-11-25: the solo A10 standard runs of builds v0.111.1 and v0.111.0
# by the 20 highest-rated Spire Codex accounts that have them, up to 40 runs each:
#     IRONCLAD     532 runs, 397 won, 10142 card rewards     decks at the act bosses 19.1 / 25.7 / 32.3 cards
#     SILENT       531 runs, 437 won,  9954 card rewards                             21.0 / 28.1 / 35.1
#     DEFECT       471 runs, 308 won,  8663 card rewards                             19.7 / 26.9 / 34.6
#     REGENT       475 runs, 344 won,  8557 card rewards                             18.9 / 25.4 / 32.8
#     NECROBINDER  537 runs, 371 won,  9634 card rewards                             18.8 / 25.2 / 31.2
# The same rules set every plan's numbers ("pick rate" is how often a card of the kind was taken when it
# was offered, by how many of the kind the deck already held; a count with under 40 offers is not read):
#   - no thin phase and no deck-size target: a card with no role was taken about one time in three at any
#     count and in every act (Ironclad 38/35/32% by act, Silent 32/35/35, Defect 27/34/35, Regent 36/33/30,
#     Necrobinder 36/40/41), and a reward was taken as often with a large deck as with a small one.
#   - a front-line role is capped when its pick rate with six or more held is under half its rate with
#     none, at one more than the mean those decks held at each act's boss, rounded up; otherwise it is
#     never over-supplied. Damage fell that far for all five (to 9, 8, 13, 8 and 11%) and held 3.5/5.4/7.0
#     (Ironclad), 3.8/5.6/7.0 (Silent), 4.2/6.5/8.5 (Defect), 2.2/3.7/4.8 (Regent), 3.6/5.9/7.6
#     (Necrobinder). Block fell that far for the Ironclad alone (38% to 18%, holding 2.5/4.3/5.8), by a
#     hair, and there the simulated runs chose: no cap on Block (see below).
#   - a scaling role is short while its pick rate is above the highest rate of a card with no role, and
#     full from the count where the rate is under 20%. Block scaling stays above it through three held
#     for the Ironclad (46/55/54/66%), Silent (88/75/68/60%), Defect (48/44/41/39%) and Regent
#     (42/39/39/38%): short below four. Damage scaling does for the Silent's first two (44/37%). It falls
#     under 20% for the Ironclad alone (14% with four); elsewhere it holds between 20 and 30% as far as
#     the offers reach, so ``scaling_full`` is set past them.
#   - the first picks (the first three rewards of act 1) go to the roles taken at least as often there as
#     a card with no role: damage scaling and Block for the Ironclad (40 and 34% against 32%) and the
#     Necrobinder (47 and 41% against 29%), every role for the Silent and the Defect (whose no-role
#     cards were taken 24 and 19%). The Regent's rates are level (Block 39%, damage scaling 36%, no role
#     34%, damage 26%), and there the simulated runs chose: damage and Block (see below).
#   - tracks. Weak: the Ironclad took a first source 55% and a second 31%: one. The Silent 38% with one,
#     25 to 32% with two to four, 14% with five: two, too many from five. The Defect 44/22/12%: one, a
#     third is too many. The Necrobinder 72/67/57/55/46%: four, one per 7 cards. The Regent 30% with one,
#     11% with three: one, too many from three. Frost (Defect) 58/47% then 27 to 34% with two to five
#     and 14% with six: two, too many from six. Stars (Regent): a card that costs more Stars than it
#     gains was taken 26 to 30% while the deck's Star gain covered its Star costs and 16 to 19% once it
#     did not; a card that gains Stars 26 to 31%, and 33 to 39% from three Stars owed; with four or more
#     Stars spare the two swap (23% and 30%). Owed up to 3, spare up to 3. A card that kills Osty
#     (Necrobinder) was taken 29% with none held (39% in act 1) and 11% with one: one is carried.
#   - draw and energy. A card that draws or gives energy was taken at the same rate whatever the deck held
#     of them and whatever Powers it held, so there is nothing to cap and nothing to call short: with none
#     to five or more held 49/47/46/47/46/41% (Ironclad), 27/28/33/30/29/31% (Silent), 33/32/32/30/30/32%
#     (Defect), 29/28/29/24/22/23% (Regent), 31/31/33/30/33/27% (Necrobinder). For the Ironclad alone that
#     rate is far above another card with no role (30% falling to 15% as the deck gains Powers), so its
#     plan has the track "flow": such a card always fills something, and never leads. The others' rates
#     are those of any card with no role.
#   - removals by act: 0.4/1.6/1.1, 0.6/1.6/1.2, 0.5/1.8/0.9, 0.5/1.8/1.0, 0.8/2.0/1.2 in the order above:
#     bought first from act 2 on.
#
# Simulator evidence is ``pilot.runs`` on Spire Mentor's v0.111.0 engine (release 0.11.8, fingerprint
# b3df13b15b37b75e), run 2026-11-25: ascension 10, runs ended at the act 2 boss, fights searched with 400
# simulations a decision and 1600 at bosses, a stand-in drafter, no model and no live run. Every plan of
# a character drafted the same seeds: 120 for Spire Mentor's run-policy net alone, 60 for the plan carried
# over from v0.107.1 and for the first refit, 60 or 80 for a variant. Average floor / act 1 boss beaten /
# act 2 boss beaten of the plans below, then the plan minus the carried-over plan, and minus the net:
#     IRONCLAD     27.4 / 81.7% / 51.7%   +1.38 +-0.84, +6.7 +-4.7, +10.0 +-7.4   -1.37 +-0.76, -6.7 +-4.0, -11.7 +-6.8
#     SILENT       21.4 / 56.7% / 33.3%   +0.00 +-0.00, +0.0 +-0.0, +0.0 +-2.4    -1.05 +-0.83, -5.0 +-5.5, -1.7 +-5.6
#     DEFECT       25.7 / 76.7% / 45.0%   +0.07 +-0.06, +0.0 +-0.0, +3.3 +-2.3    -0.33 +-0.67, -5.0 +-3.7, -3.3 +-6.7
#     REGENT       23.3 / 73.8% / 25.0%   +0.00 +-0.44, -5.0 +-2.8, +5.0 +-6.9    +1.04 +-0.72, +5.0 +-3.9, +2.5 +-5.0
#     NECROBINDER  19.5 / 46.7% / 15.0%   +0.33 +-0.35, +0.0 +-0.0, +3.3 +-2.3    -0.13 +-0.52, -3.3 +-2.3, -3.3 +-4.7
# (the net alone: 27.4 / 83.3% / 57.5%, 23.0 / 63.3% / 34.2%, 25.9 / 80.0% / 45.8%, 22.8 / 68.3% / 24.2% and
# 19.8 / 49.2% / 18.3%). So no refit is behind the plan it replaces, the Ironclad's is ahead of it, and all
# five are within noise of the net by itself, as on v0.107.1. They are kept because they read decks the
# way this build's players build them: of the cards those players took, the refits call 6% (Ironclad),
# 11% (Silent), 6% (Defect), 11% (Regent) and 9% (Necrobinder) worsening, where the carried-over plans
# call 20, 12, 9, 14 and 11%, and a card a refit puts first was taken 43, 38, 39, 33 and 54% of the times
# it was offered (27, 34, 38, 28 and 56% before).
# Two numbers the rules above left open were set by these runs, and one addition was checked by them:
#   - Ironclad, Block. With Block capped at the players' holding plus one (4, 6 and 7 by act) the plan
#     reached 27.3 / 81.7% / 50.0%; without the cap floor +0.35 +-0.27 and act 2 boss +5.0 +-3.7 points:
#     no cap. Damage and Block as the first picks instead was behind (floor -0.45 +-0.64).
#   - Ironclad, the track "flow". The plan without it reached 27.6 / 83.3% / 55.0%; with it floor -0.20
#     +-0.26 and act 2 boss -3.3 +-5.3 points: level. It is kept for how it reads the players' picks: the
#     cards it marks as filling something (6226 offers) were taken 41%, where the plan without it marked
#     2801 and those were taken 35%.
#   - Regent, first picks. Block and damage scaling first reached 23.7 / 71.7% / 25.0% and lost the act 1
#     boss more often than the carried-over plan (-8.3 +-4.3 points); damage and Block first gave floor
#     +0.58 +-0.60 and act 2 boss +5.0 +-3.7 points against it. Three other changes to that refit did not
#     help: the shop's removal not bought first (floor -0.12 +-0.15), no cap on damage cards (floor -0.03
#     +-0.55, act 2 boss -3.3 +-5.3 points) and a deck kept thin from act 2 (floor -0.47 +-0.32, act 2
#     boss -6.7 +-5.2 points).
# After the first live run on this build (2026-11-25, Ironclad): the plan had no act from which a card that fills
# nothing is left, so the rule of act 1 ("a solid neutral card is worth taking") held all run and 15 of 15 card
# rewards were taken, among them cards the selected players take one time in seven. The players above took a card
# with no role one time in three in every act and 64% of act 2's rewards (Ironclad). ``skip_neutral_from_act=2``
# makes skipping the default for such a card from act 2 on, unless it is strong by itself (``card_strength``).
# Not simulated: ``pilot.runs`` reads only ``thin_from_act`` for its stand-in drafter.
# After the live runs of 2026-12-01 to 2026-12-05 on v0.113.1 (one a character but the Defect): the decks reached
# the last bosses with 35 (Ironclad), 35 (Silent), 38 (Regent) and 38 (Necrobinder) cards, against the 32.3, 35.1,
# 32.8 and 31.2 the players above hold there, and the last additions were cards that filled nothing: the
# Necrobinder's deck went from 35 to 38 on floors 45 and 46 with a second and a third Grave Warden and a second
# Pagestorm, two of them bought because no later shop could use the gold. The players' pick rates gave no reason
# for a size target while a deck is built, and none is set there. ``deck_targets`` holds the last act only, at the
# players' mean at that act's boss plus three, rounded up: from that size a card is added only when it fills a
# missing or short role or track or adds scaling the deck is not yet full of. In those four runs it would have
# marked the Necrobinder's last three additions and the Regent's last two, and nothing in the other two.
# ``COPY_LIMIT``: a copy beyond the second of a card that fills nothing is marked as worsening from the act in
# which a card that fills nothing is skipped by default (the third Grave Warden). A second copy is left to the
# judgment, with what it adds counted (``_copy_odds``): cheap Block and draw are held in threes by good decks.
# After the rotating streak of 2026-12-06 (four wins, then a Defect loss): third copies marked as worsening were
# taken as often as passed, under the exception for a card graded S or A (the Silent's third and fourth Backflip
# and third Blade Dance), a copy that filled a track was never marked (the Ironclad's fourth Pommel Strike), and
# the Defect died with eight cards held twice or more in a deck of 43. The owner's rule of 2026-12-07: a further
# copy of a card is strongly advised against unless the card is the best of the best (the top of S), and every
# card added needs a purpose and a role in the deck, a card that does not benefit it being worse than no card.
# So every further copy is listed as copies and reads as worsens, whatever it fills and in every act, except for
# a card at the top of the best players' S grade (S with a score of 89 or more; exception removed 2026-12-09, below:
# four cards for the Ironclad to eleven for the Silent), which keeps the rule above; and an offer that fills
# nothing carries ``needs_purpose`` (the coordinator lists it for the model, against it from the act in which
# such a card is skipped unless graded S or A). Reasoned from those five runs, not measured.
# After the Silent's loss of 2026-12-08 (second run of the streak begun 2026-12-07: every boss won but the last,
# Aeonglass, entered at 63 of 70 HP and lost in 12 turns). Owner's guidance, from that run:
#   - the deck took front-loaded attacks late (Dagger Spray on floor 15, Flick-Flack on 24, Predator on 30), which
#     add little by then, the less so as Echoing Slash already hit ALL enemies. The counts had asked for them: the
#     Silent's plan alone compared damage with Block (``front_min`` 4), so six Block cards against four attacks
#     net of two removed Strikes read as damage short and each attack as filling it. The plan now compares
#     nothing (``front_min`` 99, as the other four), and for every character an Attack whose only role is damage
#     (``plain_attack``) is listed as plain_damage and reads as worsens once the deck holds
#     ``PLAIN_ATTACK_FROM`` added damage cards or the run is in act ``PLAIN_ATTACK_ACT`` or later, unless damage
#     is missing or the card also fills a track (``_late_plain_attack``);
#   - it lost to Aeonglass because its damage scaling was far too slow (Phantom Blades from floor 4, the 3-cost
#     Serpent Form from floor 28, Infinite Blades from the last shop): fast damage scaling is the Silent's
#     priority as it is the Ironclad's. It leads ``build_first`` ahead of Block scaling and is short below three
#     sources (two before).
# Reasoned from that run, not measured.
# Owner's rule of 2026-12-09, after an Ironclad that took four Pommel Strikes (an S card, so the top-of-S
# exception above let every copy through): "strong against after 2 copies", for any card, S cards included,
# "except the few with absolutely no down side (big bang, adrenaline, offering)". So a second copy is weighed
# like any other offer and no longer marked, and a copy beyond the second (``COPY_LIMIT``) is listed as copies
# and reads as worsens whatever its grade, whatever it fills and in every act, except for the cards in
# ``NO_DOWNSIDE`` (the three the owner named; extend it only on the owner's word). The top-of-S test is gone.
# Owner's rule of 2026-12-14, after the Ironclad Dread runs of that day (the last one, simulated, held 41 cards
# with seven cards twice): "tighten the duplicate rule for ironclad again, a card like shrug it off is almost
# never worth picking a 2nd copy of". A plan can now set its own limit (``DeckPlan.copy_limit``), and both
# Ironclad plans set one: the second copy of a card is already listed as copies and reads as worsens, whatever
# its grade and whatever it fills. The ``NO_DOWNSIDE`` cards stay out of it, and the other characters keep
# ``COPY_LIMIT``. The owner named Shrug It Off and no number of fights: a rule, not a measurement.
COPY_LIMIT = 2
NO_DOWNSIDE_NAMES = ("Offering", "Adrenaline", "Big Bang")
NO_DOWNSIDE = frozenset(re.sub(r"[^A-Z0-9]", "", n.upper()) for n in NO_DOWNSIDE_NAMES)
# After the Ironclad Dread loss of 2026-12-09 (trace 20261209T151614Z-016cff, died to the act 2 boss). Owner's
# corrections, each traced to a rule here:
#   - "true grit floor 1 when early game demands damage": the Ironclad's first picks went to damage scaling and
#     Block, so on floor 2 Twin Strike read as neutral and True Grit as filling the first priority. Front-loaded
#     damage now leads the first picks of the Ironclad, the Silent and the Necrobinder (``early_roles``), and in
#     that phase only the leading damage roles are marked fills_priority (``_early_lead``): a Block card still
#     improves the deck, it does not come before a damage card of similar grade.
#   - "2 copies of inferno (generally these per turn costs cards, ie inferno, neurosurge, do not take 2nd copy
#     of, not good for the deck)": a card that charges a cost at the start of every turn (``per_turn_cost``: the
#     two named, and any card whose text says so) is held once. A second copy is listed as copies and worsens.
#   - "no scaling block or damage ... pyre when a card that fits the deck more (brand) was offered": two Infernos
#     counted as two scaling sources, so with Demon Form the role read covered and Brand (lasting Strength, and
#     Exhaust for the two payoffs held) read as neutral beside an energy Power marked improves. Copies of one
#     card now count once as a scaling source, and the Ironclad's damage scaling is short below three sources
#     (as the Silent's). The coordinator also lists an offer that feeds or pays off what the deck holds
#     (FITS THIS DECK, from ``evidence.conversions``).
PER_TURN_COST_NAMES = ("Inferno", "Neurosurge")
_PER_TURN_COST_IDS = frozenset(re.sub(r"[^A-Z0-9]", "", n.upper()) for n in PER_TURN_COST_NAMES)
_PER_TURN_COST = re.compile(r"\bat the start of (?:your|each) turn,? (?:lose \d+ HP|apply \d+ Doom to yourself"
                            r"|lose \d+ (?:Strength|Dexterity|Focus|Energy)|take \d+ damage)", re.I)
PLAIN_ATTACK_FROM = 3       # added damage cards from which one more plain attack is late, in act 1
PLAIN_ATTACK_ACT = 2        # the act from which a plain attack is late at any count
PLANS_V0111 = {
    # Owner's guidance (2026-11-26): the Ironclad's card pool has almost no Weak, so its decks are not built
    # around it, and most of its runs are won by scaling damage, Block being needed but secondary. The Weak
    # track is left out, damage scaling leads the first and later picks and is short below two sources, and
    # Block (in forms other than Weak) follows it.
    "IRONCLAD": DeckPlan(
        early_roles=("damage", "damage_scaling", "block"), thin_from_act=None, front_min=99,
        build_first=("damage_scaling", "block_scaling"),
        caps={"damage": (5, 7, 8)}, scaling_min={"damage_scaling": 3, "block_scaling": 4}, scaling_full=4,
        tracks=("flow", "deck_size"), deck_targets={3: 36}, removals_from_act=2, skip_neutral_from_act=2,
        copy_limit=1,
        note="damage first on the first floors (attacks that end the early fights), then damage that scales: the "
             "Ironclad wins most runs by growing its damage, and three sources are wanted; then Block in forms other "
             "than Weak (Block cards beyond the starter's Defends, Block that grows, Block Powers); draw and energy "
             "taken at any count, each from a card the deck does not hold yet (a second copy of a card is almost "
             "never taken), Exhaust utility added in every act; plain attacks stop once the deck holds what "
             "the best decks hold. Weak is not sought: the Ironclad has almost no source of it"),
    "SILENT": DeckPlan(
        early_roles=("damage", "damage_scaling", "block"), thin_from_act=None, front_min=99,
        build_first=("damage_scaling", "block_scaling"), caps={"damage": (5, 7, 8)}, never_over=("block",),
        scaling_min={"damage_scaling": 3, "block_scaling": 4}, scaling_full=7,
        tracks=("weak", "deck_size"), targets={"weak_per_cards": 0, "weak_min": 2, "weak_over": 3},
        deck_targets={3: 39}, removals_from_act=2, skip_neutral_from_act=2,
        note="damage that scales fast first: the Silent loses its long boss fights when its damage grows too "
             "slowly, so a source that is in play in the first turns for little energy and pays from the turn it "
             "lands (a Power or card that pays for every Shiv or card played, with the generators to feed it) "
             "leads until three are held, and a slow one (a 3-cost Power) is not the answer by itself; then Block "
             "that grows, two Weak sources, Block, draw and utility added in every act; plain attacks are for the "
             "first floors only"),
    "NECROBINDER": DeckPlan(
        early_roles=("damage", "damage_scaling", "block"), thin_from_act=None, front_min=99, caps={"damage": (5, 7, 9)},
        scaling_full=5,
        tracks=("weak", "osty", "deck_size"), targets={"weak_per_cards": 7, "weak_min": 4, "osty_dies_ok": 1},
        deck_targets={3: 35}, removals_from_act=2, skip_neutral_from_act=2,
        note="Weak first and in numbers, Block and a first damage multiplier, removals before additions from act 2, "
             "energy and draw in every act; plain attacks stop after the first few"),
    "REGENT": DeckPlan(
        early_roles=("damage", "block"), thin_from_act=None, front_min=99, build_first=("block_scaling",),
        caps={"damage": (4, 5, 6)}, scaling_min={"block_scaling": 4}, scaling_full=7,
        tracks=("stars", "weak", "deck_size"),
        targets={"star_deficit": 3, "star_slack": 3, "weak_per_cards": 0, "weak_min": 1, "weak_over": 2},
        deck_targets={3: 36}, removals_from_act=2, skip_neutral_from_act=2,
        note="Star costs paid for by Star gain, Block that grows first, Block and Star utility added in every act; "
             "few plain attacks"),
    "DEFECT": DeckPlan(
        early_roles=("block", "damage", "damage_scaling"), thin_from_act=None, front_min=99,
        build_first=("block_scaling",), caps={"damage": (6, 8, 10)}, scaling_min={"block_scaling": 4}, scaling_full=7,
        tracks=("frost", "weak", "deck_size"),
        targets={"frost_per_cards": 99, "frost_min": 2, "frost_max": 6, "weak_per_cards": 0, "weak_min": 1, "weak_over": 1},
        deck_targets={3: 38}, removals_from_act=2, skip_neutral_from_act=2,
        note="two Frost cards and Block first, one Weak source, Focus, Orb slots and Block Powers while under four; "
             "draw and energy added in every act, attacks only while few are held"),
}

PLANS_BY_BUILD = {"v0.113.1": PLANS_V0111}

# Dread mode's own plans (``game.modes``), read instead of the standard plan while a Dread run is played; a
# character without one here keeps its standard plan in Dread.
#
# The Ironclad's, after the simulated Dread run of 2026-12-10 (trace 20261210T061458Z-ce517e, lost on floor 37)
# and the owner's instruction that day to build the Ironclad's Dread strategy on fast damage and on what the
# experienced players say of their own Dread runs (``strategic.dread.ironclad``). That run followed the standard
# counts into a slow deck: Block scaling read missing or short until four sources were held, so it took Feel No
# Pain with nothing to Exhaust, Rupture, Unmovable and Stone Armor, held seven Powers in act 3, skipped a reward
# of three attacks on floor 7 as plain damage, and dealt about 23 damage a turn. So in Dread:
#   - damage leads the first four picks and stays short below four added damage cards in act 1, five in act 2
#     and six after (``front_floor``); a plain attack is late only from six, seven and eight (``plain_from``):
#     the players took Bludgeon and Mangle in act 2 because immediate damage was what limited the deck;
#   - Block is short below two, three and four added Block cards by act (``front_floor``): the owner's "focus
#     more on draw, block and damage";
#   - one damage-scaling source covers the role and three fill it; Block scaling is not sought (``scaling_min``
#     0): the players refused Stone Armor and Demon Form as too slow for Dread, and their Block came from Block
#     cards, not Powers;
#   - draw and energy stay wanted at any count and the deck keeps the standard plan's size target (none before
#     act 3): the owner's "the deck does not need to be lean if the draw engine is functional". The first
#     version of this plan capped them at four cards and held the deck to 20, 24 and 27; the owner removed both.
# The numbers are reasoned from that one run, the players' accounts and the owner's corrections, not measured.
DREAD_PLANS_V0113 = {
    "IRONCLAD": DeckPlan(
        early_roles=("damage", "damage_scaling"), early_picks=4, thin_from_act=None, front_min=99,
        build_first=("damage", "block", "damage_scaling"),
        caps={"damage": (7, 8, 9)}, front_floor={"damage": (4, 5, 6), "block": (2, 3, 4)}, plain_from=(6, 7, 8),
        scaling_min={"damage_scaling": 1, "block_scaling": 0}, scaling_full=3,
        tracks=("flow", "deck_size"), deck_targets={3: 36}, removals_from_act=2, skip_neutral_from_act=2,
        copy_limit=1,
        note="Dread: a deck that kills fast, draws well and blocks. Damage first and until the deck's attacks end "
             "fights in few turns (big hits, an attack that hits ALL enemies, Block that becomes damage), with one "
             "damage plan kept from pick to pick; Block from Block cards, and Block Powers that pay late are not "
             "sought; one fast source of growing damage is enough and three are the most; draw and energy taken "
             "at any count, because a deck whose draw engine works does not need to be lean, each from a card the "
             "deck does not hold yet (a second copy of a card is almost never taken); removing Strikes is "
             "not a priority; Weak is not sought"),
}
DREAD_PLANS_BY_BUILD = {"v0.113.1": DREAD_PLANS_V0113}


def plans(build=None, mode=None) -> dict:
    """Every character's deck plan for a game build (the build in use when None), in ``mode`` (standard when
    None): Dread's own plan where a character has one, its standard plan otherwise."""
    tables = builds.get(build).tables
    if mode == modes.DREAD:
        return {**PLANS_BY_BUILD[tables], **DREAD_PLANS_BY_BUILD.get(tables, {})}
    return PLANS_BY_BUILD[tables]


def plan_for(character, build=None, mode=None) -> DeckPlan:
    """The deck plan of ``character`` (a game ID or display name) on a game build (the one in use when None) and
    in ``mode`` (standard when None); Ironclad's for a character without one."""
    table = plans(build, mode)
    return table.get(character_key(character) or "IRONCLAD", table["IRONCLAD"])


LEAVE_NEUTRAL = ("fill missing or short roles and tracks first and skip cards that worsen the balance; a card that "
                 "fills nothing is a skip: every card added needs a purpose in this deck, and one that does not "
                 "benefit the deck makes it worse than no card, because it is drawn in place of the cards that do. "
                 "It is taken only when it is strong by itself (card_strength: a grade of S or A from the best "
                 "players, or an owner note that calls it strong) and you can name the job it does in this deck "
                 "that no card held does: an unused reward is not a loss")


def neutral_cards(plan: DeckPlan, act) -> str | None:
    """What a plan that keeps building does with a card that fills nothing, in this act; None for other plans."""
    if plan.skip_neutral_from_act is None:
        return None
    return "skip_unless_strong" if act is not None and act >= plan.skip_neutral_from_act else "take_solid"


def _early_lead(plan: DeckPlan) -> list:
    """The first-pick roles that lead: the damage roles at the head of ``early_roles`` (front-loaded damage and
    damage that grows), or the plan's first role when it opens with something else."""
    lead = []
    for role in plan.early_roles:
        if role not in ("damage", "damage_scaling"):
            break
        lead.append(role)
    return lead or list(plan.early_roles[:1])


def phase_rules(plan: DeckPlan) -> dict:
    roles = [r.replace("_", " ") for r in plan.early_roles]
    first = ", ".join(roles[:-1]) + (" and " if roles[:-1] else "") + roles[-1]
    lead = ", then ".join(r.replace("_", " ") for r in plan.late_first)
    lead = (lead[0].upper() + lead[1:].replace("block", "Block")
            + (" comes first while it is missing" if len(plan.late_first) == 1 else " come first while missing"))
    thin = plan.thin_from_act
    build = ("the rest of act 1: fill missing or short roles first and skip cards that worsen the balance; a solid "
             "card that fills nothing is taken only for a purpose you can name (the job it does in this deck that "
             "no card held does); the deck is still too small to win act 1 boss fights, so such a job is easier "
             "to find here than later")
    if thin is None or thin > 2:        # the deck keeps building past act 1
        ahead = ", then ".join(r.replace("_", " ").replace("block", "Block") for r in plan.build_first)
        build = (f"after the first picks, {'in every act' if thin is None else f'until act {thin}'}: fill missing or short "
                 f"roles and tracks first{f' ({ahead} leading)' if ahead else ''} and skip cards that worsen the balance; "
                 "a solid card that fills nothing (draw, energy, a debuff) is taken only for a purpose you can name: "
                 "the job it does in this deck that no card held does")
    return {
        EARLY: f"the first {plan.early_picks} cards added in act 1: {first} "
               f"{'come first and are' if len(plan.early_roles) != 1 else 'comes first and is'} never "
               "over-supplied; a card of another role is taken only when it is clearly the strongest card offered"
               + (f". Of these, {' and '.join(r.replace('_', ' ') for r in _early_lead(plan))} lead"
                  " (fills_priority): the first floors are won by ending fights fast, so a Block card is taken "
                  "ahead of a damage card only when it is clearly the stronger card"
                  if len(_early_lead(plan)) < len(plan.early_roles) else ""),
        BUILD: build,
        LATE: f"{'every act' if (thin or 9) <= 1 else f'act {thin} onwards'}: {lead}"
              ", then the other missing or short roles; skip cards that worsen the balance "
              "and, for a thin deck, skip neutral cards unless clearly strong",
    }


_MARKUP = re.compile(r"\[/?[A-Za-z_]+(?:[=:][^\]]*)?\]")
_GAINS_BLOCK = re.compile(r"\bgains? (?:another )?(?:\d+ )?(?:additional )?Block\b|\bdouble your Block\b", re.I)
_STRENGTH = re.compile(r"\bgain \d+ Strength\b(?! this turn)", re.I)          # lasting Strength only
_RAMPS = re.compile(r"\bincrease (?:(?:this card's|its) damage|the damage of ALL)\b", re.I)
_BLOCK_STAT = re.compile(r"\bgain \d+ (?:Dexterity|Plating)\b(?! this turn)|\bincrease this card's Block\b", re.I)
# A Power stays for the fight, so one that deals damage, raises damage taken or replays Attacks
# makes damage grow; one that speaks of Block makes Block grow or repeat.
_POWER_DAMAGE = re.compile(r"\bdeals? [^.]{0,30}\bdamage\b|\benem(?:y|ies) takes? [^.]*\bdamage\b|\bAttacks?\b"
                           r"|\bplayed against\b|\bPoison\b|\bShivs?\b", re.I)
# The same for the other characters' own ways of dealing damage: Doom, Orbs that hit, enemies losing HP.
_POWER_DAMAGE_MORE = re.compile(r"\bDoom\b(?! to yourself)|\b(?:Lightning|Dark|Glass)\b|\btakes? \d+ damage\b|\bReplay\b"
                                r"|\benem(?:y|ies) loses? (?:\d+|that much) HP\b", re.I)
# Damage that does not come from the card's own hit: generated Shivs, applied Poison or Doom, Orbs that hit.
_INDIRECT_DAMAGE = re.compile(r"\bShivs?\b|\bappl(?:y|ies) \d+ (?:Poison|Doom)\b|\benem(?:y|ies) loses? \d+ HP\b"
                              r"|\bChannels? (?:\w+ )?(?:Lightning|Dark|Glass)\b", re.I)
_POWER_BLOCK = re.compile(r"\bBlock\b", re.I)
_DEALS_DAMAGE = re.compile(r"\bdeals? [^.]{0,30}\bdamage\b", re.I)
# The other characters' Block: Osty takes the hits a Summon gives him HP for, and Frost gains Block every turn.
_SUMMONS = re.compile(r"\bSummons? (?:\d+|X)\b", re.I)
_FROST = re.compile(r"\bChannels? (?:\w+ )?Frost\b", re.I)
# Scaling that is neither Strength nor a Power: the Sovereign Blade grows with every Forge, Orbs with Focus.
_FORGES = re.compile(r"\bForges? \d+\b", re.I)
_FOCUS = re.compile(r"\bgain \d+ Focus\b(?! this turn)", re.I)
_ORBS = re.compile(r"\bOrbs?\b", re.I)
# What lasts and keeps damage off: Intangible, prevented HP loss, a Power that weakens what enemies hit with.
_POWER_GUARD = re.compile(r"\bIntangible\b|\bprevent the next\b|\b(?:it|enem(?:y|ies)) loses? \d+ Strength\b"
                          r"|\bappl(?:y|ies) \d+ Weak\b", re.I)
_WEAKENS = re.compile(r"\bappl(?:y|ies|ying)\b[^.]*\bWeak\b|\benem(?:y|ies) loses? (?:\d+|X) Strength\b"
                      r"|\benemies lose (?:\d+|X) Strength\b", re.I)
_OSTY_DIES = re.compile(r"\bOsty dies\b|\bhe dies\b", re.I)
_STAR_COST_ONLY = re.compile(r"\D")
_DEAD_TYPES = ("curse", "status")

# Stars a Regent card gains each time it is played (base values of the pinned build; a Power's are per turn).
# By id, because the game writes Star amounts as icons that a text rule cannot count.
STAR_GAIN = {"VENERATE": 2, "GATHER_LIGHT": 1, "GLOW": 1, "HIDDEN_CACHE": 4, "SOLAR_STRIKE": 1, "SHINING_STRIKE": 2,
             "BIG_BANG": 1, "CONVERGENCE": 1, "ROYAL_GAMBLE": 9, "GENESIS": 2, "THE_SEALED_THRONE": 4}
# Their Star costs, for a deck observed without the card's own star_cost field.
STAR_COST = {"SEVEN_STARS": 7, "DECISIONS_DECISIONS": 6, "COMET": 5, "NEUTRON_AEGIS": 5, "ROYAL_GAMBLE": 5,
             "DEVASTATE": 4, "THE_SMITH": 4, "ALIGNMENT": 3, "ASTRAL_PULSE": 3, "DYING_STAR": 3, "GAMMA_BLAST": 3,
             "REFLECT": 3, "RESONANCE": 3, "THE_SEALED_THRONE": 3, "FALLING_STAR": 2, "GUIDING_STAR": 2,
             "METEOR_SHOWER": 2, "PARTICLE_WALL": 2, "QUASAR": 2, "CLOAK_OF_STARS": 1, "CRESCENT_SPEAR": 1}
# v0.111 lowered three Star costs (Alignment and Resonance 3 to 2, Guiding Star 2 to 1); the Stars gained did not change.
_STAR_COSTS = {"v0.113.1": {**STAR_COST, "ALIGNMENT": 2, "RESONANCE": 2, "GUIDING_STAR": 1}}
# Cards whose text gains energy (v0.111; by id, because the game writes energy as icons too). With the cards that
# draw, they are what the track "flow" counts.
ENERGY_GAIN = frozenset({
    "BLOODLETTING", "DRUM_OF_BATTLE", "FORGOTTEN_RITUAL", "OFFERING", "PYRE",                               # Ironclad
    "ADRENALINE", "SIDESTEP", "TACTICIAN",                                                                  # Silent
    "CHARGE_BATTERY", "ENERGY_SURGE", "SCAVENGE", "SUBROUTINE", "SUNDER", "SUPERCRITICAL", "TURBO",         # Defect
    "ALIGNMENT", "BIG_BANG", "CONVERGENCE", "HEGEMONY", "ORBIT", "REFINE_BLADE",                            # Regent
    "BORROWED_TIME", "DELAY", "DEMESNE", "FRIENDSHIP", "INVOKE", "NEUROSURGE", "WISP",                      # Necrobinder
    "AUTOMATION", "BRIGHTEST_FLAME", "OUTMANEUVER", "PRODUCTION", "RELAX", "RESTLESSNESS"})                 # colorless
_DRAWS = re.compile(r"\bdraws? (?:\d+|X) (?:additional )?cards?\b", re.I)
# A relic that forbids drawing during the player's turn (Fiddle, v0.113): the draw a card's own text gives then
# does nothing, so such a card is no longer what the track "flow" counts. Seen live (traces/20261201T154649Z-b8a8f2):
# Fiddle was taken with nine such cards held, and three more were added afterwards as "improves".
_NO_TURN_DRAW = re.compile(r"may not draw (?:any )?cards? during your turn", re.I)

RULES = {
    "counted": "cards added beyond the starter (rarity not Basic); curses and statuses are counted apart; a card "
               "can hold more than one role, and a card with none is listed under other (draw, energy, debuffs)",
    "damage": "an Attack that deals damage, or a card that adds Shivs, applies Poison or Doom, makes an enemy lose "
              "HP, or Channels Lightning, Dark or Glass",
    "block": "a card that is not a Power and gains Block, Summons (Osty takes the hits) or Channels Frost",
    "damage_scaling": "lasting Strength gain, an attack that raises its own damage, Forge, lasting Focus, or a Power "
                      "that deals damage, raises the damage enemies take, replays Attacks or works through Doom or Orbs",
    "block_scaling": "lasting Dexterity, Plating or Focus, a card that raises its own Block, or a Power that gains, "
                     "keeps or multiplies Block, Summons, grants Intangible or weakens what enemies hit with",
    "front_line_status": "damage and block: over_supplied when a role holds at least front_min added cards and at "
                         "least front_lead more than the other; the other is then short; missing when it holds "
                         "none; otherwise balanced. A starter attack or Block card the deck no longer holds "
                         "(starter_removed) is taken off that role's added cards first: an added card that only "
                         "replaces a removed starter card is not counted toward over-supply",
    "scaling_status": "missing with no source, covered with at least one, full at scaling_full or more; copies of "
                      "one card count as one source",
    "limits": "counts cards, not strength: relics, upgrades and card quality are not weighed",
    "copies": "an offered card the deck already holds carries further_copy: the copies held, no_downside (whether "
              "the card is one of the few that cost a deck nothing to hold in numbers: " + ", ".join(NO_DOWNSIDE_NAMES)
              + "), and the chances by the third turn of a fight (first pass through the deck, five cards a turn, "
              "extra draw ignored) of holding at least one copy now and with this one added, and of having drawn "
              "two of them. A second copy is weighed like any other offer: it is taken for a job this deck still "
              "needs and never for its grade alone, since the grade rates one copy. A copy beyond the second "
              f"(copies_held {COPY_LIMIT} or more) is listed as copies under adds_to_over_supplied and its effect "
              "is worsens, whatever its grade (an S card included), whatever else it fills and in every act: two "
              "copies do the card's job, and a third is drawn in place of a card the deck lacks. Only a "
              "no_downside card is left out of that. A card that charges a cost at the start of every turn once "
              "played (further_copy.per_turn_cost: " + ", ".join(PER_TURN_COST_NAMES) + " and any card whose text "
              "says so) is held once: its second copy is already listed as copies and worsens, because it doubles "
              "what every turn costs",
    "purpose": "an offered card whose effect is neutral fills no missing or short role or track: it carries "
               "needs_purpose, and is added only for a job you can name that no card the deck holds does",
    "plain_damage": "an offered Attack whose only role is damage (no Block, no scaling, no Weak or Vulnerable "
                    "applied: it is taken for its damage and adds nothing that lasts) is front-loaded damage: "
                    "what a starter deck needs on its first floors. Once the deck holds "
                    f"{PLAIN_ATTACK_FROM} added damage cards, or from act {PLAIN_ATTACK_ACT} on, it is listed as "
                    "plain_damage under adds_to_over_supplied and its effect is worsens, unless damage is missing "
                    "or the card also fills a track: the fights ahead are decided by damage that grows, Block and "
                    "draw, and it is drawn in place of them. It carries plain_attack: the added damage cards "
                    "held, and hits_all_already_held (the held attacks that hit ALL enemies) when it would only "
                    "be one more of those",
}


def _field(card, key):
    value = card.get(key)
    return value if value is not None else card.get("card_" + key)


def _text(card) -> str:
    return _MARKUP.sub("", str(_field(card, "description") or ""))


def _cid(card) -> str:
    cid = str(_field(card, "id") or "").strip().upper().removeprefix("CARD.")
    return cid.removesuffix("_CARD")


def card_roles(card) -> tuple:
    """The roles one card holds, read from its type and text. Empty for support cards, curses and statuses."""
    kind = str(_field(card, "type") or "").strip().lower()
    text = _text(card)
    if kind in _DEAD_TYPES:
        return ()
    power, roles = kind == "power", []
    if (kind == "attack" and re.search(r"\bdamage\b", text, re.I)) or (not power and _INDIRECT_DAMAGE.search(text)):
        roles.append("damage")
    if not power and (_GAINS_BLOCK.search(text) or _SUMMONS.search(text) or _FROST.search(text)):
        roles.append("block")
    guards = bool(power and (_POWER_GUARD.search(text) or _SUMMONS.search(text) or _FROST.search(text)))
    blocks = power and _POWER_BLOCK.search(text) and not _DEALS_DAMAGE.search(text)
    orbs = bool(_FOCUS.search(text) or (power and _ORBS.search(text) and not blocks and not _POWER_DAMAGE_MORE.search(text)))
    if (_STRENGTH.search(text) or _RAMPS.search(text) or _FORGES.search(text) or orbs
            or (power and _POWER_DAMAGE.search(text) and (not guards or _DEALS_DAMAGE.search(text)))
            or (power and _POWER_DAMAGE_MORE.search(text) and not blocks and not guards)):
        roles.append("damage_scaling")
    if _BLOCK_STAT.search(text) or blocks or guards or orbs:
        roles.append("block_scaling")
    return tuple(roles)


# ---------------------------------------------------------------------------
# character tracks: one count each of what a character's own mechanic needs
# ---------------------------------------------------------------------------

_SOFTENS = re.compile(r"\bappl(?:y|ies|ying)\b[^.]*\b(?:Weak|Vulnerable)\b", re.I)
_HITS_ALL = re.compile(r"\bdamage\b[^.]*\bto ALL enemies\b|\bALL enemies\b[^.]*\bdamage\b", re.I)


def plain_attack(card) -> bool:
    """Whether the card is an Attack whose only role is damage and which applies no Weak or Vulnerable:
    front-loaded damage and nothing that lasts. (Draw does not exempt it: the owner names Predator.)"""
    return (str(_field(card, "type") or "").strip().lower() == "attack" and card_roles(card) == ("damage",)
            and not _SOFTENS.search(_text(card)))


def hits_all(card) -> bool:
    """Whether the card is an Attack that deals its damage to ALL enemies."""
    return str(_field(card, "type") or "").strip().lower() == "attack" and bool(_HITS_ALL.search(_text(card)))


def _star_cost(card) -> int:
    raw = _field(card, "star_cost")
    if raw is not None and not _STAR_COST_ONLY.search(str(raw).strip() or "x"):
        return int(str(raw).strip())
    return _STAR_COSTS[builds.active().tables].get(_cid(card), 0)


def draw_block(relics) -> str | None:
    """The name of a relic among ``relics`` (dicts with a description) that forbids drawing cards during the
    player's turn; None when there is none."""
    for relic in relics or []:
        if isinstance(relic, dict) and _NO_TURN_DRAW.search(_MARKUP.sub("", str(
                relic.get("description") or relic.get("relic_description") or ""))):
            return str(relic.get("name") or relic.get("relic_name") or relic.get("id") or "a held relic")
    return None


def _draw_entries(deck) -> list:
    """(name, copies) of the deck's cards whose own text draws cards when played."""
    out = []
    for entry in deck if isinstance(deck, list) else []:
        if (isinstance(entry, dict) and str(entry.get("type") or "").strip().lower() not in _DEAD_TYPES
                and _DRAWS.search(_text(entry))):
            n = entry.get("count") if type(entry.get("count")) is int and entry["count"] > 0 else 1
            out.append((str(entry.get("name") or entry.get("id") or "?"), n))
    return sorted(out)


def draw_cards(deck) -> list:
    """The deck's cards whose own text draws cards when played, as names with their copies."""
    return [name + (f" x{n}" if n > 1 else "") for name, n in _draw_entries(deck)]


def draw_block_text(relic, deck, held: bool) -> str | None:
    """What a relic that forbids drawing during the player's turn does to this deck, in a sentence; None when the
    deck is not observed. ``held``: the relic is owned, not one offered on this screen."""
    if not isinstance(deck, list):
        return None
    cards, copies = draw_cards(deck), sum(n for _, n in _draw_entries(deck))
    listed = (f"{copies} card{'s' if copies != 1 else ''} in the deck have draw in {'their' if copies != 1 else 'its'} text ({', '.join(cards)})" if cards
              else "no card in the deck draws")
    if held:
        return (f"{relic} IS HELD: no card is drawn during your turn, so the draw a card gives when it is played "
                f"does nothing ({listed}). Judge such a card by the rest of its text only: a grade it earned for "
                "its draw no longer applies. The cards in hand at the start of the turn are all the turn gets, so "
                "energy and cheap cards are what use them.")
    return (f"{relic} forbids drawing cards during your turn for the rest of the run: {listed}; that part of their "
            "text would do nothing, and so would the draw of every card taken later. Count that against the cards "
            "it draws at the start of each turn.")


def card_marks(card, no_draw: bool = False) -> dict:
    """What one card is to the character tracks: Weak applied, Osty summoned or lost, Frost, draw or energy,
    Stars gained and spent. ``no_draw``: a held relic forbids drawing during the turn, so draw is not counted."""
    kind = str(_field(card, "type") or "").strip().lower()
    if kind in _DEAD_TYPES:
        return {}
    text = _text(card)
    marks = {"weak": bool(_WEAKENS.search(text)), "summon": bool(_SUMMONS.search(text)),
             "osty_dies": bool(_OSTY_DIES.search(text)), "frost": bool(_FROST.search(text)),
             "flow": (bool(_DRAWS.search(text)) and not no_draw) or _cid(card).removesuffix("_CARD") in ENERGY_GAIN,
             "star_gain": STAR_GAIN.get(_cid(card), 0), "star_cost": _star_cost(card)}
    return {k: v for k, v in marks.items() if v}


def _track_weak(plan, deck_size, marks, names, act=None):
    """Weak (or lost enemy Strength): enough sources to keep it on the enemy, and no more than the deck uses."""
    count = marks["weak"]
    per, least = plan.targets.get("weak_per_cards", 10), plan.targets.get("weak_min", 2)
    over = plan.targets.get("weak_over", 2)
    target = max(least, math.ceil(deck_size / per)) if per else least
    status = "missing" if count == 0 else "short" if count < target else "covered" if count < target + over else "over_supplied"
    wanted = f"one per {per} cards in the deck (at least {least})" if per else f"{least} in the deck"
    return {"count": count, "target": target, "cards": names["weak"], "status": status,
            "rule": f"cards that apply Weak or lower enemy Strength, the starter's included: {wanted} keeps what "
                    f"enemies hit with down; {over} more than that is too many"}


def _track_summon(plan, deck_size, marks, names, act=None):
    """The Necrobinder: Osty's HP is Block that lasts, so the deck keeps Summon cards."""
    count, target = marks["summon"], plan.targets.get("summon_min", 2)
    status = "missing" if count == 0 else "short" if count < target else "covered"
    return {"count": count, "target": target, "cards": names["summon"], "status": status,
            "rule": f"cards that Summon, the starter's included: at least {target} keep Osty alive to take hits"}


def _track_osty(plan, deck_size, marks, names, act=None):
    count, allowed = marks["osty_dies"], plan.targets.get("osty_dies_ok", 0)
    rule = "cards that kill Osty for a one-time effect: each one gives up the HP the Summon cards built"
    if allowed:
        rule += f"; {allowed} can be carried, another is too many"
    return {"count": count, **({"allowed": allowed} if allowed else {}), "cards": names["osty_dies"],
            "status": "over_supplied" if count > allowed else "covered", "rule": rule}


def _deck_target(plan, act):
    """The deck size the plan holds to in ``act`` (an unknown act is read as act 1); None when it holds to none."""
    if plan.deck_targets:
        return plan.deck_targets.get(act if type(act) is int else 1)
    return plan.deck_target


def _track_deck_size(plan, deck_size, marks, names, act=None):
    target = _deck_target(plan, act)
    status = "covered" if target is None or deck_size < target else "over_supplied"
    held = (f"the {target} cards this plan holds to" + (" in this act" if plan.deck_targets else "")
            if target is not None else "no target in this act")
    return {"count": deck_size, "target": target, "cards": [], "status": status,
            "rule": f"deck size against {held}: at or above a target a card is added only "
                    "when it fills a missing or short role or track or adds scaling the deck is not yet full of, and "
                    "a removal comes before an addition"}


def _track_stars(plan, deck_size, marks, names, act=None):
    """The Regent: Stars gained over one pass through the deck against the Star costs held."""
    gain, cost = marks["star_gain"], marks["star_cost"]
    owed, slack = plan.targets.get("star_deficit", 3), plan.targets.get("star_slack", 2)
    status = ("short" if cost - gain > owed else "over_supplied" if gain - cost > slack else "balanced")
    return {"count": gain - cost, "star_gain": gain, "star_cost": cost, "cards": names["star_gain"],
            "spenders": names["star_cost"], "status": status,
            "rule": "Stars the deck's cards gain in one pass (a Power counted for one turn) minus the Star costs "
                    f"held; short when the costs are more than {owed} higher (about what the starting relic's Stars "
                    f"pay for in a fight), over-supplied when more than {slack} Stars would go unspent. Stars from "
                    "relics are not counted"}


def _track_frost(plan, deck_size, marks, names, act=None):
    """The Defect: Frost Orbs are Block that repeats, and a bigger deck needs more cards that Channel them."""
    count = marks["frost"]
    target = max(plan.targets.get("frost_min", 2), math.ceil(deck_size / plan.targets.get("frost_per_cards", 10)))
    most = plan.targets.get("frost_max")
    status = ("missing" if count == 0 else "short" if count < target else
              "over_supplied" if most is not None and count >= most else "covered")
    return {"count": count, "target": target, "cards": names["frost"], "status": status,
            "rule": f"cards that Channel Frost: one per {plan.targets.get('frost_per_cards', 10)} cards in the deck (at "
                    f"least {plan.targets.get('frost_min', 2)}) give the deck Block that repeats every turn"
                    + (f"; from {most} on another adds little" if most is not None else "")}


def _track_flow(plan, deck_size, marks, names, act=None):
    """Cards that draw or give energy, for a character whose best decks take one at any count. The status is
    always "wanted": such a card fills something whatever the deck holds, and is never what the phase takes first."""
    return {"count": marks["flow"], "cards": names["flow"], "status": "wanted",
            "rule": "cards that draw or give energy, the starter's included: the top of the best players' lists "
                    "for this character. One is worth taking at any count; it does not come before a missing or "
                    "short role"}


_TRACKS = {"weak": _track_weak, "summon": _track_summon, "osty": _track_osty, "deck_size": _track_deck_size,
           "stars": _track_stars, "frost": _track_frost, "flow": _track_flow}
NEEDS, EXCESS = ("missing", "short"), ("over_supplied", "full")


def _cap(value, act) -> int:
    """A role's cap in ``act``: the number itself, or the act's entry of a per-act list (an unknown act is act 1)."""
    if isinstance(value, (list, tuple)):
        return value[min(max(act if type(act) is int else 1, 1), len(value)) - 1]
    return value


def _limits(plan: DeckPlan, act=None) -> dict:
    return {"front_min": plan.front_min, "front_lead": plan.front_lead, "scaling_full": plan.scaling_full,
            "deck_target": _deck_target(plan, act),
            **({"star_deficit": plan.targets.get("star_deficit", 3)} if "stars" in plan.tracks else {}),
            **({"caps": {role: _cap(value, act) for role, value in plan.caps.items()}} if plan.caps else {}),
            **({"never_over": list(plan.never_over)} if plan.never_over else {}),
            **({"front_floor": {role: _cap(value, act) for role, value in plan.front_floor.items()}}
               if plan.front_floor else {}),
            **({"plain_attack_from": _cap(plan.plain_from, act)} if plan.plain_from else {}),
            **({"copy_limit": plan.copy_limit} if plan.copy_limit else {}),
            **({"scaling_min": dict(plan.scaling_min)} if plan.scaling_min else {})}


def _statuses(counts, limits, removed=None) -> dict:
    """Each role's status. ``removed``: the starter's cards of a front-line role the deck no longer holds; they
    are taken off that role's added cards, so a deck that lost three Strikes and added four attacks is rated as
    holding one. A role is missing only when no card of it was added at all."""
    out = {}
    caps, never, least = limits.get("caps") or {}, limits.get("never_over") or (), limits.get("scaling_min") or {}
    floors = limits.get("front_floor") or {}
    net = {role: max(0, counts[role] - (removed or {}).get(role, 0)) for role in FRONT}
    for role, other in (FRONT, FRONT[::-1]):
        mine, theirs = net[role], net[other]
        ahead = mine >= limits["front_min"] and mine - theirs >= limits["front_lead"] and role not in never
        out[role] = ("over_supplied" if ahead or (role in caps and mine >= caps[role]) else
                     "missing" if counts[role] == 0 else
                     "short" if (theirs >= limits["front_min"] and theirs - mine >= limits["front_lead"])
                     or counts[role] < floors.get(role, 0) else "balanced")
    for role in SCALING:
        if least.get(role) == 0:    # a role the plan does not seek is never missing or short
            out[role] = "not_sought" if counts[role] < limits["scaling_full"] else "full"
            continue
        out[role] = ("missing" if counts[role] == 0 else "short" if counts[role] < least.get(role, 1) else
                     "covered" if counts[role] < limits["scaling_full"] else "full")
    return out


def _by_act(value, what: str) -> str:
    """A limit that is one number or one per act, in words."""
    if isinstance(value, (list, tuple)):
        return (f"{value[0]} {what} in act 1" + "".join(f", {n} in act {i}" for i, n in enumerate(value[1:-1], 2))
                + f" and {value[-1]} after")
    return f"{value} {what}"


def _rules(plan: DeckPlan) -> dict:
    """``RULES`` as this plan applies them: its own limits on damage, Block and scaling are said where it has any."""
    if not (plan.caps or plan.never_over or plan.scaling_min or plan.front_floor or plan.plain_from
            or plan.copy_limit):
        return RULES
    front = RULES["front_line_status"]
    for role, cap in plan.caps.items():
        if isinstance(cap, (list, tuple)):
            cap = (f"{cap[0]} added cards in act 1" + "".join(f", {n} in act {i}" for i, n in enumerate(cap[1:-1], 2))
                   + f" and {cap[-1]} after")
        else:
            cap = f"{cap} added cards"
        front += f"; {role.replace('block', 'Block')} is also over-supplied from {cap}, whatever the other holds"
    for role in plan.never_over:
        front += f"; {role.replace('block', 'Block')} is never over-supplied"
    for role, floor in plan.front_floor.items():
        front += f"; {role.replace('block', 'Block')} is short below {_by_act(floor, 'added cards')}"
    scaling = RULES["scaling_status"] + "".join(
        (f"; {role.replace('_', ' ').replace('block', 'Block')} is short below {n} sources" if n else
         f"; {role.replace('_', ' ').replace('block', 'Block')} is not sought by this plan (not_sought): it is "
         "never missing or short, and a card of it is taken only for what it does the turn it is played or for an "
         "engine the deck already runs")
        for role, n in plan.scaling_min.items() if n != 1)
    plain = RULES["plain_damage"]
    if plan.plain_from:
        plain = ("an offered Attack whose only role is damage (no Block, no scaling, no Weak or Vulnerable applied) "
                 "is front-loaded damage, which this plan keeps taking while damage is short. Once the deck holds "
                 f"{_by_act(plan.plain_from, 'added damage cards')}, one more is listed as plain_damage under "
                 "adds_to_over_supplied and its effect is worsens, unless the card also fills a track: the deck "
                 "then holds its attacks and needs to draw them, not add to them. It carries plain_attack: the "
                 "added damage cards held, and hits_all_already_held (the held attacks that hit ALL enemies) "
                 "when it would only be one more of those")
    copies = RULES["copies"]
    if plan.copy_limit and plan.copy_limit < COPY_LIMIT:
        copies += (". This plan is stricter (limits.copy_limit): a card is held once, so the second copy of any "
                   "card is already listed as copies and its effect is worsens, whatever its grade, whatever it "
                   "fills and in every act; what the deck still needs comes from a card it does not hold. Only a "
                   "no_downside card is left out")
    return {**RULES, "front_line_status": front, "scaling_status": scaling, "plain_damage": plain,
            "copies": copies}


def phase(act, added, plan: DeckPlan | None = None) -> str:
    """Which deck-building phase applies: by act, and in act 1 by the cards added beyond the starter.
    An unknown act is read as act 1. Without a plan, Ironclad's of the build in use."""
    plan = plan or plan_for("IRONCLAD")
    thin = plan.thin_from_act
    if act is not None and act >= 2:
        return LATE if thin is not None and act >= thin else BUILD
    if added < plan.early_picks:
        return EARLY
    return LATE if thin is not None and thin <= 1 else BUILD


def _priority(stage, status, plan, tracks) -> list:
    """The roles and tracks to take first in this phase, most urgent first."""
    wanted = [name for name in plan.tracks if tracks[name]["status"] in NEEDS]
    if stage == EARLY:
        return wanted + list(plan.early_roles)
    short = [r for r in ROLES if status[r] in NEEDS]
    lead = [r for r in (plan.late_first if stage == LATE else plan.build_first) if r in short]
    return wanted + lead + [r for r in short if r not in lead]


def balance(deck, act=None, character=None, plan: DeckPlan | None = None, relics=None, mode=None) -> dict | None:
    """Role counts, statuses and the phase's priorities for an observed permanent deck; None when the
    deck is unknown. ``act`` is the current act number when known, ``character`` selects the plan;
    ``plan`` replaces it (a variant under comparison). ``relics`` are the relics held: one that forbids
    drawing during the turn takes the cards that only draw out of the track "flow". ``mode`` is the run's mode
    (``game.modes``): a Dread run is counted by the character's Dread plan where it has one."""
    if not isinstance(deck, list):
        return None
    plan = plan or plan_for(character, mode=mode)
    blocked = draw_block(relics)
    counts = {role: 0 for role in (*ROLES, "other")}
    names = {role: [] for role in counts}
    marks = {key: 0 for key in ("weak", "summon", "osty_dies", "frost", "flow", "star_gain", "star_cost")}
    mark_names = {key: [] for key in marks}
    starter, dead, size, added, aoe = {role: 0 for role in FRONT}, 0, 0, 0, []
    for entry in deck:
        if not isinstance(entry, dict):
            continue
        n = entry.get("count") if type(entry.get("count")) is int and entry["count"] > 0 else 1
        size += n
        if str(entry.get("type") or "").strip().lower() in _DEAD_TYPES:
            dead += n
            continue
        label = str(entry.get("name") or entry.get("id") or "?") + (f" x{n}" if n > 1 else "")
        if hits_all(entry):
            aoe.append(label)
        for key, value in card_marks(entry, bool(blocked)).items():   # the tracks count the starter's cards too
            marks[key] += n * (value if type(value) is int else 1)
            mark_names[key].append(label)
        roles = card_roles(entry)
        if str(entry.get("rarity") or "").strip().lower() == "basic":
            for role in roles:
                if role in starter:
                    starter[role] += n
            continue
        added += n
        for role in roles or ("other",):
            counts[role] += 1 if role in SCALING else n     # copies of one card are one source of scaling
            names[role].append(label)
    act = act if type(act) is int else None
    limits = _limits(plan, act)
    held = STARTER_FRONT.get(character_key(character)) or {}     # an unknown character: nothing is taken off
    removed = {role: max(0, held.get(role, 0) - starter[role]) for role in FRONT}
    status = _statuses(counts, limits, removed)
    tracks = {name: _TRACKS[name](plan, size, marks, {k: sorted(v)[:MAX_NAMES] for k, v in mark_names.items()}, act)
              for name in plan.tracks}
    if blocked and "flow" in tracks:
        tracks["flow"]["rule"] = (f"cards that give energy, the starter's included. {blocked} is held, so a card's "
                                  "own draw does nothing and is not counted here: a card that only draws fills "
                                  "nothing. An energy card is worth taking at any count; it does not come before "
                                  "a missing or short role")
    stage = phase(act, added, plan)
    neutral = neutral_cards(plan, act)
    rule = phase_rules(plan)[stage]
    if stage == BUILD and neutral == "skip_unless_strong":
        rule = f"act {plan.skip_neutral_from_act} onwards: {LEAVE_NEUTRAL}"
    sides = {"damage": counts["damage"] + counts["damage_scaling"], "block": counts["block"] + counts["block_scaling"]}
    return {
        "label": "DECK BALANCE: the cards added beyond the starter, counted by what they do. Rules over card text, "
                 "not a strength score.",
        "character": character_key(character), "plan": plan.note,
        "phase": stage, "phase_rule": rule, **({"neutral_cards": neutral} if neutral else {}), "priority": _priority(stage, status, plan, tracks),
        **({"early_lead": [name for name in plan.tracks if tracks[name]["status"] in NEEDS] + _early_lead(plan)}
           if stage == EARLY else {}),
        "act": act, "deck_size": size, "curses_and_statuses": dead, "starter_cards": starter, "starter_removed": removed,
        "cards_added": added, "attacks_that_hit_all": sorted(aoe)[:MAX_NAMES],
        "added": {role: {"count": counts[role], "cards": sorted(names[role])[:MAX_NAMES]} for role in counts},
        "status": status,
        "tracks": tracks,
        "short": [r for r in ROLES if status[r] in NEEDS] + [t for t in plan.tracks if tracks[t]["status"] in NEEDS],
        "over_supplied": ([r for r in ROLES if status[r] in EXCESS]
                          + [t for t in plan.tracks if tracks[t]["status"] in EXCESS]),
        "lighter_side": None if sides["damage"] == sides["block"] else min(sides, key=sides.get),
        "limits": limits,
        "rules": _rules(plan),
        **({"draw_blocked": {"by": blocked, "cards_whose_draw_does_nothing": draw_cards(deck),
                             "note": draw_block_text(blocked, deck, True)}} if blocked else {}),
    }


def _copy_odds(size, held) -> dict | None:
    """What one more copy of a card held ``held`` times does in a deck of ``size`` cards, as chances in percent
    by the third turn of a fight (15 cards seen, extra draw ignored): at least one copy drawn now and with the
    copy added, and two or more of them drawn then. None when the deck is too small to say."""
    if type(size) is not int or type(held) is not int or held < 1 or size < held:
        return None

    def drawn(n, k) -> list:
        """[chance of none, chance of exactly one] of ``k`` copies among the cards seen of a deck of ``n``."""
        seen = min(n, 15)
        ways = math.comb(n, seen)
        return [math.comb(n - k, seen) / ways, k * math.comb(n - k, seen - 1) / ways]

    after = drawn(size + 1, held + 1)
    return {"at_least_one_now": round(100 * (1 - drawn(size, held)[0])),
            "at_least_one_with_this_copy": round(100 * (1 - after[0])),
            "two_or_more_with_this_copy": round(100 * max(0.0, 1 - after[0] - after[1]))}


def no_downside(character, card) -> bool:
    """Whether the card is one of the few with no downside to holding it in numbers (``NO_DOWNSIDE``): the one
    kind of card a copy beyond the second is not advised against."""
    found = expert_grades.lookup(character, card)
    names = {found[0]} if found else set()
    names.update(str(_field(card, k) or "") for k in ("id", "card_id", "name"))
    return any(re.sub(r"[^A-Z0-9]", "", n.upper().removesuffix("+")) in NO_DOWNSIDE for n in names)


def per_turn_cost(card) -> bool:
    """Whether the card charges a cost at the start of every turn once played (Inferno's HP, Neurosurge's Doom on
    yourself): the kind of card held once, since a second copy doubles the cost of every turn."""
    names = {str(_field(card, k) or "") for k in ("id", "card_id", "name")}
    if any(re.sub(r"[^A-Z0-9]", "", n.upper().removesuffix("+")) in _PER_TURN_COST_IDS for n in names):
        return True
    return bool(_PER_TURN_COST.search(_text(card)))


def _further_copy(state, card, fills) -> dict | None:
    """The ``further_copy`` entry of an offered card the deck already holds (``RULES["copies"]``); None for a
    first copy or a card whose count is not known. ``fills``: the card fills a role or track the deck needs."""
    held = card.get("owned_copies")
    if type(held) is not int or held < 1:
        return None
    free = no_downside(state.get("character"), card)
    costly = per_turn_cost(card)
    limit = (state.get("limits") or {}).get("copy_limit") or COPY_LIMIT     # the plan's own, when it has one
    over = costly or (held >= limit and not free)
    odds = _copy_odds(state.get("deck_size"), held)
    if costly:
        why = (f"; this would be copy {held + 1} of a card that charges a cost at the start of every turn: such a "
               "card is held once. A second copy doubles what every turn of every fight costs: strongly advised "
               "against and counted as worsening, whatever its grade and whatever else it fills")
    elif over and held < COPY_LIMIT:
        why = ("; this would be the second copy, and this character's plan holds a card once: a second copy is "
               "almost never worth a pick, so it is strongly advised against and counted as worsening, whatever "
               "the card's grade and whatever else it fills. What the deck still needs comes from a card it "
               "does not hold")
    elif over:
        why = (f"; this would be copy {held + 1}: a copy beyond the second is strongly advised against and "
               "counted as worsening, whatever the card's grade and whatever else it fills")
    elif free:
        why = "; this card is one of the few with no downside to holding it in numbers"
    else:
        why = ("; this would be the second copy: take it for a job this deck still needs"
               + ("" if fills else " (the counts show none)") + ", never for its grade alone. A third will be "
               "advised against")
    return {"copies_held": held, "no_downside": free, **({"per_turn_cost": True} if costly else {}),
            **({"by_turn_3_pct": odds} if odds else {}),
            "over_limit": over,
            "note": "The grade rates one copy of this card. Another copy adds what the chances show: the card is "
                    "found sooner, and an effect that needs two of them in play (it stacks) happens in the share "
                    "of fights where two are drawn" + why}


def _late_plain_attack(state, card, fills) -> dict | None:
    """The ``plain_attack`` entry of an offered Attack that only deals damage and comes too late to be what the
    deck needs (``RULES["plain_damage"]``); None for any other offer. ``fills``: what the card fills."""
    if state.get("phase") == EARLY or state["status"]["damage"] == "missing" or not plain_attack(card):
        return None
    if any(name != "damage" for name in fills):     # it also fills a track: draw for the Ironclad, Weak while short
        return None
    held, act = state["added"]["damage"]["count"], state.get("act")
    own = state["limits"].get("plain_attack_from")      # the plan's own count for this act, when it has one
    if not (held >= own if own is not None else (act or 1) >= PLAIN_ATTACK_ACT or held >= PLAIN_ATTACK_FROM):
        return None
    aoe = state.get("attacks_that_hit_all") or []
    return {"added_damage_cards_held": held, **({"hits_all_already_held": aoe} if aoe and hits_all(card) else {}),
            "note": ("An Attack taken for its damage alone, offered when the deck already holds its attacks: one "
                     "more is drawn in place of them. Counted as worsening" if own is not None else
                     "An Attack taken for its damage alone: front-loaded damage, which the deck's first floors need and "
                     "the fights ahead are not decided by. Counted as worsening")
                    + (": the deck already holds an attack that hits ALL enemies, so this is one more of a job "
                       "that is done" if aoe and hits_all(card) else "")}


def _track_effect(state, marks, earns_slot) -> tuple:
    """(tracks the card fills, tracks it worsens) for the deck ``state`` describes.

    ``earns_slot``: the card fills a missing or short role, or adds scaling the deck is not yet full of,
    which is what a deck held to a target size still makes room for."""
    tracks, fills, worse, limits = state.get("tracks") or {}, [], [], state["limits"]
    status = {name: row["status"] for name, row in tracks.items()}
    if "weak" in status and marks.get("weak"):
        (fills if status["weak"] in NEEDS else worse if status["weak"] in EXCESS else []).append("weak")
    if "summon" in status and marks.get("summon") and status["summon"] in NEEDS:
        fills.append("summon")
    if "osty" in status and marks.get("osty_dies") and tracks["osty"]["count"] >= tracks["osty"].get("allowed", 0):
        worse.append("osty")
    if "frost" in status and marks.get("frost"):
        (fills if status["frost"] in NEEDS else worse if status["frost"] in EXCESS else []).append("frost")
    if "flow" in status and marks.get("flow"):
        fills.append("flow")
    if "stars" in status:
        gain, cost = marks.get("star_gain", 0), marks.get("star_cost", 0)
        if status["stars"] == "short":
            (fills if gain > cost else worse if cost > gain else []).append("stars")
        elif status["stars"] == "over_supplied":
            (fills if cost > gain else worse if gain > cost else []).append("stars")
        elif cost > gain and (cost - gain) - tracks["stars"]["count"] > limits.get("star_deficit", 3):
            worse.append("stars")       # balanced now, short after this card
    if status.get("deck_size") in EXCESS and not fills and not earns_slot:
        worse.append("deck_size")
    return fills, worse


def offer_effects(state, offers) -> list:
    """What taking each offered card would do to the balance.

    ``offers`` are (action_id, card) pairs. ``adds_to_over_supplied`` is judged on the deck as it
    would be after the pick, so the card that tips a role over is marked, not only the ones after it.
    In the early phase the plan's first roles count as needed and never as over-supplied.
    ``fills_priority`` marks a card for the phase's most urgent role or track. A character's tracks
    are judged with the roles: a card can fill one (Weak while it is short) or worsen one (a Star
    cost the deck's Stars do not pay for, a card that kills Osty, any card that neither fills a need
    nor adds scaling once the deck is at its target size). A card the deck already holds (``owned_copies`` in
    its details, as card rewards and shops give it) carries ``further_copy``, and a copy beyond the second (beyond
    the first where the plan sets ``copy_limit`` 1, as the Ironclad's do) worsens whatever else it fills unless the card is one of the few with no downside (``_further_copy``). An Attack that only deals
    damage, offered past the deck's first attacks, carries ``plain_attack`` and worsens (``_late_plain_attack``).
    An offer that neither fills
    nor worsens anything (effect neutral) carries ``needs_purpose``.
    """
    if not state:
        return []
    limits = state["limits"]
    counts = {role: state["added"][role]["count"] for role in ROLES}
    early = state.get("phase") == EARLY
    priority = state.get("priority") or []
    top = set(state.get("early_lead") or priority) if early else set(priority[:1])
    out = []
    for action_id, card in offers:
        roles = card_roles(card)
        after = {role: counts[role] + (role in roles) for role in ROLES}
        after_status = _statuses(after, limits, state.get("starter_removed"))
        over = [r for r in roles if not (early and r in priority)
                and (after_status[r] == "over_supplied" if r in FRONT else counts[r] >= limits["scaling_full"])]
        fills = [r for r in roles if (early and r in priority) or state["status"][r] in NEEDS]
        unsought = [r for r, n in (limits.get("scaling_min") or {}).items() if n == 0]
        grows = any(r in SCALING and r not in unsought and counts[r] < limits["scaling_full"] for r in roles)
        blocked = (state.get("draw_blocked") or {}).get("by")
        track_fills, track_over = _track_effect(state, card_marks(card, bool(blocked)), bool(fills) or grows)
        fills, over = fills + track_fills, over + track_over
        plain = _late_plain_attack(state, card, fills)
        if plain:
            fills, over = [], over + ["plain_damage"]
        copy = _further_copy(state, card, bool(fills))
        copies = bool(copy and copy.pop("over_limit"))
        if copies:
            over = over + ["copies"]
        effect = ("worsens" if copies else "mixed" if fills and over else "improves" if fills else
                  "worsens" if over else "neutral")
        out.append({"action_id": action_id, "name": _field(card, "name"), "roles": list(roles) or ["other"],
                    "fills_short": fills, "fills_priority": bool(top.intersection(fills)),
                    "adds_to_over_supplied": over, **({"further_copy": copy} if copy else {}),
                    **({"plain_attack": plain} if plain else {}),
                    **({"draw_does_nothing": f"{blocked} is held: this card's draw does nothing"}
                       if blocked and _DRAWS.search(_text(card)) else {}),
                    **({"needs_purpose": True} if effect == "neutral" else {}), "effect": effect})
    return out


def _track_text(name, row) -> str:
    if name == "stars":
        return (f"Stars gained per pass {row['star_gain']} against Star costs held {row['star_cost']}: "
                f"{row['status'].replace('_', ' ')}")
    if name == "deck_size":
        if row["target"] is None:
            return f"deck size {row['count']}, no target in this act"
        return f"deck size {row['count']} against a target of {row['target']}: {row['status'].replace('_', ' ')}"
    label = {"weak": "Weak sources", "summon": "Summon cards", "osty": "cards that kill Osty", "frost": "Frost cards",
             "flow": "draw and energy cards"}[name]
    target = f" of {row['target']} wanted" if row.get("target") else ""
    return f"{label} {row['count']}{target}: {row['status'].replace('_', ' ')}"


def _removed_text(removed) -> str:
    gone = [f"{n} starter {'attack' if role == 'damage' else 'Block card'}{'s' if n > 1 else ''}"
            for role, n in (removed or {}).items() if n]
    return f" ({' and '.join(gone)} gone, taken off the added count of that role before it is rated)" if gone else ""


def summary_text(state) -> str:
    """One compact paragraph for a bounded text field: every role's count, cards and status."""
    if not state:
        return "The permanent deck is not observed: its balance is unknown."
    parts = []
    for role in ROLES:
        row = state["added"][role]
        cards = f" ({', '.join(row['cards'])})" if row["cards"] else ""
        parts.append(f"{role.replace('_', ' ')} {row['count']}{cards}: {state['status'][role].replace('_', ' ')}")
    other = state["added"]["other"]
    start = state["starter_cards"]
    limits = state["limits"]
    tracks = "; ".join(_track_text(name, row) for name, row in (state.get("tracks") or {}).items())
    # The verdict leads, so a bounded field that cuts the end loses detail and never the conclusion.
    blocked = state.get("draw_blocked")
    return ((f"{blocked['by']} is held: a card's own draw does nothing during your turn "
             f"({', '.join(blocked['cards_whose_draw_does_nothing']) or 'no card held draws'}). " if blocked else "")
            + f"Phase {state['phase']}: {state['phase_rule']}; take first: "
            f"{', '.join(state['priority']).replace('_', ' ') or 'nothing in particular'}. Missing or short: {', '.join(state['short']).replace('_', ' ') or 'none'}. Over-supplied or full: "
            f"{', '.join(state['over_supplied']).replace('_', ' ') or 'none'}. "
            + (f"This character's plan: {state['plan']}. Its tracks: {tracks}. " if tracks else "")
            + f"Lighter side: "
            f"{state['lighter_side'] or 'neither'}. Cards added beyond the starter, by rules over their text (a "
            f"card can hold two roles; relics and card quality are not weighed): {'; '.join(parts)}. Other added "
            f"cards (draw, energy, debuffs): {other['count']}. Starter cards still held: {start['damage']} attacks, "
            f"{start['block']} Block cards{_removed_text(state.get('starter_removed'))}. Deck size {state['deck_size']}, of which "
            f"{state['curses_and_statuses']} curses or statuses. Status rules: damage and Block are over-supplied "
            f"at {limits['front_min']} or more added cards and {limits['front_lead']} or more ahead of the other; a "
            f"scaling role is covered by one lasting source and full at {limits['scaling_full']}."
            + "".join(f" {role.replace('block', 'Block').capitalize()} is also over-supplied from {cap} added cards."
                      for role, cap in (limits.get("caps") or {}).items())
            + "".join(f" {role.replace('block', 'Block').capitalize()} is never over-supplied."
                      for role in limits.get("never_over") or ())
            + "".join(f" {role.replace('block', 'Block').capitalize()} is short below {n} added cards."
                      for role, n in (limits.get("front_floor") or {}).items())
            + "".join(f" {role.replace('_', ' ').replace('block', 'Block').capitalize()} "
                      + (f"is short below {n} sources." if n else "is not sought by this plan.")
                      for role, n in (limits.get("scaling_min") or {}).items() if n != 1))
