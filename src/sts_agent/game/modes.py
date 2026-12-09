"""Which of the game's run modes a run is played in: a standard run at an ascension level, or Dread.

Dread (game v0.113 and later) is a mode of its own on the game's menu, not an eleventh ascension level: every
ascension 10 modifier, stronger bosses, a Dominion on each act's other fights and one more Ascender's Bane per
act (``evidence.dread``). The agent keeps a second set of strategies for it (``strategic.dread``), read
instead of the standard one while a Dread run is played; either can be started.

A run's mode is read from the run itself where the mod reports it (``run.game_mode``); the mode a run was
started in from the interface covers a mod that does not report it yet.
"""
from __future__ import annotations

STANDARD = "standard"
DREAD = "dread"
MODES = (STANDARD, DREAD)
DREAD_ASCENSION = 10                 # the game starts every Dread run at ascension 10
DREAD_DIFFICULTY = "Dread"           # a run's ``difficulty`` in the facts; a standard run's is "A<level>"

_started = STANDARD


def parse(value) -> str:
    """A mode from what a person or a command wrote: "dread"; "standard", "a10" or nothing for a standard run."""
    text = str(value or "").strip().lower()
    if text in ("", STANDARD, "normal", "ascension") or text.lstrip("a").isdigit():
        return STANDARD
    if text == DREAD:
        return DREAD
    raise ValueError("Mode must be 'standard' or 'dread'.")


def started(mode=None) -> str:
    """The mode of the run most recently started from here; with ``mode`` it is set first."""
    global _started
    if mode is not None:
        _started = parse(mode)
    return _started


def of_game(game_mode) -> str | None:
    """The mode behind the game's own name for it ("Standard", "Dread"); None when the game does not say."""
    if not isinstance(game_mode, str) or not game_mode.strip():
        return None
    return DREAD if game_mode.strip().lower() == DREAD else STANDARD


def of_run(run) -> str:
    """The mode of a run from its facts (``mode``, or a ``difficulty`` that names Dread)."""
    run = run if isinstance(run, dict) else {}
    if run.get("mode") in MODES:
        return run["mode"]
    return DREAD if str(run.get("difficulty") or "").startswith(DREAD_DIFFICULTY) else STANDARD


def is_dread(run) -> bool:
    return of_run(run) == DREAD


def label(mode, ascension=None) -> str:
    return DREAD_DIFFICULTY if mode == DREAD else f"A{ascension}" if ascension is not None else "standard"
