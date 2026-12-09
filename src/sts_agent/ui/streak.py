"""A rotating win streak: one run after another, the next character after every win, until a run is lost.

The interface's "Rotating streak" option. The rotation is the agent's own, over the five characters it has a
strategy for, starting from the one chosen for the first run; every run of a streak is played in the same
mode and at the same ascension (``game.modes``). Dread has a rotation of its own in the game, which also plays
a character the agent has no strategy for, so that one stays switched off (the mod unticks it).

A session that stops for another reason than the run ending (a model outage, a limit, an unknown screen) is
continued on the same run a few times before the streak gives up on it. Each finished run is appended as one
line to ``<trace dir>/streak-<date>/runs.jsonl``: who played, how it ended, the sessions it took and the
game's own record of the result.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from ..game import modes, run_record
from ..game.startup import CHARACTERS

MAX_CONTINUES = 4          # further sessions on the same run after a stop that did not end it
RESULTS = {"run_won": "won", "player_defeated": "lost"}     # a session's stop reason -> how the run ended


def rotation(first: str) -> tuple:
    """The five characters in playing order, starting from ``first``."""
    at = CHARACTERS.index(first)
    return CHARACTERS[at:] + CHARACTERS[:at]


class Streak:
    def __init__(self, first: str, ascension: int, mode: str, trace_dir):
        self.order, self.ascension, self.mode = rotation(first), ascension, mode
        self.runs: list[dict] = []
        self.record = Path(trace_dir) / time.strftime("streak-%Y%m%d-%H%M%S") / "runs.jsonl"

    @property
    def wins(self) -> int:
        return sum(1 for run in self.runs if run["result"] == "won")

    @property
    def label(self) -> str:
        return modes.label(self.mode, self.ascension)

    def character(self) -> str:
        """Who plays the next run."""
        return self.order[len(self.runs) % len(self.order)]

    def status(self, state: str) -> dict:
        """What the page shows: ``state`` "playing" or "ended", the wins so far and the run in progress."""
        return {"state": state, "wins": self.wins, "run": len(self.runs) + (1 if state == "playing" else 0),
                "character": self.character() if state == "playing" else None, "mode": self.mode,
                "difficulty": self.label, "record": str(self.record),
                "results": [{"character": run["character"], "result": run["result"]} for run in self.runs]}

    def add(self, character: str, result: str, run_id, started: float, sessions: list) -> dict:
        """Record one run of the streak and append it to the record file. ``result`` is "won", "lost",
        "stopped" (the user stopped it) or "unfinished" (it could not be played to its end)."""
        game = run_record.read(run_id) if run_id else None
        line = {"character": character.lower(), "mode": self.mode, "difficulty": self.label,
                "ascension": self.ascension, "result": result, "run_id": run_id,
                "started": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(started)),
                "wall_s": round(time.time() - started), "sessions": sessions,
                "game": None if game is None else {
                    "win": game.get("win"), "abandoned": game.get("was_abandoned"),
                    "killed_by": str(game.get("killed_by_encounter") or "").split(".", 1)[-1] or None,
                    "run_time_s": game.get("run_time"),
                    "floors_reached": sum(len(act) for act in game.get("map_point_history") or [])}}
        self.runs.append(line)
        try:
            self.record.parent.mkdir(parents=True, exist_ok=True)
            with open(self.record, "a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
        except OSError:
            pass    # the streak goes on without its record file; the traces hold every session
        return line
