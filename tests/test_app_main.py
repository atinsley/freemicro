"""FreeMicro.app's entry point: argument routing and the child's argv."""

from __future__ import annotations

import sys

from freemicro import app_main


def test_daemon_flag_runs_the_daemon(monkeypatch):
    seen = []
    from freemicro import cli

    monkeypatch.setattr(cli, "main", lambda argv: seen.append(argv) or 0)
    monkeypatch.setattr(app_main, "exit_with_parent", lambda: None)
    assert app_main.main(["--daemon"]) == 0
    assert app_main.main(["--cli", "doctor", "--json"]) == 0
    assert seen == [["daemon", "run"], ["doctor", "--json"]]


def test_finder_psn_argument_is_ignored(monkeypatch):
    monkeypatch.setattr(app_main, "run_app", lambda: 7)
    assert app_main.main(["-psn_0_12345"]) == 7


def test_unknown_arguments_are_refused():
    assert app_main.main(["--frobnicate"]) == 2


def test_service_argv_bundled_and_from_source():
    assert app_main.service_argv("/A/FreeMicro.app/Contents/MacOS/FreeMicro") == [
        "/A/FreeMicro.app/Contents/MacOS/FreeMicro", "--daemon",
    ]
    assert app_main.service_argv(None) == [
        sys.executable, "-m", "freemicro.app_main", "--daemon",
    ]


def test_running_from_source_is_not_a_bundle():
    assert app_main.bundle_executable() is None
