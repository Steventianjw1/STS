// Dread mode (game v0.113 and later): setting a Dread run up from the main menu, and what the run's
// Dominion is. The game keeps Dread on its own screen (NDreadScreen, a copy of character select with the
// ascension fixed at 10 and a tickbox that starts the game's own character rotation), so the standard
// lobby's options do not reach it.
using System;
using System.Collections.Generic;
using System.Linq;
using Godot;
using MegaCrit.Sts2.Core.Models;
using MegaCrit.Sts2.Core.Models.Characters;
using MegaCrit.Sts2.Core.Models.Dread;
using MegaCrit.Sts2.Core.Multiplayer.Game;
using MegaCrit.Sts2.Core.Nodes.CommonUi;
using MegaCrit.Sts2.Core.Nodes.GodotExtensions;
using MegaCrit.Sts2.Core.Nodes.Screens.CharacterSelect;
using MegaCrit.Sts2.Core.Nodes.Screens.Dread;
using MegaCrit.Sts2.Core.Nodes.Screens.MainMenu;
using MegaCrit.Sts2.Core.Runs;
using MegaCrit.Sts2.Core.Saves;
using MegaCrit.Sts2.Core.Timeline.Epochs;

namespace STS2_MCP;

public static partial class McpMod
{
    private const string AgentDreadPrefix = "agent_dread_";

    private static NDreadScreen? AgentDreadScreen(Node root)
    {
        var screen = FindFirst<NDreadScreen>(root);
        return screen != null && IsNodeVisible(screen) ? screen : null;
    }

    /// What agent_startup_status says about Dread: whether it is unlocked, which of its screens is open,
    /// and whether the game's own rotation is switched on for the run about to start.
    private static void AddAgentDreadStatus(Dictionary<string, object?> status, Node root)
    {
        try
        {
            var submenu = FindFirst<NSingleplayerSubmenu>(root);
            var screen = AgentDreadScreen(root);
            var disclaimer = FindFirst<NDreadInfoDisclaimer>(root);
            var tickbox = screen != null ? FindFirst<NDreadBeginRotationTickbox>(screen) : null;
            status["dread_unlocked"] = SaveManager.Instance.IsEpochRevealed<DreadEpoch>();
            status["singleplayer_submenu"] = submenu != null && IsNodeVisible(submenu);
            status["dread_screen"] = screen != null;
            status["dread_disclaimer"] = disclaimer != null && IsNodeVisible(disclaimer);
            status["dread_rotation_ticked"] = tickbox?.IsTicked;
            status["dread_rotating_run"] = screen?.Lobby?.LocalPlayer.isRotatingDread;
            var manager = RunManager.Instance;
            status["run_game_mode"] = manager.IsInProgress ? manager.DebugOnlyGetState()?.GameMode.ToString() : null;
        }
        catch (Exception ex)
        {
            status["dread_error"] = ex.Message;
        }
    }

    private static Dictionary<string, object?>? ExecuteAgentDreadOption(string option, Node root)
    {
        if (!option.StartsWith(AgentDreadPrefix, StringComparison.Ordinal)) return null;
        if (RunManager.Instance.IsInProgress) return Error("Dread setup requires the main menu");
        string step = option.Substring(AgentDreadPrefix.Length);

        if (step == "open")
        {
            var submenu = FindFirst<NSingleplayerSubmenu>(root);
            if (submenu == null || !IsNodeVisible(submenu)) return Error("Dread is opened from the singleplayer menu");
            if (!SaveManager.Instance.IsEpochRevealed<DreadEpoch>())
                return Error("Dread is not unlocked on this profile (it needs ascension 10 won with every character)");
            return ClickMenuButtonField(submenu, "_dreadButton", "Opening Dread", "Dread is not available");
        }
        if (step == "disclaimer")
        {
            // Shown the first time the Dread screen opens on a profile; nothing else can be clicked under it.
            var disclaimer = FindFirst<NDreadInfoDisclaimer>(root);
            var confirm = disclaimer != null ? FindFirst<NDreadDisclaimerConfirmButton>(disclaimer) : null;
            if (confirm == null || !IsNodeVisible(confirm)) return Error("No Dread notice is open");
            confirm.ForceClick();
            return new Dictionary<string, object?> { ["status"] = "ok", ["message"] = "Dread notice confirmed" };
        }

        var screen = AgentDreadScreen(root);
        if (screen == null || screen.Lobby == null) return Error("The Dread screen is not open");
        if (screen.Lobby.NetService.Type.IsMultiplayer()) return Error("Agent startup requires singleplayer");
        if (step == "back")
            return ClickMenuButtonField(screen, "_backButton", "Going back", "Back button is not available");
        if (step == "embark")
            return ClickMenuButtonField(screen, "_embarkButton", "Embarking on a Dread run", "Embark is not available");
        if (step.StartsWith("select_", StringComparison.Ordinal))
        {
            string character = step.Substring("select_".Length);
            // The run is one character's, chosen by the caller: the game's own rotation (which also plays
            // characters the agent has no strategy for) stays off, whatever the profile last had ticked.
            var tickbox = FindFirst<NDreadBeginRotationTickbox>(screen);
            if (tickbox != null && tickbox.IsTicked) tickbox.ForceToggleTick();
            var button = FindAll<NCharacterSelectButton>(screen).FirstOrDefault(b =>
                b.Visible && b.Character != null && !(b.Character is RotatingCharacter)
                && string.Equals(b.Character.Id.Entry, character, StringComparison.OrdinalIgnoreCase));
            if (button == null) return Error($"{character} is not offered on the Dread screen");
            if (button.IsLocked) return Error($"{character} is locked");
            button.Select();
            return new Dictionary<string, object?> { ["status"] = "ok", ["message"] = $"Selected {character} for Dread" };
        }
        return Error($"Unknown Dread setup option: {option}");
    }

    /// The run's mode on every state, and in a Dread run the Dominion of the act in the game's own words:
    /// the same title, description and extra tooltips the boss icon on the top bar shows. The Dominion is
    /// set by the act's boss (the second one where the act has two) and is lifted for the boss fights.
    private static void AddAgentDreadState(Dictionary<string, object?> result, RunState runState)
    {
        try
        {
            if (result.TryGetValue("run", out var runObj) && runObj is Dictionary<string, object?> run)
                run["game_mode"] = runState.GameMode.ToString();
            if (runState.GameMode != GameMode.Dread) return;
            var act = runState.Act;
            var source = act.SecondBossEncounter ?? act.BossEncounter;
            DominionModel? dominion = source?.GetDominion();
            var dread = new Dictionary<string, object?>
            {
                ["dominion_boss"] = source != null ? SafeGetText(() => source.Title.GetFormattedText()) : null,
                ["dominion_boss_id"] = source?.Id.Entry,
                ["dominion_id"] = dominion?.Id.Entry,
                ["dominion_active"] = runState.Dominion != null,
                ["act_bosses"] = new[] { act.BossEncounter, act.SecondBossEncounter }
                    .Where(e => e != null).Select(e => SafeGetText(() => e!.Title.GetFormattedText())).ToList(),
            };
            if (dominion != null)
            {
                var text = SafeGetText(() => dominion.Description.GetFormattedText());
                dread["dominion_description"] = text != null ? StripRichTextTags(text) : null;
                dread["dominion_tips"] = BuildHoverTips(dominion.ExtraHoverTips);
            }
            result["dread"] = dread;
        }
        catch (Exception ex)
        {
            result["dread"] = new Dictionary<string, object?> { ["error"] = ex.Message };
        }
    }
}
