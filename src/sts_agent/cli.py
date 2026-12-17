"""Command-line interface.

    sts-agent doctor          check config, connectivity, versions, LLM setup (no model calls)
    sts-agent observe         print the current state (read-only, no model calls)
                              --save-frame F: save a decision frame; --preview-decision: ask the
                              configured model what it WOULD do (billable; never executes)
    sts-agent step            execute exactly ONE decision on the current screen and record it
    sts-agent play-combat     act until the current fight ends or a stop condition triggers
    sts-agent play-run        continue an already-started run across supported screens (LLM only)
    sts-agent start-run       prompt for character/ascension, replace the old run, then play from Neow;
                              opens the interface and plays in it (--console: no interface);
                              --dread starts a Dread run, --streak a rotating win streak
    sts-agent ui              open the interface: the game and the panels in one window, runs started from it
    sts-agent decide-frame F  choose from a saved decision frame offline (never executes)
    sts-agent replay PATH     baseline: re-run the policy; LLM: validate recorded decisions (no model call)
    sts-agent capabilities    print the screen capability table

The gameplay policy defaults to "llm". "baseline" is an explicit comparison mode
(--policy baseline or policy = "baseline"); it is never used as a fallback.
Nothing is sent to the game unless you run step, play-combat, play-run or start-run, or start a
run from the interface.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path

from . import AGENT_VERSION, STS2MCP_SOURCE_DESCRIBE
from .game.client import GameClient, GameClientError, parse_mod_version
from .config import DEFAULT_CONFIG_FILE, load_config
from .evidence import enemy_patterns
from .game import builds, game_pin, modes
from .decision.coordinator import LLM_PROVENANCE_LIVE, LLM_PROVENANCE_SCRIPTED, RunCoordinator
from .decision.models import DecisionFrame
from .decision.offline import ScriptedTextModel
from .decision.policy import LLMDecisionPolicy, model_identity
from .game import combat_solver
from .game.autobattle import CombatSolverAutobattle
from .decision.prompts import DEFAULT_OBJECTIVE, SOLVER_PILOT, decision_prompt_version
from .decision.screens import CAPABILITIES, MOD_REVISION, build_view, capability_table
from .game.observation import normalize, summarize
from .baseline.policy import BaselinePolicy
from .llm import API_KEY_ENV, AnthropicTextModel, ProviderConfigError, UsageBudget
from .llm.deepseek import DeepSeekTextModel, normalize_effort
from .env import load_env
from .evidence.expert_stats import ExpertDecisionStats, StatsUnavailable
from .session.replay import decide_from_observation_file, replay_trace
from .baseline.runner import Runner
from .strategic import StrategicPlanner
from .game.startup import RunStartup, StartupError, ascension_level, character_id, prompt_settings
from .session.trace import LLM_TRACE_FORMAT_VERSION, TraceRecorder, new_session_id

# What this adapter has actually been checked against.
SOURCE_VERIFIED_MOD = ("0.4.0 + commits through 55e0648 (STS2 v0.107 compatibility fix), with this repository's "
                       "patch for the v0.111 lobby members (tools/patch_mod_preview.py)")


PROVIDERS = {"deepseek": DeepSeekTextModel, "anthropic": AnthropicTextModel}
PROVIDER_LABELS = {"deepseek": "DeepSeek", "anthropic": "Claude"}


def provider_id(name) -> str:
    """The provider a configured or typed name means; "claude" is the Anthropic one."""
    key = str(name or "").strip().lower()
    return "anthropic" if key == "claude" else key


def default_model(cfg, provider: str) -> str | None:
    """The model a provider calls when none is named for it."""
    if provider == "deepseek":
        return os.environ.get("DEEPSEEK_MODEL") or None
    return (cfg.llm.anthropic_model or None) if provider == "anthropic" else None


def provider_effort(cfg, provider: str) -> str | None:
    return cfg.llm.anthropic_effort if provider == "anthropic" else cfg.llm.deepseek_reasoning_effort


def _env_path(args) -> Path:
    return Path(args.config).resolve().parent / ".env" if args.config else Path(".env")


def _build(args):
    load_env(_env_path(args))
    cfg, used = load_config(args.config)
    cfg.llm.provider = provider_id(cfg.llm.provider)
    chosen = provider_id(getattr(args, "provider", None))
    if chosen and chosen != cfg.llm.provider:
        cfg.llm.provider, cfg.llm.model = chosen, None   # [llm] model belongs to the provider the file names
    if args.base_url:
        cfg.base_url = args.base_url
    if getattr(args, "trace_dir", None):
        cfg.trace_dir = args.trace_dir
    for name in ("max_actions", "max_no_progress_s"):
        v = getattr(args, name, None)
        if v is not None:
            target = "max_run_actions" if (name == "max_actions" and getattr(args, "cmd", None) in ("play-run", "start-run", "sim-run")) else name
            setattr(cfg.limits, target, v)
    if getattr(args, "no_raw", False):
        cfg.record_raw = False
    if getattr(args, "policy", None):
        cfg.policy = args.policy
    if getattr(args, "model", None):
        cfg.llm.model = args.model
    cfg.llm.model = cfg.llm.model or default_model(cfg, cfg.llm.provider)
    enemy_patterns.configure(cfg.monster_data_path, game_build=cfg.game_build or builds.active().key)
    client = GameClient(cfg.base_url, cfg.read_timeout_s, cfg.action_timeout_s)
    return cfg, used, client


class SetupError(Exception):
    pass


def _build_model(cfg):
    """The single configured provider instance shared by decisions and the strategic planner."""
    providers = PROVIDERS
    if cfg.llm.provider not in providers:
        raise SetupError(f"unknown LLM provider {cfg.llm.provider!r} (supported: deepseek, anthropic)")
    budget = UsageBudget(max_calls=cfg.llm.max_calls_per_run, max_input_tokens=cfg.llm.max_input_tokens_per_run,
                         max_output_tokens=cfg.llm.max_output_tokens_per_run,
                         price_input_usd_per_mtok=cfg.llm.price_input_usd_per_mtok,
                         price_output_usd_per_mtok=cfg.llm.price_output_usd_per_mtok)
    try:
        options = {}
        if cfg.llm.provider == "deepseek" and cfg.llm.deepseek_reasoning_effort is not None:
            options["reasoning_effort"] = cfg.llm.deepseek_reasoning_effort
        if cfg.llm.provider == "deepseek":
            options.update(stream_idle_timeout_s=cfg.llm.stream_idle_timeout_s,
                           stream_first_token_timeout_s=cfg.llm.stream_first_token_timeout_s)
        if cfg.llm.provider == "anthropic":
            options["effort"] = cfg.llm.anthropic_effort
            options.update(stream_idle_timeout_s=cfg.llm.stream_idle_timeout_s,
                           stream_first_token_timeout_s=cfg.llm.anthropic_stream_first_token_timeout_s)
        _strategy_effort(cfg)   # a mistyped planner effort fails here, before the game is touched
        return providers[cfg.llm.provider](cfg.llm.model, max_output_tokens=cfg.llm.max_output_tokens,
                                  timeout_s=cfg.llm.timeout_s, budget=budget, **options)
    except ProviderConfigError as e:
        raise SetupError(f"LLM policy is not set up: {e}. Nothing was sent. "
                         "(Use --policy baseline only if you explicitly want the heuristic comparison mode.)") from None


def _strategy_effort(cfg) -> str | None:
    """The planner's own DeepSeek reasoning effort; None when it follows deepseek_reasoning_effort."""
    value = cfg.llm.deepseek_strategy_reasoning_effort
    if cfg.llm.provider != "deepseek" or value in (None, "same"):
        return None
    return normalize_effort(value)


