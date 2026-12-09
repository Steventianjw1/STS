"""The interface process: panels, game window, health checks and the session thread.

Started by ``sts-agent ui`` (``./start``). By default the game and the panels are one
window: the frame host shows this interface's page and holds the game window
inside it (``windows.find_frame_host``). A game that is already open is adopted and gets
its window back when the window is closed; otherwise the game is started inside the
window, and closing the window closes the game. Closing the window ends the interface.
Without the host, or with ``[ui].single_window = false``, separate panel windows are
tiled around the game window as before.

Opened by ``sts-agent ui`` it never plays by itself: a run starts
when "Continue run" or "New run" is pressed, in a worker thread that runs the same
``run_llm_session`` as the command line, with the hub attached as its hooks. A new run is a
standard run at an ascension level or a Dread run (``game.modes``), and with "Rotating
streak" ticked the thread goes on to the next character after every win (``ui.streak``).
Health checks only read (``GET /`` on the mod, the Autobattle status command, a
process listing); they never read the game state, because a state read can open a
shop or a chest inside the mod.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import threading
import time
import webbrowser
from pathlib import Path

from .. import cli
from ..config import save_llm_setting
from ..env import load_env
from ..game import builds, game_pin, modes
from ..game.autobattle import CombatSolverAutobattle
from ..game.client import GameClient, GameClientError, parse_mod_version
from ..llm import API_KEY_ENV
from ..game.startup import CHARACTERS, RunStartup, StartupError, ascension_level, character_id
from . import windows
from .hub import UiHub
from .streak import MAX_CONTINUES, RESULTS, Streak
from .server import UiServer

TITLES = {"controls": "STS Agent · Controls", "log": "STS Agent · Combat log", "side": "STS Agent · Run"}


class UiApp:
    def __init__(self, cfg, client, *, launch_game: bool = True, open_panels: bool = True, autostart=None,
                 setup_timeout_s: float | None = None, config_path=None, env_path=".env"):
        self.cfg, self.client = cfg, client
        self.launch_game, self.open_panels = launch_game, open_panels
        # ``sts-agent start-run``: ("new", character, ascension[, run mode, streak]) begins that run once the
        # game is up.
        self.autostart, self.setup_timeout_s = autostart, setup_timeout_s
        # Where the model selector saves its choice, and the file a key added while the window is open is read from.
        self.config_path, self.env_path = config_path, env_path
        self._models = {cfg.llm.provider: cfg.llm.model}   # the model each provider was last given
        self._replacing = None         # build of a game being closed to make room for the pinned one
        self.hub = UiHub()
        # Health checks use their own client so they never share a connection with the session.
        self.probe = GameClient(cfg.base_url, cfg.read_timeout_s, cfg.action_timeout_s)
        self.server: UiServer | None = None
        self.layout: dict | None = None
        self._quit = threading.Event()
        self._session: threading.Thread | None = None
        self._streak_stop = threading.Event()   # Stop was pressed: a rotating streak starts no further run
        self._lock = threading.Lock()
        self._placed = None            # (window handle, time placed, confirmed)
        self._build_ok_for = None      # mod greeting the build check was made for
        self.frame_exe: str | None = None   # frame host; None = tiled panel windows
        self._frame = None             # the frame host process showing the single window
        self._frame_hwnd = None
        self._frame_attached = False   # True: it adopted a running game; False: it waits for one started inside it
        self._frame_lock = threading.Lock()
        self._outside_since = None     # when a game window outside the single window was first seen
        self._booting = False

    # ------------------------------------------------------------------ lifecycle
    def run(self) -> int:
        self.server = UiServer(self.hub, self.command, self.cfg.ui.port)
        self.server.start()
        if self.open_panels and self.cfg.ui.single_window:
            # The host is a window of its own, not part of the game or of any mod: one copy beside the saved
            # game copies serves every build.
            self.frame_exe = windows.find_frame_host(
                self.cfg.pinned_game_dir, game_pin.frozen_copy(self.cfg.pinned_game_dir),
                *(Path(self.cfg.pinned_game_dir) / key for key in builds.BUILDS))
            if self.frame_exe is None and windows.WINDOWS:
                print(f"interface: no frame host ({windows.FRAME_HOST}) under {self.cfg.pinned_game_dir}; "
                      "using separate panel windows")
        area = None if self.frame_exe else windows.work_area()
        self.layout = windows.compute_layout(area, self.cfg.ui.game_fraction) if area else None
        self.hub.info = {**self._model_info(), "autobattle": self.cfg.autobattle.enabled,
                         "providers": [{"id": key, "label": label} for key, label in cli.PROVIDER_LABELS.items()],
                         "characters": list(CHARACTERS), "build": game_pin.PINNED_GAME_BUILD,
                         "live_thinking": bool(self.cfg.ui.live_thinking),
                         "tiled": self.layout is not None, "single_window": self.frame_exe is not None}
        self._check_model()
        if not self.cfg.autobattle.enabled:
            self.hub.set_health("autobattle", "off", "disabled: the model plays the fights")
        self.hub.set_health("evidence", "unknown" if self.cfg.expert_stats.enabled else "off",
                            "checked at the first decision that uses it" if self.cfg.expert_stats.enabled
                            else "disabled in the configuration")
        print(f"interface: {self.server.url('all')}")
        if self.frame_exe:
            self._booting = self.launch_game
            threading.Thread(target=self._boot_frame, name="ui-frame", daemon=True).start()
        else:
            if self.open_panels:
                self._open_panels()
            if self.launch_game or self.autostart:
                threading.Thread(target=self._boot, name="ui-game", daemon=True).start()
        threading.Thread(target=self._health_loop, name="ui-health", daemon=True).start()
        print("interface: running. " + ("The run starts by itself; " if self.autostart else
                                        "Start a run from the control bar; ")
              + ("close the window or " if self.frame_exe else "") + "press Ctrl+C here to close.")
        try:
            while not self._quit.wait(0.5):
                pass
        except KeyboardInterrupt:
            pass
        self._shutdown()
        return 0

    def _shutdown(self):
        self._streak_stop.set()
        session = self._session
        if session is not None and session.is_alive():
            self.hub.request_stop()
            print("interface: waiting for the session to stop after its current step (Ctrl+C again to leave now)")
            try:
                session.join(timeout=300)
            except KeyboardInterrupt:
                pass
            if session.is_alive() and self.cfg.autobattle.enabled:
                try:   # do not leave Autobattle playing a fight nobody is watching
                    CombatSolverAutobattle(self.probe).control("off")
                except GameClientError:
                    pass
        self._close_frame()
        if self.frame_exe is None:
            for marker in TITLES.values():
                windows.close(windows.find_window(marker))
        if self.server is not None:
            self.server.stop()

    # ------------------------------------------------------------------ single window
    def _boot_frame(self):
        """Open the single window; adopt a game that is already open, else start the game inside it."""
        try:
            hwnd = self._game_window()
            if hwnd and self._other_build(hwnd):
                hwnd = None   # never taken into the window: the mod does not load on it (see _replace_other_build)
            self._open_frame((windows.window_pid(hwnd), hwnd) if hwnd else None)
        except OSError as exc:
            self.hub.log(f"interface: could not open the window ({exc})")
            self.hub.set_health("game", "down", f"the window did not open: {exc}")
        self._boot()

    def _open_frame(self, attach=None):
        fraction = min(0.9, max(0.4, float(self.cfg.ui.game_fraction)))
        url = self.server.url("frame", gf=f"{fraction:.3f}")
        with self._frame_lock:
            proc = windows.open_frame(self.frame_exe, url, game_pin.frozen_copy(self.cfg.pinned_game_dir), attach)
            self._frame, self._frame_hwnd, self._frame_attached, self._outside_since = proc, None, bool(attach), None
        threading.Thread(target=self._watch_frame, args=(proc,), name="ui-frame-watch", daemon=True).start()

    def _watch_frame(self, proc):
        """Name the window once it is up; when the user closes it, the interface ends with it."""
        deadline = time.monotonic() + 30.0
        while proc.poll() is None and self._frame is proc and time.monotonic() < deadline:
            hwnd = windows.frame_window(proc.pid)
            if hwnd:
                windows.set_title(hwnd, "STS Agent")
                self._frame_hwnd = hwnd
                windows.minimize_console()
                break
            time.sleep(0.2)
        proc.wait()
        if self._frame is proc and not self._quit.is_set():
            print("interface: the window was closed")
            self._quit.set()

    def _frame_handle(self, wait_s: float = 0.0):
        deadline = time.monotonic() + wait_s
        while True:
            proc = self._frame
            if proc is None or proc.poll() is not None or self._frame_hwnd or time.monotonic() >= deadline:
                return self._frame_hwnd
            time.sleep(0.2)

    def _close_frame(self, wait_s: float = 20.0):
        """Close the single window. An adopted game gets its window back; one started inside is asked to quit."""
        with self._frame_lock:
            proc, hwnd, self._frame, self._frame_hwnd = self._frame, self._frame_hwnd, None, None
        if proc is None or proc.poll() is not None:
            return
        windows.close(hwnd or windows.frame_window(proc.pid))
        try:
            proc.wait(wait_s)
        except subprocess.TimeoutExpired:
            proc.kill()

    def _launch_in_frame(self, copy, log):
        """Launcher for ``game_pin.start_pinned``: the game opens as part of the single window."""
        hwnd = self._frame_handle(wait_s=20.0)
        if hwnd:
            game_pin.launch(copy, log, args=("--wid", str(int(hwnd))))
        else:   # no window to open in: start it normally; the health check adopts its window
            game_pin.launch(copy, log)

    def _check_frame(self):
        proc, frame_hwnd = self._frame, self._frame_hwnd
        if proc is None or proc.poll() is not None:
            self.hub.set_health("game", "down", "the window is not open")
            return
        if windows.embedded_game(frame_hwnd):
            self._outside_since = None
            self.hub.set_health("game", "ok", "inside the STS Agent window")
            return
        outside = self._game_window()
        if not outside:
            self._outside_since = None
            self.hub.set_health("game", "down", "Starting the game…" if self._booting else "The game is not running")
            return
        other = self._other_build(outside)
        if other:   # another build stays outside; starting the pinned game closes it
            self._outside_since = None
            pinned = game_pin.PINNED_GAME_BUILD
            closing = self._replacing or self._booting
            self.hub.set_health("game", "warn" if closing else "down",
                                f"Closing {other[1]} to start {pinned}…" if closing else
                                f"{other[1]} is open, not {pinned}. New run closes it and starts the saved {pinned} copy")
            return
        now = time.monotonic()
        self._outside_since = self._outside_since or now
        self.hub.set_health("game", "warn", "Bringing the game into this window…")
        # A game that opened its own window (started by hand, or it ignored --wid): adopt that window.
        # An adoption in progress gets longer before it is tried again.
        if frame_hwnd and now - self._outside_since >= (15.0 if self._frame_attached else 4.0):
            self.hub.log("interface: adopting the game window")
            self._close_frame(wait_s=5.0)
            self._open_frame((windows.window_pid(outside), outside))

    # ------------------------------------------------------------------ windows
    def _open_panels(self):
        browser = windows.find_browser(self.cfg.ui.browser)
        if browser is None or self.layout is None:
            print("interface: no Edge or Chrome found for separate panel windows; opening one page instead")
            webbrowser.open(self.server.url("all"))
            return
        profile = str(Path(self.cfg.pinned_game_dir).resolve().parent / "ui_browser")
        try:
            for name in TITLES:
                windows.open_panel(browser, self.server.url(name), self.layout[name], profile)
        except OSError as exc:
            print(f"interface: could not open the panel windows ({exc}); opening one page instead")
            webbrowser.open(self.server.url("all"))
            return
        threading.Thread(target=self._place_panels, name="ui-panels", daemon=True).start()

    def _place_panels(self, wait_s: float = 20.0):
        """The browser applies its own remembered sizes; put each window where the layout wants it."""
        deadline, pending = time.monotonic() + wait_s, dict(TITLES)
        while pending and time.monotonic() < deadline and not self._quit.is_set():
            for name, marker in list(pending.items()):
                hwnd = windows.find_window(marker)
                if hwnd and windows.place(hwnd, self.layout[name])[0]:
                    del pending[name]
            time.sleep(0.4)

    def _place_game(self) -> tuple[bool, str]:
        if self.layout is None:
            return False, "window placement needs Windows"
        hwnd = self._game_window()
        if not hwnd:
            self.hub.set_health("game", "down", "the game is not running")
            return False, "the game is not running"
        ok, message = windows.place(hwnd, self.layout["game"])
        self._placed = (hwnd, time.monotonic(), self._placed is not None and self._placed[0] == hwnd)
        self.hub.set_health("game", "ok" if ok else "warn", ("placed " if ok else "not placed: ") + message)
        return ok, message

    def snap(self) -> tuple[bool, str]:
        """Put the game and every panel window back on the layout."""
        if self.frame_exe:
            return False, "The game and the panels are one window; there is nothing to snap"
        if self.layout is None:
            return False, "window placement needs Windows"
        ok, message = self._place_game() if self.cfg.ui.place_game_window else (True, "game window left alone")
        for name, marker in TITLES.items():
            windows.place(windows.find_window(marker), self.layout[name])
        return ok, message

    @staticmethod
    def _game_window():
        """The window of the game the agent drives. The player's own game, open beside it, is passed over:
        it is never taken into the window, placed or closed."""
        def players_own(exe):
            folder = game_pin.install_of(exe) if exe else None
            return folder is not None and game_pin.is_bystander(folder)
        return windows.game_window(skip=players_own)

    def _other_build(self, hwnd):
        """(install folder, build) when the game showing ``hwnd`` is not the pinned build, else None."""
        exe = windows.window_exe(hwnd)
        folder = game_pin.install_of(exe) if exe else None
        build = game_pin.read_build(folder) if folder else None
        return None if folder is None or game_pin.is_pinned(build) else (folder, build or "an unreadable build")

    def _replace_other_build(self, wait_s: float = 45.0):
        """Close an open game that is not the pinned build but holds the mod, so the saved copy can start in
        its place.

        Steam starts whatever it last updated to, and the mod does not load there: left open, that game
        blocks every start. Closing its window is the game's own quit, so it saves as it always does. A game
        of another build without the mod is the player's own (``game_pin.is_bystander``): it is not found
        here and stays open."""
        hwnd = self._game_window()
        other = self._other_build(hwnd) if hwnd else None
        if other is None:
            return
        folder, build = other
        pinned = game_pin.PINNED_GAME_BUILD
        self._replacing = build
        try:
            self.hub.log(f"game: {build} is open from {folder}, but the mod only works on {pinned}; "
                         f"closing it to start the saved {pinned} copy")
            pid = windows.window_pid(hwnd)
            windows.close(hwnd)
            if not windows.wait_exit(pid, wait_s):
                self.hub.log(f"game: {build} did not close. Close it yourself, then start the run again")
        finally:
            self._replacing = None

    def _boot_game(self):
        """Launch the pinned game copy when no game is running, as ``./start`` always did."""
        self._booting = True
        try:
            self._replace_other_build()
            game_pin.start_pinned(self.client, game_dir=self.cfg.game_dir, copy_root=self.cfg.pinned_game_dir,
                                  log=self.hub.log, launcher=self._launcher())
        except (game_pin.GamePinError, GameClientError, OSError) as exc:
            self.hub.log(f"game: {exc}")
            self.hub.set_health("build", "down", str(exc))
        finally:
            self._booting = False

    def _boot(self):
        """Bring the game up, then begin the run the command line asked for. One after the other,
        because both go through the pinned-game gate and only one of them may launch the game."""
        if self.launch_game:
            self._boot_game()
        if self.autostart and not self._quit.is_set():
            _, message = self._start_session(*self.autostart)
            self.hub.log(f"interface: {message}")

    def _launcher(self):
        return self._launch_in_frame if self.frame_exe else game_pin.launch

    # ------------------------------------------------------------------ health
    def _model_info(self) -> dict:
        llm = self.cfg.llm
        return {"provider": llm.provider, "model": llm.model, "effort": cli.provider_effort(self.cfg, llm.provider)}

    def _load_env(self):
        """Read .env again, so a key added while the window is open counts without a restart."""
        try:
            load_env(self.env_path)
        except (OSError, ValueError) as exc:
            self.hub.log(f"interface: {exc}")
        llm = self.cfg.llm
        llm.model = llm.model or cli.default_model(self.cfg, llm.provider)

    def _check_model(self) -> str | None:
        """Set the Model status row; returns what is missing, or None when the model can be called."""
        llm = self.cfg.llm
        key_env = "DEEPSEEK_API_KEY" if llm.provider == "deepseek" else API_KEY_ENV
        sdk = "openai" if llm.provider == "deepseek" else "anthropic"
        problem = (f"unknown provider {llm.provider!r}" if llm.provider not in cli.PROVIDERS else
                   "no model configured (DEEPSEEK_MODEL in .env, or [llm] model)" if not llm.model else
                   f"{key_env} is not set: add it to .env" if not (os.environ.get(key_env) or "").strip() else
                   f"the {sdk} package is not installed (pip install {sdk})"
                   if importlib.util.find_spec(sdk) is None else None)
        self.hub.set_health("model", "down" if problem else "ok",
                            problem or f"{llm.provider}:{llm.model} configured; not called yet")
        return problem

    def _set_provider(self, name) -> tuple[bool, str]:
        """The model selector: the chosen provider plays the next run, and the choice is saved to the config."""
        provider = cli.provider_id(name)
        if provider not in cli.PROVIDERS:
            return False, f"unknown model provider {name!r}"
        llm = self.cfg.llm
        with self._lock:
            if self.hub.session_active() or (self._session is not None and self._session.is_alive()):
                return False, "Stop the session before changing the model"
            self._models[llm.provider] = llm.model
            llm.provider, llm.model = provider, self._models.get(provider)
            self._load_env()
        self.hub.set_info(**self._model_info())
        problem = self._check_model()
        label = f"{cli.PROVIDER_LABELS[provider]} ({llm.model or 'no model'})"
        saved = ""
        try:
            if self.config_path:
                save_llm_setting(self.config_path, "provider", provider)
        except (OSError, ValueError) as exc:
            self.hub.log(f"interface: the model choice was not saved ({exc})")
            saved = " (this launch only: the choice could not be saved)"
        if problem:
            return False, f"{label} selected, but {problem}"
        return True, f"{label} plays the next run{saved}"

    def _health_loop(self):
        last_autobattle = 0.0
        while not self._quit.is_set():
            try:
                self._check_window()
                greeting = self._check_mod()
                if greeting is not None and greeting != self._build_ok_for:
                    self._check_build(greeting)
                if greeting is None:
                    self._build_ok_for = None
                if (self.cfg.autobattle.enabled and greeting is not None and not self.hub.session_active()
                        and time.monotonic() - last_autobattle >= 15.0):
                    last_autobattle = time.monotonic()
                    self._check_autobattle()
            except Exception as exc:   # a failed probe is a status, never a crash of the interface
                self.hub.log(f"interface: health check failed ({type(exc).__name__}: {exc})")
            self._quit.wait(2.0)

    def _check_window(self):
        if self.frame_exe:
            return self._check_frame()
        if self.layout is None:
            self.hub.set_health("game", "unknown", "window placement needs Windows")
            return
        hwnd = self._game_window()
        if not hwnd:
            self._placed = None
            self.hub.set_health("game", "down", "the game is not running")
            return
        if not self.cfg.ui.place_game_window:
            self.hub.set_health("game", "ok", "running; placement is turned off")
            return
        placed = self._placed
        if placed is None or placed[0] != hwnd:
            self._place_game()            # a new game window: place it once
        elif not placed[2] and time.monotonic() - placed[1] >= 6.0:
            self._place_game()            # once more after the game finished starting; then leave it to the user

    def _check_mod(self):
        try:
            greeting = self.probe.hello().get("message")
        except GameClientError:
            self.hub.set_health("mod", "down", f"no answer at {self.cfg.base_url}")
            return None
        self.hub.set_health("mod", "ok", f"STS2MCP {parse_mod_version(greeting) or 'unknown version'} answering")
        return greeting or ""

    def _check_build(self, greeting):
        try:
            folder = game_pin.require_running()
        except game_pin.GamePinError as exc:
            self.hub.set_health("build", "down", str(exc))
            return
        self._build_ok_for = greeting
        self.hub.set_health("build", "ok", f"{game_pin.PINNED_GAME_BUILD} at {folder}")

    def _check_autobattle(self):
        try:
            status = CombatSolverAutobattle(self.probe).control("status")
        except GameClientError as exc:
            self.hub.set_health("autobattle", "down", str(exc))
            return
        self.hub.autobattle(status)

    # ------------------------------------------------------------------ commands
    def command(self, cmd: str, body: dict) -> tuple[bool, str]:
        hub = self.hub
        if cmd == "pause":
            hub.pause()
            return True, "Pausing after the step in progress"
        if cmd == "resume":
            hub.resume()
            return True, "Resumed"
        if cmd == "step":
            hub.step_once()
            return True, "One decision, then paused again"
        if cmd == "stop":
            # A rotating streak is between two runs for a moment after each one: its thread is what counts.
            if not hub.session_active() and not (self._session is not None and self._session.is_alive()):
                return False, "No session is running"
            self._streak_stop.set()
            hub.request_stop()
            return True, "Stopping after the step in progress"
        if cmd == "continue":
            return self._start_session("continue")
        if cmd == "new_run":
            try:
                character = character_id(str(body.get("character", "")))
                run_mode = modes.parse(body.get("mode"))
                # The game fixes a Dread run's ascension; a standard run is asked for its level.
                ascension = (modes.DREAD_ASCENSION if run_mode == modes.DREAD
                             else ascension_level(str(body.get("ascension", ""))))
            except ValueError as exc:
                return False, str(exc)
            return self._start_session("new", character, ascension, run_mode, body.get("streak") is True)
        if cmd == "provider":
            return self._set_provider(body.get("provider"))
        if cmd == "snap":
            return self.snap()
        if cmd == "launch":
            threading.Thread(target=self._boot_game, name="ui-game", daemon=True).start()
            return True, "Starting the game"
        if cmd == "traces":
            folder = hub.snapshot()["session"].get("trace_dir") or self.cfg.trace_dir
            try:
                os.startfile(os.path.abspath(folder))   # noqa: S606 - opens the local trace folder in Explorer
            except (OSError, AttributeError) as exc:
                return False, f"cannot open {folder}: {exc}"
            return True, f"Opened {folder}"
        if cmd == "quit":
            self._quit.set()
            return True, "Closing the interface"
        return False, f"unknown command {cmd!r}"

    def _start_session(self, mode, character=None, ascension=None, run_mode=modes.STANDARD,
                       streak=False) -> tuple[bool, str]:
        with self._lock:
            if self.hub.session_active() or (self._session is not None and self._session.is_alive()):
                return False, "A session is already running"
            level = "in Dread mode" if run_mode == modes.DREAD else f"at ascension {ascension}"
            detail = ((f"Starting a rotating streak {level}, {character.title()} first" if streak else
                       f"Starting a new {character.title()} run {level}") if mode == "new"
                      else "Continuing the run that is open in the game")
            self._streak_stop.clear()
            self.hub.set_info(streak=None)
            self.hub.begin_session(mode, detail)
            self._session = threading.Thread(target=self._run_session,
                                             args=(mode, character, ascension, run_mode, streak),
                                             name="agent-session", daemon=True)
            self._session.start()
            return True, detail

    def _new_run(self, character, ascension, run_mode):
        """Bring the pinned game up and set a new run up to Neow's options, abandoning the one that is open."""
        cfg, client, hub = self.cfg, self.client, self.hub
        self._replace_other_build()
        game_pin.start_pinned(client, game_dir=cfg.game_dir, copy_root=cfg.pinned_game_dir, log=hub.log,
                              launcher=self._launcher())
        if cfg.autobattle.enabled:
            CombatSolverAutobattle(client).control("off")
        timeout = {"timeout_s": self.setup_timeout_s} if self.setup_timeout_s else {}
        RunStartup(client, poll_interval_s=cfg.limits.poll_interval_s, log=hub.log,
                   **timeout).start(character, ascension, run_mode)

    def _stopped(self) -> bool:
        return self._streak_stop.is_set() or self.hub.stop_requested() or self._quit.is_set()

    def _run_streak(self, model, character, ascension, run_mode):
        """Play run after run, the next character after every win, until one is lost or Stop is pressed."""
        hub, cfg, client = self.hub, self.cfg, self.client
        streak = Streak(character, ascension, run_mode, cfg.trace_dir)
        try:
            while True:
                who, number = streak.character(), len(streak.runs) + 1
                hub.set_info(streak=streak.status("playing"))
                if streak.runs:     # the first run's session was begun when the streak was started
                    hub.begin_session("new", f"Streak run {number}: starting {who.title()} {streak.label}")
                    if self._streak_stop.is_set() or self._quit.is_set():   # Stop came in between two runs
                        break
                hub.log(f"streak: run {number}, {who.title()} {streak.label} ({streak.wins} won so far)")
                started, sessions, result = time.time(), [], "unfinished"
                self._new_run(who, ascension, run_mode)
                run_id = cli._versions(client)[1]
                for attempt in range(MAX_CONTINUES + 1):
                    if attempt:     # a stop that did not end the run: go on with the same run
                        hub.begin_session("continue", f"Streak run {number}: continuing {who.title()} after a stop "
                                                      f"({attempt} of {MAX_CONTINUES})")
                        client.hello()
                        game_pin.require_running()
                    cli.run_llm_session(cfg, client, model, "play-run", log=hub.log, hooks=hub)
                    session = hub.snapshot()["session"]
                    reason = session.get("stop_reason")
                    sessions.append({"stop_reason": reason, "detail": str(session.get("detail"))[:300],
                                     "trace": Path(session["trace_dir"]).name if session.get("trace_dir") else None})
                    if reason in RESULTS:
                        result = RESULTS[reason]
                        break
                    if self._stopped():
                        result = "stopped"
                        break
                streak.add(who, result, run_id, started, sessions)
                hub.log(f"streak: {who.title()} {streak.label} {result}; {streak.wins} won in a row")
                if result != "won" or self._stopped():
                    break
        finally:
            hub.set_info(streak=streak.status("ended"))
        last = streak.runs[-1]
        hub.set_session("stopped", f"Streak ended at {streak.wins} win(s): {last['character'].title()} "
                                   f"{streak.label} {last['result']}. Record: {streak.record}")

    def _run_session(self, mode, character, ascension, run_mode=modes.STANDARD, streak=False):
        hub, cfg, client = self.hub, self.cfg, self.client
        try:
            self._load_env()
            model = cli._build_model(cfg)   # fails before anything touches the game
            if mode == "new" and streak:
                return self._run_streak(model, character, ascension, run_mode)
            if mode == "new":
                self._new_run(character, ascension, run_mode)
            else:
                client.hello()
                game_pin.require_running()   # never act on a build the mod and Autobattle do not support
            cli.run_llm_session(cfg, client, model, "play-run", log=hub.log, hooks=hub)
        except (cli.SetupError, StartupError, game_pin.GamePinError, GameClientError, OSError, ValueError) as exc:
            hub.log(f"session: {exc}")
            hub.set_session("error", str(exc)[:300])
        except Exception as exc:   # the session already closed its trace; show why it ended
            hub.log(f"session crashed: {type(exc).__name__}: {exc}")
            hub.set_session("error", f"{type(exc).__name__}: {exc}"[:300])
        finally:
            if hub.session_active():
                hub.set_session("stopped", "The session ended")
