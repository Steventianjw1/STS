// Autobattle through CombatSolver (Torch1230/CombatSolver, MIT), dispatched on the game's main thread.
//
// CombatSolver is an optional dependency and is reached by name only, so this file compiles without it and
// a CombatSolver build that renamed one of these members answers with a message instead of failing the mod.
// What is used: SolverController.SetFullAuto / FullAutoEnabled / IsSearching / IsDeploying / SolverDisabled,
// SolverSettings.Current / Update / Capture and its JSON options, SolverController.ApplyPersistentSettings,
// and the public LiveAutoPilotApi.CaptureTelemetry. Read from CombatSolver 1.0.6 (commit b3398d8) and 1.0.2
// (commit 131d10a, the release for game v0.113.1, which has everything here but the telemetry and Entry's
// unattended mode: both are optional below).
using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using MegaCrit.Sts2.Core.Combat;
using MegaCrit.Sts2.Core.Multiplayer.Game;
using MegaCrit.Sts2.Core.Runs;

namespace STS2_MCP;

public static partial class McpMod
{
    private const string AgentSolverPolicyPrefix = "agent_autobattle_policy:";
    private const BindingFlags AgentSolverStatic =
        BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static;

    private static Assembly? AgentSolverAssembly() =>
        AppDomain.CurrentDomain.GetAssemblies().FirstOrDefault(a => a.GetName().Name == "CombatSolver");

    private static Dictionary<string, object?> ExecuteAgentSolver(string option, Assembly assembly)
    {
        try
        {
            var controller = assembly.GetType("CombatSolver.SolverController", true)!;
            var settings = assembly.GetType("CombatSolver.SolverSettings", true)!;
            var fullAuto = controller.GetProperty("FullAutoEnabled", AgentSolverStatic)
                           ?? throw new MissingMemberException("SolverController.FullAutoEnabled");
            bool fighting = CombatManager.Instance.IsInProgress;
            object? state = fighting ? CombatManager.Instance.DebugOnlyGetState() : null;
            string? refused = null;
            if (option.StartsWith(AgentSolverPolicyPrefix, StringComparison.Ordinal))
            {
                ApplyAgentSolverPolicy(assembly, settings, controller, option.Substring(AgentSolverPolicyPrefix.Length));
            }
            else if (option == "agent_autobattle_on")
            {
                var manager = RunManager.Instance;
                if (!manager.IsInProgress || manager.NetService.Type.IsMultiplayer() || state == null)
                    return Error("Autobattle requires an active singleplayer combat.");
                if (!(bool)fullAuto.GetValue(null)!)
                {
                    // CombatSolver's own "Auto: On". It takes the fight when the player's play phase is open
                    // (or a start-of-turn choice is); before that it declines and the caller asks again.
                    AgentSolverSetFullAuto(controller, state, true);
                    if (!(bool)fullAuto.GetValue(null)!) refused = AgentSolverRejection(controller, state);
                }
            }
            else if (option == "agent_autobattle_off")
            {
                if (state != null && (bool)fullAuto.GetValue(null)!)
                    AgentSolverSetFullAuto(controller, state, false);
            }
            else if (option != "agent_autobattle_status")
            {
                return Error("CombatSolver plays in-fight card choices itself; it has no '" + option + "' command.");
            }

            var result = new Dictionary<string, object?>
            {
                ["status"] = "ok", ["autobattle_version"] = 2, ["engine"] = "combat_solver",
                ["solver_version"] = assembly.GetName().Version?.ToString(3),
                ["combat_in_progress"] = fighting,
                ["full_auto"] = fullAuto.GetValue(null),
                ["searching"] = AgentSolverFlag(controller, "IsSearching"),
                ["deploying"] = AgentSolverFlag(controller, "IsDeploying"),
                ["solver_disabled"] = AgentSolverFlag(controller, "SolverDisabled"),
                // Whether CombatSolver would take the fight right now, and why not when it would not.
                ["can_play"] = state == null ? false : AgentSolverRejection(controller, state) == null,
                ["refused"] = refused,
                ["live_mode"] = assembly.GetType("CombatSolver.Entry")?.GetProperty("IsLiveAutoPilotMode", AgentSolverStatic)
                    ?.GetValue(null)
            };
            AddAgentSolverTelemetry(assembly, result);
            AddAgentSolverSettings(settings, result);
            return result;
        }
        catch (Exception exc)
        {
            // A member this CombatSolver build lacks, a setting it has no name for, or settings its own validation refuses.
            return Error("CombatSolver did not take this from the agent bridge: " +
                         (exc is TargetInvocationException call ? call.InnerException?.Message : exc.Message));
        }
    }

    private static void AgentSolverSetFullAuto(Type controller, object state, bool enabled)
    {
        var set = controller.GetMethod("SetFullAuto", AgentSolverStatic)
                  ?? throw new MissingMemberException("SolverController.SetFullAuto");
        // (NGame host, CombatState state, bool enabled): the host is the game's own singleton.
        var hostType = set.GetParameters()[0].ParameterType;
        object host = hostType.GetProperty("Instance", BindingFlags.Public | BindingFlags.Static)?.GetValue(null)
                      ?? throw new InvalidOperationException("the game host is not available yet");
        set.Invoke(null, new[] { host, state, enabled });
    }

    private static object? AgentSolverFlag(Type controller, string name)
    {
        try { return controller.GetProperty(name, AgentSolverStatic)?.GetValue(null); }
        catch { return null; }
    }