def _doctor_autobattle(cfg, line, client) -> bool:
    """CombatSolver: the files in the game copy, then what the running solver answers. Nothing is changed."""
    ready, why = combat_solver.status(cfg)
    line("ok" if ready else "WARN", f"combat: {why}")
    try:
        status = CombatSolverAutobattle(client).control("status")
    except GameClientError as exc:
        line("FAIL", str(exc))
        return False
    held = status.get("solver_settings") or {}
    line("ok", f"combat: CombatSolver {status.get('solver_version') or '(version unknown)'} answers through the mod; "
               "it plays whole fights in full-auto, with no LLM combat fallback")
    if status.get("live_mode") is not True:
        line("info", "combat: CombatSolver is not in its unattended mode ("
                     + ("this game was not started by the agent" if builds.active().solver_unattended else
                        f"release {builds.active().solver_release} has none")
                     + "): its overlay shows, and the settings a session gives it are saved in this game's "
                       "CombatSolver settings file")
    if held.get("online_statistics") is True:
        line("info", "combat: CombatSolver's online statistics are on in this game; a session switches them off")
    return True


def _objective(cfg) -> str:
    return cfg.llm.objective or DEFAULT_OBJECTIVE


def _frame_from_view(view, *, run_id, run_id_source, facts_source, objective, expert_stats=None,
                     combat_delegated=False) -> DecisionFrame:
    cap = CAPABILITIES.get(view.kind, {})
    return DecisionFrame(
        run_id=run_id, run_id_source=run_id_source, objective=objective,
        screen={"kind": view.kind, "state_type": view.state_type, "encounter_key": view.encounter_key,
                # Same marker a session sets, so a preview gets the prompt a session would send.
                **({"combat_pilot": SOLVER_PILOT}
                   if combat_delegated and not view.in_combat else {}),
                "capability": {"status": cap.get("status"), "live_validated": False, "mod_revision": MOD_REVISION}},
        observation_fingerprint=view.fingerprint, facts_source=facts_source, facts=view.facts,
        candidates=view.candidates, bindings=view.bindings, limitations=view.limitations,
        assessment={"status": "not_requested_in_preview"}, previous_turn_intent=None, history=[],
        decision_support=expert_stats.for_view(view) if expert_stats is not None else None)


def _versions(client) -> tuple[str | None, str | None]:
    mod_version = run_id = None
    try:
        mod_version = parse_mod_version(client.hello().get("message"))
    except GameClientError:
        pass
    try:
        comp = client.get_optional("/api/v1/compendium")
        if comp and isinstance(comp.get("current_run"), dict):
            run_id = comp["current_run"].get("run_id")  # seed deliberately not read
    except GameClientError:
        pass
    return mod_version, run_id


