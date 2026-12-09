// Deterministic singleplayer setup, dispatched on the game's main thread.
using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using Godot;
using MegaCrit.Sts2.Core.Combat;
using MegaCrit.Sts2.Core.Context;
using MegaCrit.Sts2.Core.Multiplayer.Game;
using MegaCrit.Sts2.Core.Nodes.Screens;
using MegaCrit.Sts2.Core.Nodes.Screens.CardSelection;
using MegaCrit.Sts2.Core.Nodes.Screens.CharacterSelect;
using MegaCrit.Sts2.Core.Nodes.Screens.Overlays;
using MegaCrit.Sts2.Core.Runs;

namespace STS2_MCP;

public static partial class McpMod
{
    private static Dictionary<string, object?>? ExecuteAgentStartupOption(string option, Node root)
    {
        if (option is "agent_autobattle_status" or "agent_autobattle_on" or "agent_autobattle_off"
            || option.StartsWith(AgentSolverPolicyPrefix, StringComparison.Ordinal))
        {
            // CombatSolver plays the delegated fights (McpMod.AgentSolver.cs, autobattle_version 2).
            var solver = AgentSolverAssembly();
            return solver != null
                ? ExecuteAgentSolver(option, solver)
                : Error("CombatSolver is not loaded; install and enable it and the mods it needs in this game copy.");
        }
        if (option.StartsWith(AgentDreadPrefix, StringComparison.Ordinal))
            return ExecuteAgentDreadOption(option, root);   // McpMod.AgentDread.cs
        if (option != "agent_startup_status" && option != "agent_abandon_run" &&
            !option.StartsWith("agent_ascension_", StringComparison.Ordinal)) return null;

        var manager = RunManager.Instance;
        var screen = FindFirst<NCharacterSelectScreen>(root);
        var lobby = screen != null && IsNodeVisible(screen) ? screen.Lobby : null;
        // Dread has its own screen with its own lobby (game_mode "Dread"; its run always starts at ascension 10).
        var dreadLobby = AgentDreadScreen(root)?.Lobby;
        var shown = lobby ?? dreadLobby;
        bool multiplayer = (manager.IsInProgress && manager.NetService.Type.IsMultiplayer()) ||
                           (shown != null && shown.NetService.Type.IsMultiplayer());
        if (option == "agent_startup_status")
        {
            var run = manager.IsInProgress ? manager.DebugOnlyGetState() : null;
            var player = run != null ? LocalContext.GetMe(run) : null;
            var status = new Dictionary<string, object?>
            {
                ["status"] = "ok", ["startup_version"] = 1,
                ["multiplayer"] = multiplayer, ["run_in_progress"] = manager.IsInProgress,
                ["run_character"] = player?.Character.Id.Entry,
                ["run_ascension"] = run?.AscensionLevel,
                ["selected_character"] = shown?.LocalPlayer.character?.Id.Entry,
                ["game_mode"] = shown?.GameMode.ToString(),
                ["ascension"] = shown?.Ascension, ["max_ascension"] = shown?.MaxAscension
            };
            AddAgentDreadStatus(status, root);
            return status;
        }
        if (multiplayer) return Error("Agent startup requires singleplayer");
        if (option == "agent_abandon_run")
        {
            if (!manager.IsInProgress) return Error("No active run to abandon");
            if (!manager.IsAbandoned) manager.Abandon();
            return new Dictionary<string, object?> { ["status"] = "ok", ["message"] = "Abandoning active run" };
        }
        if (manager.IsInProgress || lobby == null) return Error("Ascension requires character select");
        if (!int.TryParse(option.Substring("agent_ascension_".Length), out int level) ||
            level < 0 || level > 10 || level > lobby.MaxAscension)
            return Error($"Ascension must be unlocked and between 0 and {Math.Min(10, lobby.MaxAscension)}");
        // By name, so that a build which renamed either one fails here with a message instead of failing
        // the whole mod's compilation: the lobby's own setter first, then the ascension panel's.
        if (!AgentCompatInvoke(lobby, "SyncAscensionChange", level) &&
            !AgentCompatInvoke(AgentCompatFindNode(root, "NAscensionPanel"), "SetAscensionLevel", level))
            return Error("This game build has no known way to set the ascension level");
        // The caller waits until agent_startup_status reports the level, so a setter that lands a frame later is fine.
        return new Dictionary<string, object?> { ["status"] = "ok", ["ascension"] = lobby.Ascension };
    }
}
