//! One fight, played by CombatSolver's own Rust kernel.
//!
//! Reads a fight start as JSON on standard input (who fights, with which deck, relics, potions and health,
//! against which monsters), builds that fight in the kernel's own simulator, and asks the kernel's host entry
//! (`solve_in_combat_host_v1`, the one the CombatSolver mod calls) for its plan. The answer on standard
//! output is that entry's own response, which carries the plan and the state it ends in, with the opening
//! hand added. Nothing here decides anything about the fight, with one exception: a fight that opens on picking
//! one card of a few (Knowledge Demon's Dominion) is searched once per card and the pick that ends best is the
//! one answered, named in `openingChoice`. `--version` prints the rules the kernel models.
use std::borrow::Cow;
use std::io::Read;
use std::sync::Arc;
use std::sync::atomic::AtomicBool;

use serde::Deserialize;
use serde_json::{Value, json};
use smallvec::SmallVec;
use sts2_combat_rs::host_wire::solve_in_combat_host_v1_json;
use sts2_content::Sts2Content;
use sts2_kernel::commands::card::upgrade_unchecked_not_ending;
use sts2_kernel::continuation::ChoiceRequest;
use sts2_kernel::{
    ArrowSlotInst, BattleState, CardExtension, CardHandle, CardInst, CardTempFlags, CombatEngine,
    ContentDispatcher, CreatureHandle, CreatureInst, EnchantmentInst, KernelError, MonsterInst, OptCardHandle, OptI16,
    PlayerCounters, PlayerInst, RelicInst, RootStaticContext, SemanticHistory, StepOutcome, export_live_state,
};
use sts2_types::{
    ArrowStatus, CARD_POOL_COLORLESS, CARD_POOL_CURSE, CardId, CardKeywords, CharacterId, CombatSide, DominionId,
    EnchantmentId, EnchantmentStatus, GameMode, MonsterId, PileType, PlayerRngSet, PlayerTurnPhase, PotionId,
    GAME_VERSION, RelicId, Rng, RoomType, RunRngSet, TAROT_CARDS, character_card_pool,
};

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Fight {
    seed: String,
    character: String,
    ascension: u8,
    game_mode: String,
    dominion: Option<String>,
    encounter: String,
    room: String,
    act: i32,
    floor: i32,
    map_col: i32,
    map_row: i32,
    hp: i32,
    max_hp: i32,
    gold: i32,
    deck: Vec<Card>,
    relics: Vec<String>,
    potions: Vec<Option<String>>,
    #[serde(default)]
    potion_pool: Vec<String>,
    enemies: Vec<Enemy>,
    policy: Value,
    budget_ms: i32,
    threads: i32,
    #[serde(default)]
    prior_hp_lost: i32,
    #[serde(default)]
    non_final_act3_boss: bool,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Card {
    id: String,
    #[serde(default)]
    upgrades: i32,
    enchantment: Option<String>,
    #[serde(default)]
    enchantment_amount: i32,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Enemy {
    id: String,
    hp: i32,
    max_hp: i32,
}

/// What the kernel has no model of: the caller plays such a fight another way.
struct Missing(&'static str, String);

const SLOTS: [&str; 8] = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth"];

fn build(fight: &Fight, content: &Sts2Content) -> Result<BattleState, Missing> {
    let character = CharacterId::from_model_id_str(&fight.character)
        .ok_or_else(|| Missing("Character", fight.character.clone()))?;
    let run_rngs = RunRngSet::from_string_seed(&fight.seed);
    let player_rngs = PlayerRngSet::from_seed(run_rngs.seed);
    let me = CreatureHandle(1);

    let mut cards = Vec::new();
    let mut card_extensions = Vec::new();
    let mut deck = Vec::new();
    for (index, card) in fight.deck.iter().enumerate() {
        let id = CardId::from_model_id_str(&card.id).ok_or_else(|| Missing("Card", card.id.clone()))?;
        let meta = content.card_meta(id).map_err(|_| Missing("Card", card.id.clone()))?;
        let handle = CardHandle((index + 1) as u32);
        let mut ext_index = None;
        if let Some(name) = &card.enchantment {
            let enchantment =
                EnchantmentId::from_model_id_str(name).ok_or_else(|| Missing("Enchantment", name.clone()))?;
            ext_index = Some(card_extensions.len() as u32);
            card_extensions.push(CardExtension {
                enchantment: Some(EnchantmentInst {
                    id: enchantment,
                    amount: card.enchantment_amount,
                    status: EnchantmentStatus::Normal,
                    private_fields: Default::default(),
                }),
                ..Default::default()
            });
        }
        deck.push(handle);
        cards.push(CardInst {
            handle,
            id,
            upgrade_level: 0,
            canonical_base_energy_cost: meta.canonical_energy_cost as i16,
            base_energy_cost: meta.canonical_energy_cost as i16,
            captured_energy_x_value: 0,
            base_replay_count: 0,
            floor_added_to_deck: OptI16::some(1),
            deck_card_handle: OptCardHandle::some(handle),
            clone_of_handle: OptCardHandle::NONE,
            temp_star_cost_override_this_turn: OptI16::NONE,
            temp_cost_override_this_turn: OptI16::NONE,
            temp_cost_override_this_turn_or_until_played: OptI16::NONE,
            temp_cost_override_this_combat: OptI16::NONE,
            local_keywords: meta.base_keywords,
            keywords_added_from_outside: CardKeywords::empty(),
            keywords_removed_from_outside: CardKeywords::empty(),
            temp_flags: CardTempFlags::empty(),
            affliction: None,
            ext_index,
            pile: PileType::Deck,
            removed_from_state: false,
            transform_into_after_play: None,
        });
    }

    let mut creatures = vec![CreatureInst {
        handle: me,
        combat_id: Some(0),
        side: CombatSide::Player,
        slot_name: None,
        is_player: true,
        pet_owner_player_index: None,
        monster_id: None,
        current_hp: fight.hp,
        max_hp: fight.max_hp,
        block: 0,
        cumulative_hp_lost: 0,
        is_detached: false,
        monster: None,
        has_minion_power: false,
        powers: Vec::new(),
    }];
    let mut enemy_handles = Vec::new();
    let mut encounter_slots = Vec::new();
    let (col, row, act) = (fight.map_col as i64, fight.map_row as i64, (fight.act - 1) as i64);
    for (index, enemy) in fight.enemies.iter().enumerate() {
        let id = MonsterId::from_model_id_str(&enemy.id).ok_or_else(|| Missing("Monster", enemy.id.clone()))?;
        let handle = CreatureHandle((index + 2) as u32);
        let slot = SLOTS.get(index).copied().ok_or_else(|| Missing("Monster", "more than eight".to_owned()))?;
        let combat_id = (index + 1) as u32;
        enemy_handles.push(handle);
        encounter_slots.push(slot.to_owned());
        creatures.push(CreatureInst {
            handle,
            combat_id: Some(combat_id),
            side: CombatSide::Enemy,
            slot_name: Some(Cow::Borrowed(slot)),
            is_player: false,
            pet_owner_player_index: None,
            monster_id: Some(id),
            current_hp: enemy.hp,
            max_hp: enemy.max_hp,
            block: 0,
            cumulative_hp_lost: 0,
            is_detached: false,
            monster: Some(Box::new(MonsterInst {
                monster_id: id,
                // the kernel's own seed for a monster it creates itself
                rng: Rng::from_seed(
                    (run_rngs.seed as i64).wrapping_add(col + row + act).wrapping_add(combat_id as i64) as u64,
                ),
                is_performing_move: false,
                spawned_this_turn: false,
                current_state_id: Cow::Borrowed(""),
                next_move_id: None,
                next_move_can_transition_away: true,
                performed_first_move: false,
                state_log_ids: Vec::new(),
                transient_move_follow_up_state_id: None,
                setup_fields: Default::default(),
                private_fields: Default::default(),
            })),
            has_minion_power: false,
            powers: Vec::new(),
        });
    }

    let mut potion_slots: SmallVec<[Option<PotionId>; 5]> = SmallVec::new();
    for potion in &fight.potions {
        potion_slots.push(match potion {
            Some(name) => {
                Some(PotionId::from_model_id_str(name).ok_or_else(|| Missing("Potion", name.clone()))?)
            }
            None => None,
        });
    }
    let mut relics = Vec::new();
    for name in &fight.relics {
        relics.push(RelicInst {
            id: RelicId::from_model_id_str(name).ok_or_else(|| Missing("Relic", name.clone()))?,
            is_wax: false,
            is_melted: false,
            stack_count: 1,
            floor_added_to_deck: None,
            private_fields: Default::default(),
        });
    }
    let dominion_id = match fight.dominion.as_deref() {
        Some(name) if !name.is_empty() => {
            Some(DominionId::from_model_id_str(name).ok_or_else(|| Missing("Dominion", name.to_owned()))?)
        }
        _ => None,
    };
    let room_type = match fight.room.as_str() {
        "Elite" => RoomType::Elite,
        "Boss" => RoomType::Boss,
        _ => RoomType::Monster,
    };
    let game_mode = if fight.game_mode == "Dread" { GameMode::Dread } else { GameMode::Standard };

    let player = PlayerInst {
        creature_handle: me,
        current_hp: fight.hp,
        max_hp: fight.max_hp,
        block: 0,
        cumulative_hp_lost: 0,
        gold: fight.gold,
        max_energy: character.max_energy(),
        base_orb_slot_count: character.base_orb_slot_count(),
        is_active_for_hooks: true,
        can_use_or_remove_potions: true,
        energy: 0,
        stars: 0,
        phase: PlayerTurnPhase::None,
        turn_number: 1,
        counters: PlayerCounters::default(),
        hand: Vec::new(),
        draw: Vec::new(),
        discard: Vec::new(),
        exhaust: Vec::new(),
        play: Vec::new(),
        deck: deck.clone(),
        potion_slots,
        combat_generated_potion_mask: 0,
        orb_capacity: character.base_orb_slot_count(),
        orbs: Vec::new(),
        arrows: (0..character.base_arrow_slot_count())
            .map(|_| ArrowSlotInst { status: ArrowStatus::Retrieved })
            .collect(),
        relics,
        card_or_potion_effect_depth: 0,
    };

    let enemies = fight.enemies.len();
    let mut state = BattleState {
        static_ctx: Arc::new(RootStaticContext {
            encounter_id: fight.encounter.clone(),
            encounter_is_weak: fight.encounter.ends_with("_WEAK"),
            room_type,
            encounter_slots,
            game_mode,
            ascension: fight.ascension,
            character_id: character,
            dominion_id,
            run_model_ids: Vec::new(),
            card_generation_pools: character_card_pool(character).to_vec(),
            colorless_card_pool: CARD_POOL_COLORLESS.to_vec(),
            curse_card_pool: CARD_POOL_CURSE.to_vec(),
            other_character_card_pool: Vec::new(),
            tarot_card_pool: TAROT_CARDS.to_vec(),
            potion_generation_pool: fight
                .potion_pool
                .iter()
                .filter_map(|name| PotionId::from_model_id_str(name))
                .filter(|&id| content.potion_meta(id).is_ok())
                .collect(),
            transformation_pools: Vec::new(),
            map_col: fight.map_col,
            map_row: fight.map_row,
            act_index: fight.act - 1,
            total_floor: fight.floor,
            ..Default::default()
        }),
        current_side: CombatSide::Player,
        round_number: 1,
        is_in_progress: false,
        is_starting: false,
        won: false,
        is_player_extra_turn: false,
        gold_was_stolen: false,
        battleworn_dummy_timed_out: false,
        end_player_turn_requested: false,
        card_action_boundary_depth: 0,
        next_creature_id: (enemies + 1) as u32,
        initial_encounter_monster_count: enemies,
        next_card_handle: (cards.len() + 1) as u32,
        next_creature_handle: (enemies + 2) as u32,
        next_power_handle: 1,
        next_attack_id: 1,
        run_rngs,
        player_rngs,
        player,
        cards,
        card_extensions,
        creatures,
        power_extensions: Vec::new(),
        ally_handles: vec![me],
        enemy_handles: enemy_handles.clone(),
        escaped_handles: SmallVec::new(),
        removed_handles: SmallVec::new(),
        spawned_enemy_handles: SmallVec::from_slice(&enemy_handles),
        pet_handles: SmallVec::new(),
        attacking_creatures: SmallVec::new(),
        deferred_death_cleanup: SmallVec::new(),
        damage_history: Vec::new(),
        semantic_history: SemanticHistory::default(),
        pending: None,
        vakuu_auto_select_depth: 0,
        hook_cache: Default::default(),
        deck_dirty: Default::default(),
        relic_dirty_mask: Default::default(),
        handle_layout: Default::default(),
        card_meta_dirty: Default::default(),
        extra_clutter_hint: Default::default(),
        eot_card_cleanup_dirty: Default::default(),
    };

    for (handle, card) in deck.iter().zip(&fight.deck) {
        for _ in 0..card.upgrades {
            upgrade_unchecked_not_ending(&mut state, content, *handle)
                .map_err(|error| Missing("Card", format!("{} (upgrade: {error})", card.id)))?;
        }
    }
    Ok(state)
}

fn play(fight: &Fight) -> Value {
    let content = Sts2Content;
    let mut state = match build(fight, &content) {
        Ok(state) => state,
        Err(Missing(kind, id)) => return json!({"status": "unsupported", "kind": kind, "id": id}),
    };
    let step = CombatEngine::start_combat(&mut state, &content);
    open(fight, &content, state, step, 0, &mut Vec::new())
}

/// The picks tried for a choice the fight opens on: every card of a pick of exactly one (Knowledge Demon's
/// Dominion: Sloth or Amnesia), and for a pick of any number (Gambling Chip: discard any number of cards, then
/// draw that many) none and each card alone. A choice with neither shape is not tried.
fn picks(request: &ChoiceRequest) -> Option<Vec<Vec<usize>>> {
    let n = request.candidates.len();
    if request.min_count == 1 && request.max_count == 1 && !request.can_skip && (1..=4).contains(&n) {
        return Some((0..n).map(|index| vec![index]).collect());
    }
    if request.min_count == 0 && request.max_count >= 1 && n <= 12 {
        return Some(std::iter::once(Vec::new()).chain((0..n).map(|index| vec![index])).collect());
    }
    None
}

/// A fight that opens on a choice is searched once per pick (``picks``), and the pick whose plan ends best is
/// the one played. A pick that opens another choice (Knowledge Demon's Dominion, then Gambling Chip) is opened
/// the same way, one level deeper. ``path`` names the picks made so far.
fn open(
    fight: &Fight,
    content: &Sts2Content,
    state: BattleState,
    step: Result<StepOutcome, KernelError>,
    depth: usize,
    path: &mut Vec<Value>,
) -> Value {
    let request = match step {
        Ok(StepOutcome::Completed) => {
            let mut out = solve(fight, &state);
            if !path.is_empty() {
                // The pick of the first choice keeps its own name (as before); every pick is listed in order.
                out["openingChoice"] = path[0]["pick"].clone();
                out["openingPicks"] = json!(path);
            }
            return out;
        }
        Ok(StepOutcome::NeedsChoice(request)) => request,
        Ok(_) => return json!({"status": "unsupported", "kind": "Start", "id": "the fight opens on a choice"}),
        Err(error) => return json!({"status": "unsupported", "kind": "Start", "id": error.to_string()}),
    };
    let Some(options) = picks(&request).filter(|_| depth < 2) else {
        return json!({"status": "unsupported", "kind": "Start",
                      "id": format!("the fight opens on a choice ({}, {} to {} of {})", request.source_id,
                                    request.min_count, request.max_count, request.candidates.len())});
    };
    let name = |handle| state.card(handle).map(|card| card.id.model_id_str().to_owned()).unwrap_or_default();
    let mut best: Option<(i64, Value)> = None;
    let mut tried = Vec::new();
    for indices in options {
        let cards: Vec<String> = indices.iter().map(|&index| name(request.candidates[index])).collect();
        let pick = if request.max_count == 1 && request.min_count == 1 {
            json!(cards.first().cloned().unwrap_or_default())
        } else {
            json!(cards)
        };
        let mut branch = state.clone();
        let next = CombatEngine::resume_choice(&mut branch, content, &indices);
        path.push(json!({"source": request.source_id.to_string(), "pick": pick.clone()}));
        let out = open(fight, content, branch, next, depth + 1, path);
        path.pop();
        let score = ending(&out);
        tried.push(json!({"source": request.source_id.to_string(), "choice": pick, "score": score}));
        if best.as_ref().is_none_or(|(held, _)| score > *held) {
            best = Some((score, out));
        }
    }
    match best {
        Some((_, mut out)) => {
            if depth == 0 {
                out["openingChoices"] = json!(tried);
            }
            out
        }
        None => json!({"status": "unsupported", "kind": "Start", "id": "the fight opens on a choice of nothing"}),
    }
}

/// How a searched fight ends, for comparing the picks of an opening choice: the health it is won with
/// (after a relic's heal), -1 for a fight lost, -2 for a plan that does not reach the fight's end or no plan.
fn ending(out: &Value) -> i64 {
    let answer = &out["answer"];
    let end = &answer["result"]["terminal"];
    if out["status"] != "solved" || answer["outcome"] != "Succeeded" || !end.is_object() {
        return -2;
    }
    if end["playerDead"].as_bool().unwrap_or(false) {
        return -1;
    }
    if end["combatEndedTurn"].is_null() && !end["allEnemiesDead"].as_bool().unwrap_or(false) {
        return -2;
    }
    end["playerHp"].as_i64().unwrap_or(0) + end["postCombatRelicHeal"].as_i64().unwrap_or(0)
}

/// The kernel's plan for a fight whose first turn is open.
fn solve(fight: &Fight, state: &BattleState) -> Value {
    let live = match export_live_state(state) {
        Ok(live) => live,
        Err(error) => return json!({"status": "unsupported", "kind": "State", "id": error.to_string()}),
    };
    let hand: Vec<String> = state
        .player
        .hand
        .iter()
        .filter_map(|&handle| state.card(handle))
        .map(|card| card.id.model_id_str().to_owned())
        .collect();
    let request = json!({
        "abiVersion": 1,
        "requestId": format!("{}:{}", fight.seed, fight.encounter),
        "liveState": live,
        "characterId": fight.character,
        "ascension": fight.ascension,
        "gameMode": fight.game_mode,
        "dominionId": fight.dominion,
        "runModelIds": [],
        "encounterIsWeak": fight.encounter.ends_with("_WEAK"),
        "initialEncounterMonsterCount": fight.enemies.len(),
        "totalFloor": fight.floor,
        "actIndex": fight.act - 1,
        "mapCol": fight.map_col,
        "mapRow": fight.map_row,
        "priorBattleHpLost": fight.prior_hp_lost,
        "searchBudgetMilliseconds": fight.budget_ms,
        "overallTimeoutMilliseconds": 0,
        "maxDegreeOfParallelism": fight.threads,
        "policy": fight.policy,
        "isNonFinalAct3Boss": fight.non_final_act3_boss,
    });
    let cancel = AtomicBool::new(false);
    let answer = solve_in_combat_host_v1_json(request.to_string().as_bytes(), &cancel, None);
    json!({"status": "solved", "openingHand": hand, "answer": answer})
}

fn main() {
    if std::env::args().nth(1).as_deref() == Some("--version") {
        println!("{}", json!({"kernelRules": GAME_VERSION, "abiVersion": sts2_combat_rs::ABI_VERSION}));
        return;
    }
    let mut text = String::new();
    std::io::stdin().read_to_string(&mut text).expect("a fight on standard input");
    let out = match serde_json::from_str::<Fight>(&text) {
        Ok(fight) => std::panic::catch_unwind(|| play(&fight))
            .unwrap_or_else(|_| json!({"status": "unsupported", "kind": "Kernel", "id": "the kernel stopped"})),
        Err(error) => json!({"status": "error", "error": format!("not a fight: {error}")}),
    };
    println!("{out}");
}