    // CombatSolver's own test of whether it can search this state; null when it can, or when this build has no such test.
    private static string? AgentSolverRejection(Type controller, object state)
    {
        try
        {
            var canSolve = controller.GetMethod("CanSolve", AgentSolverStatic);
            if (canSolve == null) return null;
            var args = new object?[] { state, null };
            return (bool)canSolve.Invoke(null, args)! ? null : args[1] as string ?? "not solvable now";
        }
        catch { return null; }
    }

    // What CombatSolver reports of the fight it is playing: read-only, and absent on a build without it.
    private static void AddAgentSolverTelemetry(Assembly assembly, Dictionary<string, object?> result)
    {
        try
        {
            object? seen = assembly.GetType("CombatSolver.Api.LiveAutoPilotApi")
                ?.GetMethod("CaptureTelemetry", BindingFlags.Public | BindingFlags.Static)?.Invoke(null, null);
            if (seen == null) return;
            object? Read(string name) => seen.GetType().GetProperty(name)?.GetValue(seen);
            result["solver_status"] = Read("StatusCode");
            result["solver_stop_reason"] = Read("LastStopReason");
            result["solver_turn"] = Read("TurnNumber");
            result["projected_hp_lost"] = Read("ProjectedBattleHpLost");
            result["projected_final_turn"] = Read("ProjectedFinalTurn");
        }
        catch { }
    }

    // The settings the agent's policy sets, as CombatSolver holds them now, so the caller can see they took.
    private static void AddAgentSolverSettings(Type settings, Dictionary<string, object?> result)
    {
        try
        {
            object? current = settings.GetProperty("Current", AgentSolverStatic)?.GetValue(null);
            if (current == null) return;
            object? Read(string name) => current.GetType().GetProperty(name)?.GetValue(current);
            result["solver_settings"] = new Dictionary<string, object?>
            {
                ["online_statistics"] = Read("OnlineStatisticsEnabled"),
                ["automatic_calculation"] = Read("AutomaticCalculationEnabled"),
                ["auto_enable_full_auto"] = Read("AutoEnableFullAuto"),
                ["predict_potion_reward"] = Read("PredictPotionReward"),
                ["max_combat_solve_seconds"] = Read("MaxCombatSolveSeconds"),
                ["use_rust_combat_kernel"] = Read("UseRustCombatKernel"),
                ["potion_hp_threshold_overrides"] = Read("PotionHpThresholdOverrides"),
                ["act_transition_boss_hp_strategy"] = Read("ActTransitionBossHpStrategy")?.ToString(),
                ["final_boss_hp_strategy"] = Read("FinalBossHpStrategy")?.ToString()
            };
        }
        catch { }
    }

    // Merge a JSON object of CombatSolver settings, by the names its own settings file uses, into the settings in
    // use. The merged settings go through CombatSolver's own reader and validation, exactly as its settings file
    // does at start, and apply from its next search. A name this CombatSolver build does not have is refused.
    private static void ApplyAgentSolverPolicy(Assembly assembly, Type settings, Type controller, string packed)
    {
        string text = packed.Trim().Replace('-', '+').Replace('_', '/');
        text = text.PadRight(text.Length + (4 - text.Length % 4) % 4, '=');
        var patch = JsonNode.Parse(Encoding.UTF8.GetString(Convert.FromBase64String(text))) as JsonObject
                    ?? throw new InvalidOperationException("the policy is not a JSON object");
        var dataType = assembly.GetType("CombatSolver.SolverSettingsData", true)!;
        var options = settings.GetField("JsonOptions", AgentSolverStatic)?.GetValue(null) as JsonSerializerOptions
                      ?? throw new MissingMemberException("SolverSettings.JsonOptions");
        object current = settings.GetProperty("Current", AgentSolverStatic)?.GetValue(null)
                         ?? throw new MissingMemberException("SolverSettings.Current");
        var known = dataType.GetProperties(BindingFlags.Public | BindingFlags.Instance)
            .Select(p => options.PropertyNamingPolicy?.ConvertName(p.Name) ?? p.Name).ToHashSet(StringComparer.Ordinal);
        var unknown = patch.Select(pair => pair.Key).Where(name => !known.Contains(name)).ToList();
        if (unknown.Count > 0)
            throw new InvalidOperationException("this CombatSolver build has no setting named " + string.Join(", ", unknown));
        var merged = JsonSerializer.SerializeToNode(current, dataType, options) as JsonObject
                     ?? throw new InvalidOperationException("CombatSolver's settings did not serialize to an object");
        foreach (var pair in patch) merged[pair.Key] = pair.Value?.DeepClone();
        object data = JsonSerializer.Deserialize(merged.ToJsonString(), dataType, options)
                      ?? throw new InvalidOperationException("the merged settings read back as null");
        (settings.GetMethod("Update", AgentSolverStatic) ?? throw new MissingMemberException("SolverSettings.Update"))
            .Invoke(null, new[] { data });
        object snapshot = (settings.GetMethod("Capture", AgentSolverStatic)
                           ?? throw new MissingMemberException("SolverSettings.Capture")).Invoke(null, null)!;
        (controller.GetMethod("ApplyPersistentSettings", AgentSolverStatic)
         ?? throw new MissingMemberException("SolverController.ApplyPersistentSettings")).Invoke(null, new[] { snapshot });
    }
}
