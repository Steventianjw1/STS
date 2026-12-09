# STS Agent

An LLM-driven agent for **Slay the Spire 2**, using the
[STS2MCP](https://github.com/Gennadiyev/STS2MCP) mod's localhost HTTP API.
The language model makes every out-of-combat choice (rewards, map, shops, rest
sites, events, Neow) and, optionally,
[CombatSolver](https://github.com/Torch1230/CombatSolver) plays whole fights.

The agent plays game build **v0.113.1** (also v0.113.0) by default, with
CombatSolver **1.0.2**. Build v0.114.0 is listed with CombatSolver 1.0.6 but has
not been run live; it reads v0.113.1's plans and guidance. All five characters
are supported at Ascension 0–10; development runs are single-player A10, played
as rotating win streaks across the characters.

`start.cmd` (or `./start`) opens the [interface](docs/INTERFACE.md): one window
holding the game, a control bar, a combat log, the map plan, the current step
with an availability bar, and the model's thinking.

Python supplies allowlisted facts and supported candidates, validates the
model's choice against a fresh state, sends the action once, observes
resolution, and records the result. The default policy is `llm` and the default
provider is DeepSeek; Claude (Anthropic) is also supported. `--policy baseline`
explicitly selects a combat-only heuristic; it is never a fallback for an LLM
failure.

## Current capabilities

- Combat through CombatSolver (`[autobattle] enabled = true`), with potion
  prices set per fight by the agent; or by the model, card by card, with it off.
- Rewards, maps, events, rest sites, shops, card grids, relic choices, treasure,
  and new-run setup through Neow.
- Card judgement from the best players' tier lists and strategies (NaveGreed,
  Opem, narrated A10 runs) per character (`strategic/v0113/`), with deck-balance
  counts per role, duplicate and late plain-attack warnings, and a named-purpose
  rule for cards that fill nothing.
- A maintained standing plan (deck needs, what to avoid, removal and upgrade
  targets, boss preparation) rewritten together with map decisions.
- A whole shop visit decided in one reply, including the card removal's target;
  a Smith decided together with its card; a campfire's option decided on the
  way there.
- Spire Codex reference evidence: game catalogs, boss-fight statistics, route
  HP-risk projections, elite and boss readiness, ancient offers. No pick, buy,
  take or upgrade rates are read.
- Full permanent-deck facts, pile contents in combat, native damage/block
  previews, and static enemy move forecasts (patched mod).
- JSONL traces, offline validation of recorded decisions, run memory restored
  across sessions, and the game's own run record to tell a won run from a lost one.
- A local interface to watch, pause, step, stop, and start runs, and a command
  to start your own installed game beside the agent's.

`bundle_select`, `crystal_sphere`, menus, and unrecognized popups remain
unsupported. The fake merchant event ("The Merchant???") is handled as an event
with a note that its relics are imitations. Run `sts-agent capabilities` for the
source-derived table.

Support is not a claim of verified play strength. See
[compatibility](docs/COMPATIBILITY.md) and
[validation records](docs/LOCAL_VALIDATION.md) for evidence and its limits;
some of those documents still describe the older Spire Mentor setup.

## Install

Python 3.11+ is required. The core uses the standard library; each provider
needs its optional SDK extra.

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[deepseek]"
Copy-Item sts_agent.example.toml sts_agent.toml
Copy-Item .env.example .env
```

On Linux/macOS:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[deepseek]'
cp sts_agent.example.toml sts_agent.toml
cp .env.example .env
```

A portable Windows environment may instead have `.venv\python.exe`; use the path
that exists locally. For Claude install `.[llm]`; `.[dev]` adds pytest. Tests
and fixtures are local and Git-ignored, so a clean clone need not contain them.

## Configure the provider

Fill in the ignored `.env` locally:

```dotenv
DEEPSEEK_API_KEY=<your key>
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=<model available on your account>
```

For Claude, put a Claude Console key in `.env` as `ANTHROPIC_API_KEY` and set:

```toml
[llm]
provider = "anthropic"               # or "claude"
anthropic_model = "claude-opus-5-5"
anthropic_effort = "medium"          # low, medium, high, xhigh, or max
```

The interface's model selector writes the provider choice to `[llm].provider`;
`--provider` overrides it for one launch. DeepSeek reasoning effort defaults to
`medium` (served as `high`); `deepseek_strategy_reasoning_effort` sets the
planner's own effort. Streamed calls that go quiet are ended by
`stream_idle_timeout_s` and the first-token timeouts and then asked again.

Precedence is code defaults < TOML < command-line flags. Existing environment
variables take precedence over `.env`. Credentials belong outside TOML;
key-like fields are rejected. No call or token budget applies unless one is set
under `[llm]` (`max_calls_per_run`, `max_input_tokens_per_run`,
`max_output_tokens_per_run`); token prices there only add a cost estimate.

`sts-agent doctor` checks provider setup, connectivity and the mod without a
model call.

## Game, mod and CombatSolver

Steam no longer serves v0.113.1, so the agent plays a frozen copy saved under
`pinned_game_dir` (default `data/game/<build>`). `./start run --pin-only` saves
the copy and checks its mod; `./start` launches it when no game is running.
Declare the build with `game_build` in TOML when it is not the default.

The copy's `mods` folder needs:

- `STS2_MCP.dll` built from the pinned STS2MCP source
  (`55e064850a68f3b4cde7e5fd525bf9b2dec4e885`) after applying this repository's
  extension, which adds the permanent deck, native previews, enemy move history,
  the ancient-screen map, deterministic run setup, the CombatSolver bridge, and
  the v0.113 merchant changes:

  ```powershell
  git clone https://github.com/Gennadiyev/STS2MCP.git .venv/mod-build/STS2MCP
  git -C .venv/mod-build/STS2MCP checkout 55e064850a68f3b4cde7e5fd525bf9b2dec4e885
  python tools/patch_mod_preview.py .venv/mod-build/STS2MCP
  dotnet build .venv/mod-build/STS2MCP/STS2_MCP.csproj `
    '-p:STS2GameDir=<path to the v0.113.1 game copy>' `
    -o .venv/mod-build/out-preview
  ```

  Copy the built `STS2_MCP.dll` and upstream `mod_manifest.json` (renamed
  `STS2_MCP.json`) into the copy's `mods` folder. See
  [the extension guide](docs/COMBAT_VISIBILITY.md).
- For delegated fights: the CombatSolver release for the build (1.0.2 for
  v0.113.1, 1.0.6 for v0.114.0) and RitsuLib (0.6.11+ for 1.0.2, 0.6.16 for 1.0.6).

Optional data: `python tools/fetch_monster_data.py` writes the v0.107.1 enemy
move reference to `data/monster_reference/monsters.json`; without it later enemy
turns stay unknown. Spire Codex is read by default; an optional
`SPIRE_CODEX_API_KEY` belongs in `.env`.

## Autobattle with CombatSolver

```toml
[autobattle]
enabled = true
solve_seconds = 30        # cut to what the release accepts (15 on 1.0.2)
hold_potion_hp = 40       # last act, near its boss: keep potions for the bosses
last_pair_potion_hp = 8   # first of the last act's two bosses
act_boss_potion_hp = 0    # 0 keeps the solver's own potion prices
```

The agent switches CombatSolver on for each fight and hands it a policy
(`src/sts_agent/game/combat_solver.py`). It also answers two prompts CombatSolver
1.0.2 leaves open: replacing cards at a fight's opening, and a relic's
turn-start "Choose a card to Exhaust." (Toasty Mittens). The session stops with
`autobattle_failed` when CombatSolver stops playing a fight after three
restarts; there is no LLM combat fallback. On v0.113.1 its overlay shows and the
session's settings are saved in that game's CombatSolver settings file.

## Interface

`start.cmd`, `./start`, or `sts-agent ui` opens one window with the game inside
it and the panels around it. When no game is running, the pinned copy is
launched inside it; a game already open is adopted. The window host is the
small frame program kept at `<pinned_game_dir>/frame_host/SpireMentorFrame.exe`;
without it, or with `[ui].single_window = false`, separate panel windows are
tiled around the game. `start run ...` opens the same window and begins a new
run; add `--console` to play without the interface. `start game` starts your own
installed Steam game beside the agent's, with its own data folder. See
[the interface guide](docs/INTERFACE.md).

## Commands

Global options (`--config`, `--base-url`, `--policy`, `--model`, `--provider`)
precede the command. The mod normally listens at `http://127.0.0.1:15526`.

| Command | Behavior |
| --- | --- |
| `sts-agent doctor` | Check config, provider setup, connectivity, mod build, and current screen; no model call. |
| `sts-agent observe [--json] [--save F] [--save-raw F]` | Read state; optionally save normalized/raw data. |
| `sts-agent observe --save-frame traces/frame.json` | Save a decision frame with its evidence; no model call. |
| `sts-agent observe --preview-decision` | Ask the configured model for a choice; billable, no gameplay POST. |
| `sts-agent decide-frame traces/frame.json [--scripted-reply TEXT]` | Decide from a saved frame; never executes. |
| `sts-agent step` | Make and execute one gameplay decision. |
| `sts-agent play-combat` | Continue until the current combat ends or a stop condition occurs. |
| `sts-agent play-run` | Continue an already-started run across supported screens. |
| `sts-agent start-run [--character C] [--ascension N] [--console] [--pin-only]` | Replace the current run: open the interface, launch the pinned copy if needed, set up a new run through Neow, then play it. |
| `sts-agent ui [--no-launch] [--no-browser] [--port N] [--game-fraction F]` | Open the interface. Sends nothing to the game until a run is started. |
| `sts-agent own-game` | Start your own installed game beside the agent's copy. |
| `sts-agent sync-history --character IRONCLAD --ascension 10` | Fill the local Spire Codex run corpus behind the route model; no game or model calls. |
| `sts-agent replay traces/SESSION_ID [-v]` | Validate recorded LLM decisions or rerun baseline choices offline. |
| `sts-agent capabilities` | Print supported actions, assumptions, and unsupported screens. |

`play-combat`, `play-run`, and `start-run` accept `--max-actions` and
`--max-no-progress-s`; gameplay commands also accept `--trace-dir` and
`--no-raw`. No action or elapsed-time limit applies unless one is given.

## Decision flow and memory

```text
observe and settle -> refresh strategy when needed -> attach advisory evidence
 -> build frame -> model selects one action ID -> validate JSON
 -> re-read and check fingerprint + binding -> POST once
 -> observe screen-specific resolution -> record outcome -> repeat
```

A screen with exactly one way forward is sent without a model call and recorded
as an `automatic_decision`. Some replies carry the follow-up choices of the same
decision so they need no second call: `rest_option` when travelling to a
campfire, `smith_card` with Smith, and `shop_plan` with `remove_card` at a shop.
A shop plan runs its purchases in order with state checks between them, the
removal last, and leaves; changed stock or gold, or a merchant refill the gold
can pay for, shows the shop again. With Lord's Parasol the agent first waits for
the stock to be handed over.

Invalid output is corrected and transient provider failures are retried, without
limit unless `[llm].corrective_retries` or `[llm].provider_retries` is set. An
ambiguous gameplay request is inspected and never resent. Rejected candidates
are withheld for that exact state.

The strategic assessment and standing plan persist for the session and are shown
on every decision; on maps the same reply that picks the next room can rewrite
the plan (`plan_with_map_decision`). With a compendium run ID, the route plan,
fight outcomes, map memory and the open encounter's history are saved under
`traces/run_state/` and restored by a later session of the same run. There is
no cross-run learning.

## Stops and exit codes

| Stop reason | Meaning |
| --- | --- |
| `step_done`, `combat_ended` | Expected bounded completion. |
| `run_won` | The game's own run record says the run was won. |
| `player_defeated` | The run was lost. |
| `run_over_unconfirmed` | Game over without a readable run record. |
| `unsupported_decision_screen` | No supported adapter; nothing is chosen for that screen. |
| `model_failed`, `model_budget_exhausted`, `invalid_model_output` | No valid model choice; nothing sent for it. |
| `decision_input_too_large` | Essential facts/candidates exceed a configured `max_input_bytes`. |
| `no_actions_on_actionable_screen` | A ready screen has no supported candidates. |
| `adapter_index_mismatch` | A purchase changed a different shop entry than expected. |
| `unresolved_action`, `ambiguous_outcome_unresolved` | Outcome not confirmed; the request is never resent. |
| `repeated_rejections`, `ready_timeout`, `no_progress`, `max_actions`, `game_unavailable`, `interrupted` | Execution or configured bounds stopped the session. `interrupted` is also the interface's **Stop**. |
| `not_in_combat` | `play-combat` was started outside a fight. |
| `autobattle_failed` | The CombatSolver bridge was unavailable, CombatSolver stopped playing a fight, or a prompt it left could not be answered. |

Exit `0` means expected completion (`step_done`/`combat_ended` for step,
`combat_ended` for play-combat, `run_won` or `run_over_unconfirmed` for play-run
and start-run). Other session stops return `1`; setup/connectivity errors
generally return `2`; a cancelled `start-run` prompt returns `130`. `ui`, and
`start-run` without `--console`, return `0` when the window is closed.

## Project map and references

| Location | Responsibility |
| --- | --- |
| `src/sts_agent/cli.py`, `config.py`, `env.py` | Commands, configuration and `.env` loading. |
| `src/sts_agent/game/` | Mod client, observation, builds, pinned game copy, run setup, run record, CombatSolver bridge and policy. |
| `src/sts_agent/decision/` | Screens, frames, prompts, choice validation, what-if tools, and run coordination. |
| `src/sts_agent/strategic/` | Strategic planner; `v0113/` holds each character's plan and guidance. |
| `src/sts_agent/evidence/` | Card grades and strength, deck balance, boss demands, elite readiness, route risk, Spire Codex data, upgrades, potions. |
| `src/sts_agent/llm/` | DeepSeek and Anthropic transport, streaming guards and shared budgets. |
| `src/sts_agent/session/` | Traces, replay, and session hooks. |
| `src/sts_agent/ui/` | Interface server, single window and panels, combat log. |
| `src/sts_agent/baseline/` | Explicit combat-only baseline comparison. |
| `mod/`, `tools/` | Additive mod extension (previews, deck, run setup, compatibility, CombatSolver bridge), patcher, and reference downloader. |

- [Interface](docs/INTERFACE.md)
- [Decision engine](docs/LLM_DECISION_ENGINE.md)
- [Strategic planner contracts](docs/STRATEGIC_PLANNER.md)
- [Expert evidence and route advice](docs/EXPERT_STATS.md)
- [Combat visibility and mod setup](docs/COMBAT_VISIBILITY.md)
- [Compatibility and screen coverage](docs/COMPATIBILITY.md)
- [Trace format and replay](docs/TRACE_FORMAT.md)
- [Validation records](docs/LOCAL_VALIDATION.md)
