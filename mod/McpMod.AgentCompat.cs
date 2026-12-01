// Members of the game that differ between game builds, read by reflection so one mod source builds
// against STS2 v0.107.1 to v0.114. tools/patch_mod_preview.py points the upstream lines that no longer
// compile at these helpers: StartRunLobby.MaxPlayers and LoadRunLobby.ConnectedPlayerIds (gone in
// v0.111, both in the multiplayer lobby state), and MerchantRoom.GetLocalInventory and
// MerchantEntry.OnTryPurchaseWrapper (moved to RunManager.MerchantSynchronizer and renamed in v0.113).
using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using Godot;
using MegaCrit.Sts2.Core.Entities.Merchant;
using MegaCrit.Sts2.Core.Rooms;
using MegaCrit.Sts2.Core.Runs;

namespace STS2_MCP;

public static partial class McpMod
{
    private const BindingFlags AgentCompatFlags =
        BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;

    // The first readable property or field of the given names; null when the build has none of them.
    private static object? AgentCompatMember(object? target, params string[] names)
    {
        if (target == null) return null;
        var type = target.GetType();
        foreach (var name in names)
        {
            try
            {
                var property = type.GetProperty(name, AgentCompatFlags);
                if (property != null && property.GetIndexParameters().Length == 0) return property.GetValue(target);
                var field = type.GetField(name, AgentCompatFlags);
                if (field != null) return field.GetValue(target);
            }
            catch { }
        }
        return null;
    }

    // StartRunLobby.MaxPlayers exists in v0.107.1 and not in v0.111.0: unknown (null) where it is gone.
    private static object? AgentCompatMaxPlayers(object? lobby) =>
        AgentCompatMember(lobby, "MaxPlayers", "MaxPlayerCount");

    // LoadRunLobby.ConnectedPlayerIds exists in v0.107.1 and not in v0.111.0, whose load lobby lists the
    // players that are back in it as Players. Ids are compared as text so no id type is assumed.
    private static HashSet<string>? AgentCompatConnectedPlayerIds(object? lobby)
    {
        try
        {
            if (AgentCompatMember(lobby, "ConnectedPlayerIds") is IEnumerable ids)
                return new HashSet<string>(ids.Cast<object>().Select(id => id.ToString() ?? ""));
            if (AgentCompatMember(lobby, "Players", "ConnectedPlayers") is IEnumerable players)
                return new HashSet<string>(players.Cast<object>()
                    .Select(player => AgentCompatMember(player, "NetId", "netId", "id", "Id")?.ToString())
                    .Where(id => id != null).Select(id => id!));
        }
        catch { }
        return null;
    }

    // The game's merchant synchronizer (v0.113 on); null on a build that keeps the inventories on the room.
    private static object? AgentCompatMerchantSynchronizer() =>
        AgentCompatMember(RunManager.Instance, "MerchantSynchronizer");

    // The local player's inventory at a merchant: on the room up to v0.111, on the synchronizer from v0.113.
    private static MerchantInventory? AgentCompatLocalInventory(MerchantRoom room)
    {
        try
        {
            var onRoom = room.GetType().GetMethod("GetLocalInventory", AgentCompatFlags, Type.EmptyTypes);
            if (onRoom != null) return onRoom.Invoke(room, null) as MerchantInventory;
            object? sync = AgentCompatMerchantSynchronizer();
            return sync?.GetType().GetMethod("GetLocalInventory", AgentCompatFlags, Type.EmptyTypes)
                ?.Invoke(sync, null) as MerchantInventory;
        }
        catch { return null; }
    }

    // Buy one entry the way the game's own shop does, without waiting for it. From v0.113 an entry of the
    // merchant room is bought through the synchronizer (PurchaseLocalEntry); any other inventory (the fake
    // merchant event) and every older build buy on the entry itself.
    private static void AgentCompatPurchase(MerchantEntry entry, MerchantInventory? inventory)
    {
        object? sync = AgentCompatMerchantSynchronizer();
        var viaSync = sync?.GetType().GetMethod("PurchaseLocalEntry", AgentCompatFlags);
        if (sync != null && viaSync != null)
        {
            object? local = null;
            try { local = sync.GetType().GetMethod("GetLocalInventory", AgentCompatFlags, Type.EmptyTypes)?.Invoke(sync, null); }
            catch { }
            if (local != null && ReferenceEquals(local, inventory))
            {
                viaSync.Invoke(sync, new object[] { entry });
                return;
            }
        }
        var onEntry = entry.GetType().GetMethods(AgentCompatFlags).FirstOrDefault(m =>
            (m.Name == "OnTryPurchaseWrapper" || m.Name == "OnTryPurchaseUnsynchronized") && m.GetParameters().Length == 2)
            ?? throw new MissingMethodException("MerchantEntry has no known purchase method on this game build");
        onEntry.Invoke(entry, new object?[] { inventory, false });
    }

    // The first node under root whose class has this name, found without naming the class at compile time.
    private static Node? AgentCompatFindNode(Node? root, string typeName)
    {
        if (root == null) return null;
        if (root.GetType().Name == typeName) return root;
        foreach (var child in root.GetChildren())
        {
            var found = AgentCompatFindNode(child, typeName);
            if (found != null) return found;
        }
        return null;
    }

    // Calls the first instance method of the given name that takes these arguments; false when the build has none.
    private static bool AgentCompatInvoke(object? target, string name, params object[] args)
    {
        if (target == null) return false;
        try
        {
            var method = target.GetType().GetMethods(AgentCompatFlags).FirstOrDefault(m =>
                m.Name == name && m.GetParameters().Length == args.Length &&
                m.GetParameters().Zip(args, (p, a) => p.ParameterType.IsInstanceOfType(a)).All(ok => ok));
            if (method == null) return false;
            method.Invoke(target, args);
            return true;
        }
        catch (TargetInvocationException) { throw; }
        catch { return false; }
    }
}
