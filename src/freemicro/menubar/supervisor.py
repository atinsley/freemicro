"""Keep the pad service running as a child of FreeMicro.app.

Inside the app, the pad service (``daemon run``) is no longer a LaunchAgent of
its own: the app starts it, watches it, and restarts it. Two reasons:

* **One identity for macOS privacy.** A process the app spawns is attributed to
  FreeMicro.app, so Accessibility and Input Monitoring are granted once, to
  "FreeMicro", instead of to whichever Python happens to be installed.
* **Two run loops, two processes.** The daemon pumps IOKit's CFRunLoop and the
  menu bar pumps NSApp. Keeping them apart means a pad that wanders out of range
  mid-write can stall or crash the service without freezing the menu.

The supervisor also *pauses* the service while the Configure Pad window is
open, because the editor's live preview needs the pad to itself - the same
one-owner rule ``webui.padlink`` already enforces, just done for you.

Nothing here touches Cocoa, so it is tested with a fake process.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import IO, Any, Callable

#: First restart delay after a crash, doubled each time up to the cap.
BACKOFF_START = 1.0
BACKOFF_CAP = 60.0
#: A child that stayed up this long was healthy; its next crash starts the
#: backoff again from the beginning.
HEALTHY_AFTER = 60.0
#: How long a polite SIGTERM gets before SIGKILL. The daemon's own shutdown
#: (lighting off, close the HID handle) takes well under a second.
STOP_GRACE = 4.0
#: How often the watch thread looks at the child.
POLL_SECONDS = 0.5


Popen = Callable[..., Any]


class Supervisor:
    """Start, watch, restart, pause and stop one child process."""

    def __init__(
        self,
        argv: list[str],
        log_path: Path | None = None,
        env: dict[str, str] | None = None,
        popen: Popen = subprocess.Popen,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.argv = list(argv)
        self.log_path = log_path
        self.env = env
        self._popen = popen
        self._clock = clock
        self._lock = threading.RLock()
        self._child: Any = None
        self._log: IO[bytes] | None = None
        self._started_at = 0.0
        self._backoff = BACKOFF_START
        self._next_start: float | None = None
        self._paused = False
        self._stopped = True
        self._thread: threading.Thread | None = None
        self._wake = threading.Event()
        #: How many times the child has been (re)started. For tests and the log.
        self.starts = 0
        self.last_exit: int | None = None

    # -- state ------------------------------------------------------------

    @property
    def pid(self) -> int | None:
        child = self._child
        return getattr(child, "pid", None) if child is not None else None

    @property
    def running(self) -> bool:
        child = self._child
        return child is not None and child.poll() is None

    @property
    def paused(self) -> bool:
        return self._paused

    # -- control ----------------------------------------------------------

    def start(self, watch: bool = True) -> None:
        """Begin supervising. ``watch=False`` leaves polling to the caller (tests)."""
        with self._lock:
            self._stopped = False
            self._spawn()
        if watch and self._thread is None:
            self._thread = threading.Thread(
                target=self._watch, name="freemicro-supervisor", daemon=True
            )
            self._thread.start()

    def stop(self) -> None:
        """Stop the child for good (app quit)."""
        with self._lock:
            self._stopped = True
            self._next_start = None
            self._terminate()
        self._wake.set()

    def pause(self) -> None:
        """Stop the child until :meth:`resume` - it is not a crash, so no restart."""
        with self._lock:
            self._paused = True
            self._next_start = None
            self._terminate()

    def resume(self) -> None:
        with self._lock:
            if not self._paused:
                return
            self._paused = False
            self._backoff = BACKOFF_START
            if not self._stopped:
                self._spawn()

    def restart(self) -> None:
        """Stop and start now - to pick up new code or a changed environment."""
        with self._lock:
            self._terminate()
            self._backoff = BACKOFF_START
            if not self._stopped and not self._paused:
                self._spawn()

    # -- the watch --------------------------------------------------------

    def check(self) -> None:
        """One look at the child: notice an exit, and restart when it is due."""
        with self._lock:
            if self._stopped or self._paused:
                return
            now = self._clock()
            child = self._child
            if child is not None:
                code = child.poll()
                if code is None:
                    if now - self._started_at >= HEALTHY_AFTER:
                        self._backoff = BACKOFF_START
                    return
                self.last_exit = code
                self._child = None
                self._close_log()
                uptime = now - self._started_at
                if uptime >= HEALTHY_AFTER:
                    self._backoff = BACKOFF_START
                self._next_start = now + self._backoff
                self._backoff = min(self._backoff * 2, BACKOFF_CAP)
                return
            if self._next_start is not None and now >= self._next_start:
                self._spawn()

    def _watch(self) -> None:
        while not self._stopped:
            # The watcher must outlive any one hiccup.
            with contextlib.suppress(Exception):
                self.check()
            self._wake.wait(POLL_SECONDS)
            self._wake.clear()

    # -- plumbing ---------------------------------------------------------

    def _spawn(self) -> None:
        if self._child is not None and self._child.poll() is None:
            return
        self._next_start = None
        stdout: Any = subprocess.DEVNULL
        if self.log_path is not None:
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                self._log = open(self.log_path, "ab")  # noqa: SIM115 - closed in _close_log
                stdout = self._log
            except OSError:
                self._log = None
        self._child = self._popen(
            self.argv,
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=subprocess.STDOUT,
            env=self.env,
            start_new_session=True,
        )
        self._started_at = self._clock()
        self.starts += 1

    def _terminate(self) -> None:
        child, self._child = self._child, None
        if child is not None and child.poll() is None:
            try:
                child.send_signal(signal.SIGTERM)
                child.wait(timeout=STOP_GRACE)
            except subprocess.TimeoutExpired:
                child.kill()
                try:
                    child.wait(timeout=STOP_GRACE)
                except subprocess.TimeoutExpired:
                    pass
            except OSError:
                pass
        if child is not None:
            self.last_exit = child.poll()
        self._close_log()

    def _close_log(self) -> None:
        log, self._log = self._log, None
        if log is not None:
            try:
                log.close()
            except OSError:
                pass


def service_env() -> dict[str, str]:
    """The child's environment: ours, plus the PATH launchd jobs were given.

    An app opened from Finder inherits an almost-empty PATH, and shell-action
    bindings (``open``, ``lsappinfo``, Homebrew tools) need the ordinary one.
    """
    from freemicro import daemon

    env = dict(os.environ)
    extra = daemon._plist_env()
    path = env.get("PATH", "")
    merged = [p for p in extra["PATH"].split(":") if p]
    for part in path.split(":"):
        if part and part not in merged:
            merged.append(part)
    env["PATH"] = ":".join(merged)
    return env


__all__ = ["BACKOFF_CAP", "BACKOFF_START", "HEALTHY_AFTER", "Supervisor", "service_env"]
