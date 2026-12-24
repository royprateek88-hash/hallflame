"""The Start-menu app list: slow, failed and repeated reads (no real Start menu, nothing launched)."""

import threading
import time

import pytest

from hallflame.executor import actions, startapps


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    for name, value in (("_apps", {}), ("_loading", None), ("_loaded_at", None), ("_patience_at", 0.0)):
        monkeypatch.setattr(startapps, name, value)


def test_slow_read_makes_one_request_wait_once_and_is_never_half_read(monkeypatch):
    go = threading.Event()
    monkeypatch.setattr(startapps, "_read", lambda: go.wait(5) and {"calculator": ("Calculator", "C")})
    t = time.monotonic()
    for _ in range(4):
        assert startapps.all_apps(0.2) == {}
    assert time.monotonic() - t < 0.5
    done = startapps._loading
    go.set()
    assert done.wait(2)
    assert startapps.lookup("calculator") == ("Calculator", "C")


def test_failed_read_is_tried_again(monkeypatch):
    results = [OSError("shell busy"), {"calculator": ("Calculator", "C")}]

    def read():
        r = results.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(startapps, "_read", read)
    assert startapps.all_apps(2) == {}
    assert "calculator" in startapps.all_apps(2)


def test_only_one_read_at_a_time(monkeypatch):
    go, calls = threading.Event(), []
    monkeypatch.setattr(startapps, "_read", lambda: (calls.append(1), go.wait(5), {"a": ("A", "1")})[2])
    startapps.warm()
    startapps.warm()
    threading.Timer(0.1, go.set).start()
    assert startapps.all_apps(2) == {"a": ("A", "1")}
    startapps.warm()
    assert len(calls) == 1


def test_newly_installed_app_is_found_without_a_restart(monkeypatch):
    menu = {"a": ("A", "1")}
    monkeypatch.setattr(startapps, "_read", lambda: dict(menu))
    startapps.all_apps(2)
    menu["zorbit player"] = ("Zorbit Player", "Z")
    assert not startapps.refresh(), "just read: an unknown name must not cost another read"
    monkeypatch.setattr(startapps, "_loaded_at", time.monotonic() - 60)
    launched = []
    monkeypatch.setattr(actions, "find_running", lambda name: None)
    real = actions._resolve_app
    monkeypatch.setattr(actions, "_resolve_app", lambda n: launched.append(real(n)))  # resolves, never launches
    assert "no app called" in actions.open_app("zorbit player")
    assert launched[0] is None and launched[1][0].endswith("Z")
