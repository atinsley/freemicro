"""FreeMicro.app's entry point: the menu bar, which runs the pad service itself.

One executable, three ways in:

``FreeMicro``              The app: status item + settings menus, and the pad
                           service supervised as a child process.
``FreeMicro --daemon``     The child: exactly ``freemicro daemon run``.
``FreeMicro --cli ARGS…``  Any ``freemicro`` subcommand, run with the app's own
                           Python - handy for ``doctor`` or ``hook`` inside the
                           bundle.

Run unbundled for development with ``python -m freemicro.app_main``; the child
is then started as ``python -m freemicro.app_main --daemon``.
"""

from __future__ import annotations

import contextlib
import io
import os
import signal
import sys
import threading
import time
from typing import Any

#: CFBundleIdentifier of FreeMicro.app (``[tool.briefcase]`` bundle + app name).
BUNDLE_ID = "com.freemicro.app"


def bundle_executable() -> str | None:
    """The app's own binary when running inside FreeMicro.app, else ``None``.

    Checked by bundle identifier, not by "is there a .app in the path": a
    Homebrew or python.org interpreter runs inside its own ``Python.app``.
    """
    try:
        from freemicro.menubar import cocoa

        if not cocoa.is_available():
            return None
        bundle = cocoa.msg(cocoa.cls("NSBundle"), "mainBundle")
        if cocoa.pystring(cocoa.msg(bundle, "bundleIdentifier")) != BUNDLE_ID:
            return None
        return cocoa.pystring(cocoa.msg(bundle, "executablePath")) or None
    except Exception:  # noqa: BLE001 - "not bundled" is the safe answer
        return None


def service_argv(executable: str | None) -> list[str]:
    """How to start the pad service as our child."""
    if executable:
        return [executable, "--daemon"]
    return [sys.executable, "-m", "freemicro.app_main", "--daemon"]


class AppServices:
    """What the menu bar can do only because it is the app: see ``menubar/app.py``."""

    def __init__(self, executable: str | None) -> None:
        from freemicro import daemon
        from freemicro.menubar.supervisor import Supervisor, service_env

        self.executable = executable
        self.supervisor = Supervisor(
            service_argv(executable), log_path=daemon.log_path(), env=service_env()
        )
        self._window: Any = None
        self._app: Any = None

    # -- lifecycle --------------------------------------------------------

    def start(self) -> None:
        from freemicro import daemon

        migrated = daemon.migrate_from_daemon_agent()["retired"]
        # The old agent started FreeMicro at login. Keep that promise: if we just
        # retired it, the app takes over the job. Only from a real bundle - a
        # login item pointing at a dev checkout's Python would be a trap.
        if migrated and self.executable and not daemon.app_login_item_installed():
            daemon.install_app_login_item(self.executable)
        if migrated:
            print(f"[app] retired {', '.join(migrated)}; the app now runs the pad service")
        daemon.rotate_log()
        if self.executable:
            from freemicro import permissions

            # Requesting is what puts "FreeMicro" in the Input Monitoring and
            # Accessibility lists; checking alone never does. Once granted,
            # this is a silent no-op.
            permissions.request_for_app()
        self.supervisor.start()

    def attach(self, nsapp: Any) -> None:
        self._app = nsapp

    def shutdown(self) -> None:
        if self._window is not None:
            with contextlib.suppress(Exception):
                self._window.close()
        self.supervisor.stop()

    # -- menu actions -----------------------------------------------------

    def restart_service(self) -> None:
        self.supervisor.restart()

    def login_item_installed(self) -> bool:
        from freemicro import daemon

        return daemon.app_login_item_installed()

    def set_login_item(self, enabled: bool) -> None:
        from freemicro import daemon

        if not enabled:
            daemon.remove_app_login_item()
            return
        if not self.executable:
            raise RuntimeError(
                "Open at Login needs the built FreeMicro.app - this copy is running "
                "from source."
            )
        daemon.install_app_login_item(self.executable)

    def open_config_window(self) -> None:
        """Pause the pad service (the editor's preview needs the pad), then show."""
        from freemicro.menubar.config_window import ConfigWindow

        if self._window is None:
            self._window = ConfigWindow(
                self._app,
                on_open=self.supervisor.pause,
                on_close=self.supervisor.resume,
            )
        self._window.show()


def exit_with_parent(poll: float = 2.0) -> None:
    """Stop this process (gracefully) if the app that started it goes away.

    The service runs in its own session so a Ctrl-C aimed at the app does not
    hit it mid-write - which also means nothing kills it if the app is killed
    outright. Being re-parented to launchd is the sign.
    """
    parent = os.getppid()

    def watch() -> None:
        while True:
            time.sleep(poll)
            if os.getppid() != parent:
                os.kill(os.getpid(), signal.SIGTERM)
                return

    threading.Thread(target=watch, name="freemicro-parent-watch", daemon=True).start()


def _interrupt(signum: int, frame: Any) -> None:
    raise KeyboardInterrupt


def run_app() -> int:
    from freemicro.menubar import cocoa
    from freemicro.menubar.app import MenuBarApp, SingleInstance

    if not cocoa.is_available():
        print(cocoa.unavailable_reason(), file=sys.stderr)
        return 2
    instance = SingleInstance()
    if not instance.acquire():
        # Exit 0: launchd's KeepAlive{SuccessfulExit:false} must not relaunch a
        # second copy over and over while the first is happily running.
        print("FreeMicro is already running.", file=sys.stderr)
        return 0
    # Quit from launchd or `kill` should tear down like Quit does: stop the
    # service child, remove the status item.
    signal.signal(signal.SIGTERM, _interrupt)
    services = AppServices(bundle_executable())
    app = MenuBarApp(services=services)
    try:
        services.start()
        return app.run()
    finally:
        services.shutdown()
        instance.release()


def restore_std_streams() -> None:
    """Point ``print`` back at file descriptors 1 and 2.

    The app's embedded Python routes ``sys.stdout``/``sys.stderr`` to the macOS
    system log. That hides every line from the pad-service log file the
    supervisor (and launchd) connected to fds 1 and 2 - so write to the fds.
    """
    for name, fd in (("stdout", 1), ("stderr", 2)):
        stream = getattr(sys, name, None)
        try:
            if stream is not None and stream.fileno() == fd:
                continue
        except (AttributeError, OSError, ValueError, io.UnsupportedOperation):
            pass
        try:
            os.fstat(fd)
        except OSError:
            continue
        setattr(
            sys,
            name,
            io.TextIOWrapper(
                os.fdopen(fd, "wb", closefd=False),
                encoding="utf-8",
                errors="backslashreplace",
                line_buffering=True,
            ),
        )


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if bundle_executable():
        restore_std_streams()
    if args[:1] == ["--daemon"]:
        from freemicro import cli

        exit_with_parent()
        return cli.main(["daemon", "run"])
    if args[:1] == ["--cli"]:
        from freemicro import cli

        return cli.main(args[1:])
    # macOS may pass a -psn_… argument when launched from Finder; ignore it.
    args = [a for a in args if not a.startswith("-psn_")]
    if args:
        print(f"FreeMicro: unknown arguments {' '.join(args)}", file=sys.stderr)
        return 2
    return run_app()


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["AppServices", "bundle_executable", "main", "run_app", "service_argv"]
