"""Whole runs without the game: Spire Mentor's simulator behind the game client's interface.

``client.SimGameClient`` answers ``hello``, ``get_state``, ``post_action`` and ``get_optional`` as the STS2MCP
mod does, from a run played in Spire Mentor's Rust simulator (``sts2_rs``, tfriedel/spire-mentor, MIT). The
decision engine, the planner and the evidence read the same state shapes and send the same actions as against
the game; nothing in them knows which of the two they are talking to. ``fights`` plays the fights the agent
delegates, where the game has CombatSolver.

Everything played here is a simulator result. Nothing here is a live run.
"""
