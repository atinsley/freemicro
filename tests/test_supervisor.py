"""The app's pad-service supervisor, driven with a fake process and clock."""

from __future__ import annotations

import subprocess

from freemicro.menubar import supervisor as sv


class FakeChild:
    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.code = None
        self.signals = []

    def poll(self):
        return self.code

    def send_signal(self, sig):
        self.signals.append(sig)
        self.code = -sig

    def wait(self, timeout=None):
        return self.code

    def kill(self):
        self.code = -9


class Harness:
    def __init__(self) -> None:
        self.now = 0.0
        self.children = []
        self.sup = sv.Supervisor(["daemon"], popen=self.popen, clock=lambda: self.now)

    def popen(self, argv, **kwargs):
        assert kwargs["start_new_session"] is True
        assert kwargs["stderr"] is subprocess.STDOUT
        child = FakeChild(100 + len(self.children))
        self.children.append(child)
        return child

    def crash(self, code=1):
        self.children[-1].code = code


def test_start_spawns_once():
    h = Harness()
    h.sup.start(watch=False)
    h.sup.start(watch=False)
    assert len(h.children) == 1
    assert h.sup.running and h.sup.pid == 100


def test_crash_restarts_with_doubling_backoff():
    h = Harness()
    h.sup.start(watch=False)
    h.crash()
    h.sup.check()  # notices the exit
    assert not h.sup.running and h.sup.last_exit == 1
    h.now += 0.9
    h.sup.check()
    assert len(h.children) == 1  # backoff not yet elapsed
    h.now += 0.2
    h.sup.check()
    assert len(h.children) == 2
    h.crash()
    h.sup.check()
    h.now += 1.5
    h.sup.check()
    assert len(h.children) == 2  # second backoff is 2s
    h.now += 0.6
    h.sup.check()
    assert len(h.children) == 3


def test_backoff_resets_after_a_healthy_run():
    h = Harness()
    h.sup.start(watch=False)
    for _ in range(4):
        h.crash()
        h.sup.check()
        h.now += 100
        h.sup.check()
    h.now += sv.HEALTHY_AFTER + 1
    h.sup.check()
    h.crash()
    h.sup.check()
    h.now += sv.BACKOFF_START + 0.01
    h.sup.check()
    assert h.sup.running


def test_backoff_is_capped():
    h = Harness()
    h.sup.start(watch=False)
    for _ in range(12):
        h.crash()
        h.sup.check()
        h.now += sv.BACKOFF_CAP
        h.sup.check()
        assert h.sup.running


def test_pause_stops_without_restarting_and_resume_starts():
    h = Harness()
    h.sup.start(watch=False)
    h.sup.pause()
    assert h.children[0].signals  # SIGTERM sent
    h.now += 1000
    h.sup.check()
    assert len(h.children) == 1 and not h.sup.running and h.sup.paused
    h.sup.resume()
    assert len(h.children) == 2 and h.sup.running


def test_restart_replaces_the_child_now():
    h = Harness()
    h.sup.start(watch=False)
    h.sup.restart()
    assert len(h.children) == 2
    assert h.children[0].signals and h.sup.pid == 101


def test_stop_is_final():
    h = Harness()
    h.sup.start(watch=False)
    h.sup.stop()
    h.now += 1000
    h.sup.check()
    h.sup.resume()
    assert len(h.children) == 1 and not h.sup.running


def test_service_env_puts_homebrew_on_path(monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    env = sv.service_env()
    parts = env["PATH"].split(":")
    assert "/opt/homebrew/bin" in parts and "/usr/bin" in parts
    assert len(parts) == len(set(parts))
