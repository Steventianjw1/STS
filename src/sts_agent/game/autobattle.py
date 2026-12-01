"""Native Autobattle bridge: CombatSolver plays a delegated fight, switched on and off from here.

CombatSolver (Torch1230/CombatSolver, MIT) searches the fight from the exact combat state and plays its
route in full-auto. The agent hands it a policy (``configure``) and reads back whether it is playing,
searching or stopped. The agent's mod extension (``mod/McpMod.AgentSolver.cs``) exposes it through STS2MCP's
``menu_select`` action on the game thread; this class only sends those commands. Every answer carries
``combat_in_progress``, ``playing`` (CombatSolver is playing the open fight) and ``armed`` (it is still
switched on and must be switched off between fights).
"""
from __future__ import annotations

import base64
import json

from . import builds
from .client import GameClientError

COMBAT_SOLVER = "combat_solver"
COMMANDS = ("status", "on", "off")
BRIDGE = 2       # autobattle_version the mod extension answers with


class CombatSolverAutobattle:
    """Control CombatSolver's full-auto through STS2MCP's game-thread bridge."""

    engine = COMBAT_SOLVER
    label = "CombatSolver full-auto"
    source = "combat_solver_full_auto"
    # A stopped fight is switched on again this many times before the session gives up. The solver stops by itself
    # after three replans in a row that the live state forced, and switching it on again starts a fresh search.
    rearms = 3

    def __init__(self, client):
        self.client = client

    def _send(self, option: str) -> dict:
        response = self.client.post_action({"action": "menu_select", "option": option})
        body = response.body
        if not response.accepted or not isinstance(body, dict) or body.get("autobattle_version") != BRIDGE:
            raise GameClientError(f"CombatSolver full-auto unavailable: {response.error or body}. Install CombatSolver "
                                  f"{builds.active().solver_release} and the mods it needs in the game copy, and "
                                  "rebuild/install the agent mod extension.")
        body["engine"] = COMBAT_SOLVER
        body["playing"] = bool(body.get("full_auto"))
        body["armed"] = bool(body.get("full_auto"))
        return body

    def control(self, command: str) -> dict:
        if command not in COMMANDS:
            raise ValueError("Unknown Autobattle command")
        return self._send(f"agent_autobattle_{command}")

    def configure(self, policy: dict) -> dict:
        """Merge ``policy`` (CombatSolver settings by their own JSON names) into the running solver's settings.

        It applies from the solver's next search, so it is sent before a fight is switched on. The policy travels
        inside the option text, as URL-safe base64 of its JSON."""
        if not policy:
            return {}
        packed = base64.urlsafe_b64encode(json.dumps(policy, separators=(",", ":")).encode("utf-8")).decode("ascii")
        return self._send("agent_autobattle_policy:" + packed)
