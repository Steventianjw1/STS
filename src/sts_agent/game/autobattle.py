"""Native Autobattle bridge: the mod that plays a delegated fight, switched on and off.

Which mod that is belongs to the game build in use (``builds.active().combat``):

* ``CombatSolverAutobattle``: CombatSolver (Torch1230/CombatSolver, MIT) searches the fight from the exact
  combat state and plays its route in full-auto. The agent hands it a policy (``configure``) and reads back
  whether it is playing, searching or stopped.
* ``MentorAutobattle``: Spire Mentor (tfriedel/spire-mentor, MIT) plays the fight with its advisor, or with
  the agent's own pilot inside that advisor. Nothing else of Mentor is read: no advice, no logs, no card or
  path suggestions.

The agent's mod extension (``mod/McpMod.AgentStartup.cs``, ``mod/McpMod.AgentSolver.cs``) exposes both through
STS2MCP's ``menu_select`` action on the game thread; these classes only send those commands. Every answer
carries the same three fields whichever mod answered: ``combat_in_progress``, ``playing`` (the mod is playing
the open fight) and ``armed`` (it would play, or is still switched on, and must be switched off between fights).
"""
from __future__ import annotations

import base64
import json

from . import builds
from .client import GameClientError

MENTOR, COMBAT_SOLVER = "mentor", "combat_solver"
COMMANDS = ("status", "on", "off", "hold_offers", "ai_pick")
SOLVER_COMMANDS = ("status", "on", "off")
SOLVER_BRIDGE = 2       # autobattle_version the mod extension answers with for CombatSolver (Mentor's bridge is 1)


class MentorAutobattle:
    """Control Spire Mentor's Autobattle through STS2MCP's game-thread bridge."""

    engine = MENTOR
    label = "Spire Mentor Autobattle"
    source = "spire_mentor_autobattle"
    holds_offers = True         # can hold in-fight choose-a-card screens for the model (``offer_handoff``)
    rearms = 0                  # a fight Mentor stops playing is not switched on again

    def __init__(self, client):
        self.client = client

    def control(self, command: str) -> dict:
        """``hold_offers`` makes Mentor hold in-fight choose-a-card screens (its ``pause_on``);
        ``ai_pick`` has Mentor play its own recommendation on the screen it is holding, once."""
        if command not in COMMANDS:
            raise ValueError("Unknown Autobattle command")
        response = self.client.post_action({"action": "menu_select", "option": f"agent_autobattle_{command}"})
        body = response.body
        if not response.accepted or not isinstance(body, dict) or body.get("autobattle_version") != 1:
            raise GameClientError(f"Spire Mentor Autobattle unavailable: {response.error or body}. "
                                  "Rebuild/install the agent mod extension and enable Spire Mentor.")
        body["engine"] = MENTOR
        body["playing"] = bool(body.get("mode") == "Advisor" and body.get("autobattle") and body.get("autoplay"))
        body["armed"] = bool(body.get("mode") != "Off" or body.get("autoplay"))
        return body

    def configure(self, policy: dict) -> dict:
        """Mentor takes no policy from the agent: the pilot inside its advisor reads its own (``pilot.potion_context``)."""
        return {}


class CombatSolverAutobattle:
    """Control CombatSolver's full-auto through STS2MCP's game-thread bridge."""

    engine = COMBAT_SOLVER
    label = "CombatSolver full-auto"
    source = "combat_solver_full_auto"
    holds_offers = False        # the solver plans a fight's card choices itself and plays them on the game's own screens
    # A stopped fight is switched on again this many times before the session gives up. The solver stops by itself
    # after three replans in a row that the live state forced, and switching it on again starts a fresh search.
    rearms = 3

    def __init__(self, client):
        self.client = client

    def _send(self, option: str) -> dict:
        response = self.client.post_action({"action": "menu_select", "option": option})
        body = response.body
        if not response.accepted or not isinstance(body, dict) or body.get("autobattle_version") != SOLVER_BRIDGE:
            raise GameClientError(f"CombatSolver full-auto unavailable: {response.error or body}. Install CombatSolver "
                                  f"{builds.active().solver_release} and the mods it needs in the game copy, and "
                                  "rebuild/install the agent mod extension.")
        body["engine"] = COMBAT_SOLVER
        body["playing"] = bool(body.get("full_auto"))
        body["armed"] = bool(body.get("full_auto"))
        return body

    def control(self, command: str) -> dict:
        if command not in SOLVER_COMMANDS:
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


def for_build(client, build=None):
    """The bridge to the mod that plays delegated fights on ``build`` (the build in use when None)."""
    return (CombatSolverAutobattle if builds.get(build).combat == COMBAT_SOLVER else MentorAutobattle)(client)
