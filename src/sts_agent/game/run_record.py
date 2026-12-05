"""The game's own record of a finished run.

The game writes one file per finished run, ``<user data>/steam/<account>/[modded/]profile<n>/saves/history/
<start time>.run``, when the run ends: at the death, or when the last boss of the last act dies (seen live
2026-12-02, run 1796144854: written seven seconds before the game-over screen came up). The mod's run id is
``[modded:]profile<n>:<start time>``, so it names the file. The record's ``win`` is the game's own word on how
the run ended, which the game-over screen does not give: the mod reports 0 HP and "Run ended." there for a run
that was won too (traces/20261201T170740Z-f498cd).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

USER_DIR = "SlayTheSpire2"      # the folder under %APPDATA% the agent's game keeps its data in


def path(run_id) -> Path | None:
    """The record file for a mod run id; None when the id is not the mod's or no such file exists."""
    parts = str(run_id or "").split(":")
    root = os.environ.get("APPDATA")
    if not root or len(parts) < 2 or not parts[-1].isdigit() or not all(p.isalnum() for p in parts):
        return None
    found = sorted((Path(root) / USER_DIR / "steam").glob("*/" + "/".join(parts[:-1])
                                                           + f"/saves/history/{parts[-1]}.run"))
    return found[0] if found else None


def read(run_id) -> dict | None:
    """The record as the game wrote it; None when there is none or it cannot be read."""
    file = path(run_id)
    if file is None:
        return None
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def won(run_id) -> bool | None:
    """Whether the game recorded the run as won; None when it has no record of it."""
    win = (read(run_id) or {}).get("win")
    return win if isinstance(win, bool) else None