# -- doctor --------------------------------------------------------------------
def cmd_doctor(args) -> int:
    ok = True

    def line(status, msg):
        print(f"[{status:4}] {msg}")

    line("info", f"sts-agent {AGENT_VERSION}; adapter written against STS2MCP {STS2MCP_SOURCE_DESCRIBE}")
    if sys.version_info < (3, 11):
        line("FAIL", f"Python {sys.version.split()[0]} (need 3.11+)")
        ok = False
    else:
        line("ok", f"Python {sys.version.split()[0]}")
    try:
        cfg, used, client = _build(args)
    except Exception as e:
        line("FAIL", f"config: {e}")
        return 1
    line("ok", f"config: {used or 'defaults (no sts_agent.toml found)'}; base_url={cfg.base_url}")
    line("info", "limits: " + ", ".join(f"{k}={v}" for k, v in cfg.limits.__dict__.items()))
    line("info", f"declared game_build: {cfg.game_build or 'not set (the API does not report the game build)'}")
    line("info", f"gameplay policy: {cfg.policy}" + (" (explicit comparison mode)" if cfg.policy == "baseline" else ""))
    if cfg.policy == "llm":
        provider = cfg.llm.provider
        sdk_name = "openai" if provider == "deepseek" else provider
        sdk = provider in ("deepseek", "anthropic") and importlib.util.find_spec(sdk_name) is not None
        key_env = "DEEPSEEK_API_KEY" if provider == "deepseek" else API_KEY_ENV
        key = bool(os.environ.get(key_env))
        line("ok" if cfg.llm.model else "FAIL", f"llm.model: {cfg.llm.model or 'NOT SET (required)'} "
             f"(provider {cfg.llm.provider}, timeout {cfg.llm.timeout_s}s, max_output_tokens {cfg.llm.max_output_tokens})")
        extra = "deepseek" if provider == "deepseek" else "llm"
        line("ok" if sdk else "FAIL", f"{provider} SDK " + ("importable" if sdk else f'missing: pip install -e ".[{extra}]"'))
        line("ok" if key else "FAIL", f"{key_env} " + ("is set" if key else "is not set"))
        line("info", f"budget per run: calls={cfg.llm.max_calls_per_run}, input_tokens={cfg.llm.max_input_tokens_per_run}, "
                     f"output_tokens={cfg.llm.max_output_tokens_per_run}")
        ok = ok and bool(cfg.llm.model) and sdk and key
        line("info", "doctor made no model calls")

    if cfg.game_dir:
        _doctor_game_dir(Path(cfg.game_dir), line)
    version = builds.active()
    fought_by = f"CombatSolver {version.solver_release}"
    line("info", f"agent version in use: game build {version.key}"
                 + (f" (also {', '.join(version.same_as)})" if version.same_as else "") + f", fights by {fought_by}; "
                 f"others: {', '.join(k for k in builds.BUILDS if k != version.key)} "
                 f"(set game_build in the config to use one)")
    if version.strategy:
        line("WARN", f"deck plans, guidance and card grades for {version.key} are {version.strategy}'s: they have not "
                     f"been rewritten for what changed since")
    line("ok" if version.live.startswith("live") else "WARN", f"established against the running game: {version.live}")
    if cfg.game_build and builds.find(cfg.game_build) is None:
        line("WARN", f"the agent has no version for the configured game_build {cfg.game_build}; it uses {version.key}")
    copy = game_pin.frozen_copy(cfg.pinned_game_dir)
    if not game_pin.is_pinned(game_pin.read_build(copy)):
        line("WARN", f"no saved {game_pin.PINNED_GAME_BUILD} copy at {copy}; run ./start run --pin-only before Steam "
                     f"updates the game")
    else:
        try:
            line("ok", f"saved {game_pin.PINNED_GAME_BUILD} copy at {copy}: {game_pin.require_mod(copy)}")
        except game_pin.GamePinError as e:
            line("FAIL", str(e))
            ok = False
    if cfg.policy == "llm" and cfg.autobattle.enabled:
        ok = _doctor_autobattle(cfg, line, client) and ok

    try:
        hello = client.hello()
    except GameClientError as e:
        line("FAIL", f"cannot reach the mod at {cfg.base_url}: {e}")
        print("       Is the game running with mods enabled and STS2_MCP installed? See README 'Install the mod'.")
        return 1
    mod_version = parse_mod_version(hello.get("message"))
    line("ok", f"mod reachable: {hello.get('message')!r} (version {mod_version or 'unknown'})")
    if mod_version == "0.4.0":
        has_comp = client.get_optional("/api/v1/compendium") is not None
        if has_comp:
            line("ok", "mod build includes post-0.4.0 endpoints (/compendium) -> built from source after the release")
        else:
            line("WARN", "this looks like the 0.4.0 release DLL, which predates the STS2 v0.107 fix (commit 55e0648). "
                         "If your game is v0.107+, combat reads/actions may fail; build the mod from source.")
    elif mod_version:
        line("WARN", f"mod version {mod_version} has not been checked by this adapter (checked: {SOURCE_VERIFIED_MOD})")

    try:
        line("ok", f"running game is the pinned build {game_pin.PINNED_GAME_BUILD}: {game_pin.require_running()}")
    except game_pin.GamePinError as e:
        line("FAIL", f"game build: {e}")
        ok = False

    try:
        raw = client.get_state()
    except GameClientError as e:
        line("FAIL", f"GET /api/v1/singleplayer failed: {e}")
        return 1
    obs = normalize(raw)
    line("ok", f"state readable: state_type={obs['state_type']} phase={obs['phase']}")
    char = obs["run"]["character"]
    if char is not None and "ironclad" not in char.lower():
        line("WARN", f"character is {char!r}; most live runs so far used the Ironclad. This character's strategy "
                     "comes from the best players' tier lists and owner guidance, not from live play")
    texts = [c["description"] or "" for c in obs["hand"] or []] + [c["name"] or "" for c in obs["hand"] or []]
    if any(not t.isascii() for t in texts):
        line("WARN", "card text is not English. The baseline effect parser only reads English descriptions "
                     "('Deal N damage.', 'Gain N Block.'). Set the game language to English.")
    unknown_cards = [c["name"] for c in obs["hand"] or [] if not c["effects"]["fully_supported"]]
    if unknown_cards:
        line("info", "cards in hand without supported effect text: " + ", ".join(unknown_cards))
    line("info", "doctor sent no gameplay actions")
    return 0 if ok else 1


def _doctor_game_dir(gd: Path, line) -> None:
    if not gd.exists():
        line("WARN", f"game_dir {gd} does not exist")
        return
    manifest = gd / "mods" / "STS2_MCP.json"
    if manifest.exists():
        try:
            m = json.loads(manifest.read_text(encoding="utf-8"))
            line("ok", f"installed mod manifest: version {m.get('version')} ({manifest})")
        except Exception as e:
            line("WARN", f"cannot read {manifest}: {e}")
    else:
        line("WARN", f"no mod manifest at {manifest}")
    for name in ("release_info.json", "version.txt", "version.json"):
        f = gd / name
        if f.exists():
            line("info", f"{name}: {f.read_text(encoding='utf-8', errors='replace')[:300].strip()}")


