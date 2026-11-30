import ipaddress
import socket

import pytest
import keyring

from jobgambit.core import render

BLOCKED = set()  # hosts a test tried to look up (listed at the end of the run)


@pytest.fixture(autouse=True, scope="session")
def no_internet():
    """Tests never reach the internet: a lookup of anything but this computer fails (net.public and net.http turn that
    into "unreachable"), and the browser-like client (its own resolver) refuses. A test that fakes the network patches over it."""
    from curl_cffi import requests as browser
    real, real_request = socket.getaddrinfo, browser.request

    def lookup(host, *a, **k):
        name = host.decode() if isinstance(host, bytes) else host
        try:
            local = not name or name == "localhost" or ipaddress.ip_address(name.split("%")[0]).is_loopback
        except ValueError:
            local = False
        if not local:
            BLOCKED.add(name)
            raise socket.gaierror(socket.EAI_NONAME, f"tests never reach the internet: {name}")
        return real(host, *a, **k)

    def request(method, url, *a, **k):
        BLOCKED.add(url)
        raise OSError(f"tests never reach the internet: {url}")
    socket.getaddrinfo, browser.request = lookup, request
    yield
    socket.getaddrinfo, browser.request = real, real_request


def pytest_terminal_summary(terminalreporter):
    if BLOCKED:
        terminalreporter.write_sep("-", f"{len(BLOCKED)} lookups of the internet refused")
        terminalreporter.write_line(", ".join(sorted(BLOCKED)[:50]))


@pytest.fixture(autouse=True)
def memory_password_store(monkeypatch):
    """Even scratch homes must never read or write the user's OS password store."""
    values = {}
    monkeypatch.setattr(keyring, "get_password", lambda service, name: values.get((service, name)))
    monkeypatch.setattr(keyring, "set_password", lambda service, name, value: values.__setitem__((service, name), value))
    monkeypatch.setattr(keyring, "delete_password", lambda service, name: values.pop((service, name), None))


@pytest.fixture(autouse=True)
def no_background_thumbs(monkeypatch):
    """A warm-up thread outliving its test would render into whatever JOBGAMBIT_HOME is set next (or the real one)."""
    monkeypatch.setattr(render, "warm_thumbs", lambda: None)




@pytest.fixture(autouse=True)
def nothing_runs_by_itself(monkeypatch):
    """The skill map is made by the person's AI app (their plan's tokens), and a CV or settings change re-judges the
    postings 20 s later in a thread: tests never start either by themselves (a thread outliving its test would run in
    whatever JOBGAMBIT_HOME is set next). A test that wants them patches them back."""
    from jobgambit.app import settings_api
    from jobgambit.core import ai, skillmap
    monkeypatch.setattr(skillmap, "ask", lambda prompt, agent: (_ for _ in ()).throw(ai.AIError("no AI app in tests")))
    monkeypatch.setattr(settings_api, "refresh_later", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def own_home(tmp_path, monkeypatch):
    """Every test gets its own data folder: nothing (e.g. the AI ledger) ever lands in the person's real one."""
    monkeypatch.setenv("JOBGAMBIT_HOME", str(tmp_path))


@pytest.fixture(autouse=True)
def no_real_tasks_or_notifications(monkeypatch):
    """Tests never create, change or delete this computer's scheduled tasks, and never pop up a notification on it."""
    from jobgambit.core import alerts, scheduler
    tasks = {}
    monkeypatch.setattr(scheduler, "current", lambda: dict(tasks))
    monkeypatch.setattr(scheduler, "_enable", lambda job, at: tasks.__setitem__(job, scheduler.line(job)))
    monkeypatch.setattr(scheduler, "_disable", lambda job: tasks.pop(job, None))
    monkeypatch.setattr(alerts, "desktop", lambda title, body: None)