# -- own game ------------------------------------------------------------------
def cmd_own_game(args) -> int:
    """Start the player's own game beside the agent's (Steam will not, while the agent's copy is open)."""
    try:
        cfg, _ = load_config(args.config)
        game_pin.launch_own(cfg.game_dir)
        return 0
    except (game_pin.GamePinError, OSError, ValueError) as e:
        print(f"own game: {e}", file=sys.stderr)
        return 2


# -- observe -------------------------------------------------------------------
def cmd_observe(args) -> int:
    cfg, _, client = _build(args)
    try:
        raw = client.get_state()
    except GameClientError as e:
        print(f"cannot read state: {e}", file=sys.stderr)
        return 2
    obs = normalize(raw)
    print(json.dumps(obs, indent=2, ensure_ascii=False) if args.json else summarize(obs))
    from .baseline.actions import build_candidates
    cands, excluded = build_candidates(obs)
    if cands and not args.json:
        print("Candidate actions: " + ", ".join(c["action_id"] for c in cands))
        if excluded:
            print("Not offered: " + "; ".join(f"[{x['index']}] {x['name']}: {x['reason']}" for x in excluded))
        d = BaselinePolicy().decide(obs, cands)
        print(f"Baseline heuristic (comparison mode) would choose: {d['action_id']} ({d['rule']}) - "
              f"{d['reason']}  [not executed; use --preview-decision for the LLM]")
    if args.save:
        Path(args.save).parent.mkdir(parents=True, exist_ok=True)
        Path(args.save).write_text(json.dumps({"observation": obs}, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"saved observation -> {args.save}")
    if args.save_raw:
        Path(args.save_raw).parent.mkdir(parents=True, exist_ok=True)
        Path(args.save_raw).write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"saved raw API response (debug/fixture use, not policy input) -> {args.save_raw}")
    if args.save_frame or args.preview_decision:
        view = build_view(raw)
        print(f"Screen: {view.kind} (ready={view.ready}, capability={view.capability['status']})"
              + (f"  UNSUPPORTED: {view.unsupported}" if view.unsupported else ""))
        if not view.ready or not view.candidates:
            print("No decision frame: the screen is not ready or offers no supported actions.")
            return 0
        _, run_id = _versions(client)
        frame = _frame_from_view(view, run_id=run_id or "preview", run_id_source="mod_compendium" if run_id else
                                 "preview_only", facts_source="observed", objective=_objective(cfg),
                                 combat_delegated=cfg.autobattle.enabled,
                                 expert_stats=ExpertDecisionStats(cfg.expert_stats, game_build=cfg.game_build))
        if args.save_frame:
            Path(args.save_frame).parent.mkdir(parents=True, exist_ok=True)
            Path(args.save_frame).write_text(json.dumps(frame.to_record(), indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"saved decision frame {frame.frame_id} -> {args.save_frame} (no model call)")
        if args.preview_decision:
            return _decide_and_print(cfg, frame, scripted_reply=None)
    return 0


def _decide_and_print(cfg, frame: DecisionFrame, scripted_reply: str | None) -> int:
    if scripted_reply is not None:
        model = ScriptedTextModel([scripted_reply])
        print("NOTE: using a SCRIPTED reply (synthetic test double; not LLM reasoning).")
    else:
        try:
            model = _build_model(cfg)
        except SetupError as e:
            print(str(e), file=sys.stderr)
            return 2
        print(f"Calling {cfg.llm.provider}:{cfg.llm.model} (billable). Nothing will be executed.")
    res = LLMDecisionPolicy(model, max_input_bytes=cfg.llm.max_input_bytes,
                            provider_retries=cfg.llm.provider_retries,
                            corrective_retries=cfg.llm.corrective_retries).choose(frame)
    out = {"frame_id": frame.frame_id, "model": model_identity(model), "executed": False,
           "ok": res.ok, "error_kind": res.error_kind, "diagnostic": res.diagnostic,
           "attempts": len(res.attempts)}
    if res.ok:
        c = res.choice
        out["choice"] = {"action_id": c.action_id, "description": frame.candidate(c.action_id)["description"],
                         "reason": c.reason, "turn_intent": c.turn_intent}
    budget = getattr(model, "budget", None)
    if budget is not None:
        out["usage"] = budget.summary()
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if res.ok else 1


def cmd_decide_frame(args) -> int:
    cfg, _, _ = _build(args)
    try:
        frame = DecisionFrame.from_record(json.loads(Path(args.frame).read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"invalid frame file: {e}", file=sys.stderr)
        return 2
    return _decide_and_print(cfg, frame, args.scripted_reply)


def cmd_capabilities(args) -> int:
    print(f"STS2MCP source revision inspected: {MOD_REVISION} (read-only source review; no live validation)")
    for row in capability_table():
        print(f"- {row['screen']:15} {row['status']:17} live_validated={row['live_validated']}  "
              f"actions={','.join(row['actions']) or '-'}\n    {row['notes']}")
    return 0


# -- step / play-combat ----------------------------------------------------------
def _run(args, command: str) -> int:
    cfg, _, client = _build(args)
    if command == "play-run" and cfg.policy != "llm":
        print("play-run requires policy 'llm'; the baseline only plays combat.", file=sys.stderr)
        return 2
    model = None
    if cfg.policy == "llm":
        try:
            model = _build_model(cfg)   # fail before touching the game
        except SetupError as e:
            print(str(e), file=sys.stderr)
            return 2
    try:
        client.hello()
    except GameClientError as e:
        print(f"cannot reach the mod at {cfg.base_url}: {e}", file=sys.stderr)
        return 2
    try:
        game_pin.require_running()   # never act on a build the mod and simulator do not support
    except game_pin.GamePinError as e:
        print(f"Refusing to play: {e}", file=sys.stderr)
        return 2
    if cfg.policy == "llm":
        return run_llm_session(cfg, client, model, command)
    mod_version, run_id = _versions(client)
    policy = BaselinePolicy()
    rec = TraceRecorder(cfg.trace_dir, command=command, policy_name=policy.name, policy_version=policy.version,
                        mod_version=mod_version, game_build=cfg.game_build, run_id=run_id,
                        config_snapshot=_shareable_config(cfg), record_raw=cfg.record_raw)
    print(f"session {rec.session_id} -> {rec.dir}")
    runner = Runner(client, policy, rec, cfg.limits)
    try:
        summary = runner.play_combat() if command == "play-combat" else runner.run_single_step()
    except BaseException as e:
        # Unexpected crash: record it and close the trace before re-raising.
        rec.error("unexpected_exception", {"type": type(e).__name__, "message": str(e)})
        rec.close({"stop_reason": "crashed", "detail": f"{type(e).__name__}: {e}"})
        raise
    rec.close(summary)
    print(json.dumps(summary, indent=2))
    good = {"play-combat": {"combat_ended"}, "step": {"step_done", "combat_ended"}}[command]
    return 0 if summary["stop_reason"] in good else 1


def _shareable_config(cfg) -> dict:
    """Config for the manifest, minus local filesystem paths."""
    d = cfg.to_dict()
    d.pop("game_dir", None)
    d.pop("pinned_game_dir", None)
    d.pop("trace_dir", None)
    d.get("expert_stats", {}).pop("cache_dir", None)
    d.get("ui", {}).pop("browser", None)
    return d


def _boss_rehearsal(cfg):
    """The practice fights against the act boss, or None when they are off or the kernel program is not built."""
    from .evidence.boss_rehearsal import BossRehearsal
    es = cfg.expert_stats
    if not es.boss_rehearsal_enabled:
        return None
    practice = BossRehearsal(deals=es.boss_rehearsal_deals, seconds=es.boss_rehearsal_seconds,
                             max_seconds=es.boss_rehearsal_max_s)
    return practice if practice.program is not None else None


def _run_state_path(cfg, run_id: str) -> str:
    """Same-run resume file (route plan, fight outcomes, encounter memory). Local, under the trace directory."""
    import os
    import re
    return os.path.join(cfg.trace_dir, "run_state", re.sub(r"[^A-Za-z0-9_.-]", "_", str(run_id))[:120] + ".json")


def run_llm_session(cfg, client, model, command: str, *, facts_source: str = "observed", log=print,
                    hooks=None) -> int:
    """LLM session over any client (live GameClient or an injected scripted client).

    ``hooks`` (a ``SessionHooks``) lets the interface watch, pause and stop the session.
    """
    from .llm.progress import ModelProgress
    progress = ModelProgress(log=log, listener=hooks.model_event if hooks is not None else None)
    if hooks is not None and cfg.ui.live_thinking and hasattr(model, "stream_listener"):
        model.stream_listener = hooks.thinking   # reasoning goes to the Thinking panel only, never to traces
    if hooks is not None and hasattr(model, "should_stop"):
        model.should_stop = hooks.stop_requested   # a requested stop ends a streamed call that is in flight
    mod_version, run_id = _versions(client)
    session_id = new_session_id()
    run_id_source = "mod_compendium"
    if not run_id:
        run_id, run_id_source = f"session:{session_id}", "session_scoped"
    scripted = bool(getattr(model, "is_scripted", False))
    if facts_source == "synthetic" or getattr(client, "data_source", None) == "synthetic":
        facts_source = "synthetic"
    policy = LLMDecisionPolicy(model, max_input_bytes=cfg.llm.max_input_bytes,
                               provider_retries=cfg.llm.provider_retries,
                               corrective_retries=cfg.llm.corrective_retries, progress=progress)
    if hooks is not None:
        policy.should_stop = hooks.stop_requested
    autobattle = None
    simulated = getattr(client, "autobattle_bridge", None)  # a simulated run brings its own fight player
    # Live observed combat only: synthetic or scripted sessions never touch the Autobattle bridge.
    if cfg.autobattle.enabled and facts_source != "synthetic" and (simulated or not scripted):
        autobattle = simulated() if simulated else CombatSolverAutobattle(client)
        status = autobattle.control("status")  # Validate the bridge before any model or gameplay action.
        # How CombatSolver runs while the agent has the game; each fight's own policy follows when it starts.
        held = (autobattle.configure(combat_solver.session_policy(cfg)).get("solver_settings") or {})
        log(f"combat: {getattr(autobattle, 'label', None) or 'CombatSolver ' + (status.get('solver_version') or '')} "
            f"plays the fights in full-auto (at most "
            f"{held.get('max_combat_solve_seconds', cfg.autobattle.solve_seconds)}s a search); the model controls "
            "non-combat decisions"
            + ("" if status.get("live_mode") is True else
               "; CombatSolver is not in its unattended mode, so these settings are saved in its settings file"))
    planner = (StrategicPlanner(model, progress=progress, combat_delegated=autobattle is not None,
                                reasoning_effort=_strategy_effort(cfg))
               if cfg.llm.strategic_planner else None)
    ident = model_identity(model)
    rec = TraceRecorder(cfg.trace_dir, command=command, policy_name=policy.name, policy_version=policy.version,
                        mod_version=mod_version, game_build=cfg.game_build, run_id=run_id,
                        config_snapshot=_shareable_config(cfg), record_raw=cfg.record_raw, session_id=session_id,
                        trace_format=LLM_TRACE_FORMAT_VERSION,
                        provenance=LLM_PROVENANCE_SCRIPTED if scripted else {**LLM_PROVENANCE_LIVE,
                                                                             "facts_source": facts_source,
                                                                             "live_validated": False,
                                                                             **({"simulated": True} if simulated
                                                                                else {})},
                        extra_manifest={"model": ident, "decision_prompt_version": decision_prompt_version(),
                                        "run_id_source": run_id_source, "facts_source": facts_source,
                                        "capabilities_mod_revision": MOD_REVISION,
                                        # a run that never touched the game says so, and what stood in for it
                                        **({"simulation": client.describe()} if simulated else {})})
    log(f"session {rec.session_id} -> {rec.dir}  (policy llm, model {ident.get('model')}"
        f"{', SCRIPTED' if scripted else ''})")
    progress.record = rec.event
    scope = {"step": "step", "play-combat": "combat", "play-run": "run"}[command]
    coord = RunCoordinator(client, policy, planner=planner, recorder=rec, limits=cfg.limits, scope=scope, autobattle=autobattle,
                           act_boss_potion_hp=cfg.autobattle.act_boss_potion_hp,
                           hold_potion_hp=cfg.autobattle.hold_potion_hp,
                           last_pair_potion_hp=cfg.autobattle.last_pair_potion_hp,
                           hallway_potion_hp=cfg.autobattle.hallway_potion_hp,
                           reserve_potion_hp=cfg.autobattle.reserve_potion_hp,
                           boss_rehearsal=_boss_rehearsal(cfg) if facts_source != "synthetic" else None,
                           what_if_tools=cfg.llm.what_if_tools, hooks=hooks,
                           plan_with_decision=cfg.llm.plan_with_map_decision and not scripted,
                           expert_stats=ExpertDecisionStats(cfg.expert_stats, game_build=cfg.game_build)
                           if facts_source != "synthetic" and not scripted else None,
                           run_id=run_id, run_id_source=run_id_source, facts_source=facts_source,
                           objective=_objective(cfg), log=log,
                           state_path=_run_state_path(cfg, run_id) if run_id_source == "mod_compendium"
                           and facts_source == "observed" and not scripted else None)
    try:
        summary = coord.run()
    except BaseException as e:
        rec.error("unexpected_exception", {"type": type(e).__name__, "message": str(e)[:300]})
        rec.close({"stop_reason": "crashed", "detail": f"{type(e).__name__}: {e}"[:300]})
        raise
    rec.update_manifest(model_usage=summary.get("model_usage"))
    rec.close(summary)
    log(json.dumps(summary, indent=2, ensure_ascii=False))
    if hooks is not None:
        hooks.finished(summary, str(rec.dir))
    good = {"step": {"step_done", "combat_ended"}, "play-combat": {"combat_ended"},
            "play-run": {"run_over_unconfirmed", "run_won"}}[command]
    return 0 if summary["stop_reason"] in good else 1


def cmd_step(args) -> int:
    return _run(args, "step")


def cmd_play(args) -> int:
    return _run(args, "play-combat")


def cmd_play_run(args) -> int:
    return _run(args, "play-run")


def cmd_start_run(args) -> int:
    try:
        cfg, used, client = _build(args)
        if args.pin_only:
            copy = game_pin.frozen_copy(cfg.pinned_game_dir)
            game_pin.save_copy(copy, game_pin.verify_running(), cfg.game_dir)
            print(f"pin: {game_pin.PINNED_GAME_BUILD} is saved at {copy}")
            print(f"pin: {game_pin.require_mod(copy)}")   # exit 2 when the copy would start without the mod
            return 0
        run_mode = modes.DREAD if args.dread else modes.STANDARD
        # The game fixes a Dread run's ascension, so it is not asked for.
        character, ascension = prompt_settings(
            args.character, modes.DREAD_ASCENSION if run_mode == modes.DREAD else args.ascension)
        if cfg.policy != "llm":
            raise SetupError("start-run requires policy 'llm'.")
        if args.streak and args.console:
            raise SetupError("A rotating streak is run by the interface: leave out --console.")
        model = _build_model(cfg)  # Validate provider before replacing the current run; no model call.
        if not args.console:
            # Same run, shown: the interface launches or adopts the game, sets the run up and plays it.
            from .ui.app import UiApp
            return UiApp(cfg, client, autostart=("new", character, ascension, run_mode, bool(args.streak)),
                         setup_timeout_s=args.setup_timeout_s, config_path=used or DEFAULT_CONFIG_FILE,
                         env_path=_env_path(args)).run()
        # Pinned build only: launches the saved copy when no game runs, refuses any other build.
        game_pin.start_pinned(client, game_dir=cfg.game_dir, copy_root=cfg.pinned_game_dir)
        if cfg.game_build and not game_pin.is_pinned(cfg.game_build):
            print(f"pin: WARNING: config declares game_build {cfg.game_build}; the running game is "
                  f"{game_pin.PINNED_GAME_BUILD}", file=sys.stderr)
        client.hello()
        if cfg.autobattle.enabled:
            CombatSolverAutobattle(client).control("off")
        RunStartup(client, timeout_s=args.setup_timeout_s,
                   poll_interval_s=cfg.limits.poll_interval_s).start(character, ascension, run_mode)
    except (EOFError, KeyboardInterrupt):
        print("Run setup cancelled.", file=sys.stderr)
        return 130
    except (StartupError, SetupError, game_pin.GamePinError, GameClientError, OSError, ValueError) as exc:
        print(f"Cannot start run: {exc}", file=sys.stderr)
        return 2
    return run_llm_session(cfg, client, model, "play-run")


def cmd_sim_run(args) -> int:
    """A whole run in Spire Mentor's simulator: the session ``play-run`` runs, with no game, mod or pinned build."""
    from .sim import engine as sim_engine, fights as sim_fights
    from .sim.client import SimGameClient
    try:
        cfg, _, _ = _build(args)
        cfg.limits.poll_interval_s = 0.0    # the simulator has answered before it returns
        cfg.autobattle.enabled = True       # the fights go to the run's fight player, as they go to CombatSolver live
        cfg.trace_dir = str(Path(cfg.trace_dir) / "sim")   # never beside the traces of live runs
        if args.offline:
            from .sim.offline import RuleModel
            model, cfg.llm.strategic_planner = RuleModel(seed=args.seed or 0), False
        else:
            model = _build_model(cfg)
        search = sim_fights.SearchFights()
        player = search if args.fights == "search" else sim_fights.KernelFights(
            seconds=args.fight_seconds, fallback=search)
        client = SimGameClient(character=args.character or "IRONCLAD", ascension=args.ascension or 0, seed=args.seed,
                               mode=modes.DREAD if args.dread else modes.STANDARD, fights=player, log=print)
    except (SetupError, sim_engine.EngineError, ValueError) as exc:
        print(f"Cannot start a simulated run: {exc}", file=sys.stderr)
        return 2
    about = client.describe()
    print(f"sim: SIMULATED run, not the game: {about['character']} A{about['ascension']} {about['mode']}, seed "
          f"{about['seed']}, rules {about.get('rules') or client.version}; fights: {about['fight_player']['label']}")
    code = run_llm_session(cfg, client, model, "play-run")
    played = client.fights_played
    other = [f for f in played if f.get("kernel_refused")]
    print(f"sim: {len(played)} fights, {sum(1 for f in played if f.get('won'))} won"
          + (f"; {len(other)} not played by CombatSolver's kernel: "
             + "; ".join(sorted({f['kernel_refused'] for f in other})) if other else ""))
    return code


# -- interface -------------------------------------------------------------------
def cmd_ui(args) -> int:
    from .ui.app import UiApp
    try:
        cfg, used, client = _build(args)
    except Exception as e:
        print(f"config: {e}", file=sys.stderr)
        return 2
    if cfg.policy != "llm":
        print("The interface requires policy 'llm'.", file=sys.stderr)
        return 2
    if args.port is not None:
        cfg.ui.port = args.port
    if args.game_fraction is not None:
        cfg.ui.game_fraction = args.game_fraction
    return UiApp(cfg, client, launch_game=not args.no_launch, open_panels=not args.no_browser,
                 config_path=used or DEFAULT_CONFIG_FILE, env_path=_env_path(args)).run()


# -- replay ----------------------------------------------------------------------
def cmd_replay(args) -> int:
    p = Path(args.path)
    policy = BaselinePolicy()
    if p.is_file() and p.suffix == ".json":
        out = decide_from_observation_file(p, policy)
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0
    rep = replay_trace(p, policy)
    for r in rep["results"]:
        if args.verbose or not r["match"]:
            mark = "ok  " if r["match"] else "DIFF"
            print(f"{mark} seq={r['seq']} recorded={r['recorded_action']} replayed={r['replayed_action']} ({r['rule']})")
            for prob in r["problems"]:
                print(f"       {prob}")
            if r["policy_version_note"]:
                print(f"       note: {r['policy_version_note']}")
    print(f"{rep['matches']}/{rep['decisions']} decisions reproduced; corrupt lines: {rep['corrupt_lines']} ({rep['file']})")
    return 0 if rep["matches"] == rep["decisions"] and rep["corrupt_lines"] == 0 else 1


def cmd_sync_history(args) -> int:
    cfg, _ = load_config(args.config)
    stats = ExpertDecisionStats(cfg.expert_stats, game_build=cfg.game_build)
    if not cfg.expert_stats.enabled or not cfg.expert_stats.history_enabled:
        print("expert_stats history is disabled in config")
        return 1

    def progress(total, result):
        print(f"  indexed {total} new run(s); " + ", ".join(
            f"{p['username']}={p.get('indexed_runs', '?')}:{p['status']}" for p in result["players"]))
    try:
        result = stats.bulk_sync(args.character, args.ascension, max_new_runs=args.max_new_runs,
                                 max_seconds=args.max_seconds, progress=progress)
    except StatsUnavailable as exc:
        print(f"sync unavailable: {exc}")
        return 1
    print(f"done: {result['new_runs']} new run(s) for {', '.join(result['cohort'])} "
          f"(character={result['scope']['character']}, A{result['scope']['ascension']}, "
          f"version={result['scope']['version'] or 'all'})")
    return 0


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:  # never crash on a non-UTF-8 Windows console (e.g. GBK)
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="sts-agent", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="TOML config file (default: ./sts_agent.toml if present)")
    ap.add_argument("--base-url", help="mod API address, e.g. http://127.0.0.1:15526")
    ap.add_argument("--policy", choices=["llm", "baseline"],
                    help="gameplay policy (default from config: llm). baseline = explicit heuristic comparison mode")
    ap.add_argument("--model", help="provider model ID (overrides [llm] model and the provider's default)")
    ap.add_argument("--provider", choices=["deepseek", "claude", "anthropic"],
                    help="model provider for this launch (default from config: [llm] provider)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="check config, connectivity, versions and LLM setup (no model calls)").set_defaults(fn=cmd_doctor)

    o = sub.add_parser("observe", help="print the current state (read-only)")
    o.add_argument("--save", help="write the normalized observation to this JSON file")
    o.add_argument("--save-raw", help="write the raw API response to this JSON file (debug/fixtures)")
    o.add_argument("--json", action="store_true", help="print the normalized observation as JSON")
    o.add_argument("--save-frame", help="write the LLM decision frame for this screen (no model call)")
    o.add_argument("--preview-decision", action="store_true",
                   help="ask the configured model what it would choose (BILLABLE; never executes)")
    o.set_defaults(fn=cmd_observe)

    for name, fn, hlp in (("step", cmd_step, "execute exactly one decision (any supported screen with llm; combat with baseline)"),
                          ("play-combat", cmd_play, "play until the current fight ends or a stop condition"),
                          ("play-run", cmd_play_run, "LLM plays the already-started run across supported screens")):
        s = sub.add_parser(name, help=hlp)
        s.add_argument("--trace-dir")
        s.add_argument("--no-raw", action="store_true", help="do not write debug_raw.jsonl")
        if name != "step":
            s.add_argument("--max-actions", type=int)
            s.add_argument("--max-no-progress-s", type=float)
        s.set_defaults(fn=fn)

    d = sub.add_parser("decide-frame", help="choose from a saved decision frame (configured model, billable; never executes)")
    d.add_argument("frame")
    d.add_argument("--scripted-reply", help="use this literal reply instead of a model (SYNTHETIC test double)")
    d.set_defaults(fn=cmd_decide_frame)

    r = sub.add_parser("replay", help="baseline traces: re-run policy; LLM traces: validate recorded decisions (no model call)")
    r.add_argument("path")
    r.add_argument("-v", "--verbose", action="store_true")
    r.set_defaults(fn=cmd_replay)

    sub.add_parser("capabilities", help="print the screen capability table").set_defaults(fn=cmd_capabilities)

    h = sub.add_parser("sync-history", help="fill the local Spire Codex run corpus (network; no game or model calls)")
    h.add_argument("--character", required=True, help="e.g. IRONCLAD")
    h.add_argument("--ascension", type=int, required=True)
    h.add_argument("--max-new-runs", type=int, default=500)
    h.add_argument("--max-seconds", type=float, default=600.0)
    h.set_defaults(fn=cmd_sync_history)

    s = sub.add_parser("start-run", help="replace the current run and automatically set up a new run through Neow dialogue")
    for flag in ("config", "base-url", "model"):
        s.add_argument("--" + flag, default=argparse.SUPPRESS)
    s.add_argument("--provider", choices=["deepseek", "claude", "anthropic"], default=argparse.SUPPRESS)
    s.add_argument("--character", type=character_id, help="character name or number (default: prompt)")
    s.add_argument("--ascension", type=ascension_level, help="0-10 (default: prompt)")
    s.add_argument("--dread", action="store_true",
                   help="start a Dread run (played by the Dread strategies; the game fixes its ascension at 10)")
    s.add_argument("--streak", action="store_true",
                   help="rotating win streak: after every win the next character starts; ends at the first loss")
    s.add_argument("--setup-timeout-s", type=float, default=120.0)
    s.add_argument("--console", action="store_true",
                   help="play in this console without opening the interface")
    s.add_argument("--pin-only", action="store_true",
                   help=f"only save the frozen {game_pin.PINNED_GAME_BUILD} game copy and check its mod, then exit")
    s.add_argument("--trace-dir")
    s.add_argument("--no-raw", action="store_true")
    s.add_argument("--max-actions", type=int)
    s.add_argument("--max-no-progress-s", type=float)
    s.set_defaults(fn=cmd_start_run)

    m = sub.add_parser("sim-run", help="play a whole run in Spire Mentor's simulator instead of the game (no game, "
                                       "mod or Steam; see sts_agent/sim/engine.py for what to build first)")
    for flag in ("config", "model"):
        m.add_argument("--" + flag, default=argparse.SUPPRESS)
    m.add_argument("--provider", choices=["deepseek", "claude", "anthropic"], default=argparse.SUPPRESS)
    m.add_argument("--character", type=character_id, help="character name or number (default: Ironclad)")
    m.add_argument("--ascension", type=ascension_level, help="0-10 (default: 0)")
    m.add_argument("--dread", action="store_true", help="a Dread run (ascension 10)")
    m.add_argument("--seed", type=int, help="the simulated run's seed (default: a new one)")
    m.add_argument("--fights", choices=["kernel", "search"], default="kernel",
                   help="who plays the fights: CombatSolver's Rust kernel in its own simulator (default; needs "
                        "tools/solver_fight built), or Spire Mentor's search on the simulated fight itself")
    m.add_argument("--fight-seconds", type=float,
                   help="cap on one kernel search, under the agent's own limit for the build")
    m.add_argument("--offline", action="store_true",
                   help="no model and no API key: a fixed rule policy makes the non-combat choices (plumbing checks)")
    m.add_argument("--trace-dir")
    m.add_argument("--no-raw", action="store_true")
    m.add_argument("--max-actions", type=int)
    m.add_argument("--max-no-progress-s", type=float)
    m.set_defaults(fn=cmd_sim_run)

    g = sub.add_parser("own-game", help="start your own installed game beside the agent's; Steam refuses to while the "
                                        "agent's copy is open")
    g.add_argument("--config", default=argparse.SUPPRESS)
    g.set_defaults(fn=cmd_own_game)

    u = sub.add_parser("ui", help="open the interface: one window with the game, control bar, combat log, map plan, "
                                  "status, thinking")
    for flag in ("config", "base-url", "model"):
        u.add_argument("--" + flag, default=argparse.SUPPRESS)
    u.add_argument("--provider", choices=["deepseek", "claude", "anthropic"], default=argparse.SUPPRESS)
    u.add_argument("--no-launch", action="store_true", help="do not start the game; only attach to one that is running")
    u.add_argument("--no-browser", action="store_true", help="do not open any window; print the page's address instead")
    u.add_argument("--port", type=int, help="localhost port of the interface (default: a free one)")
    u.add_argument("--game-fraction", type=float, help="share of the window's width given to the game (default 0.70)")
    u.add_argument("--trace-dir")
    u.add_argument("--no-raw", action="store_true")
    u.set_defaults(fn=cmd_ui)

    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
