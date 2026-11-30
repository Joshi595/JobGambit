"""Hardening from the 0.12 review: only known statuses, example profiles never overwrite a CV, the problem report hides
who you are, practice ids are numbers, a StepStone answer from a private address is dropped."""
from pathlib import Path

import keyring
import pytest
from fastapi.testclient import TestClient

from jobgambit.core import net
from jobgambit.core import profile as pf
from jobgambit.core.data import db


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBGAMBIT_HOME", str(tmp_path))
    store = {}
    monkeypatch.setattr(keyring, "get_password", lambda s, n: store.get((s, n)))
    monkeypatch.setattr(keyring, "set_password", lambda s, n, v: store.__setitem__((s, n), v))
    monkeypatch.setattr(keyring, "delete_password", lambda s, n: store.pop((s, n), None))
    return tmp_path


def client():
    from jobgambit.app import server
    return TestClient(server.app, base_url="http://127.0.0.1", headers={"x-token": server.TOKEN})


def test_job_status_takes_known_statuses_only(home):
    with db() as con:
        con.execute("insert into jobs(key, title, status) values ('k1', 'Nurse', 'new')")
    c = client()
    assert c.put("/api/jobs/k1/status", json={"status": "<b>made up</b>"}).status_code == 422
    assert c.put("/api/jobs/k1/status", json={"status": "shortlisted"}).status_code == 200
    with db() as con:
        assert con.execute("select status from jobs where key='k1'").fetchone()[0] == "shortlisted"


def test_an_example_profile_never_overwrites_a_cv(home):
    c = client()
    assert c.post("/api/example/alex-engineer-de").status_code == 200  # a fresh install may load one
    assert c.post("/api/example/sam-nurse-uk").status_code == 409  # there is a CV now: it stays
    assert pf.profile().basics.name == "Alex Example"


def test_problem_report_hides_who_you_are(home):
    pf.write("profile", {"basics": {"name": "Ada Lovelace", "email": "ada@example.org", "phone": "+44 7700 900123"}})
    (home / "app.log").write_text(f"Ada Lovelace <ada@example.org> +44 7700 900123 opened {Path.home()}\\x\n", encoding="utf-8")
    text = client().get("/api/problem-report").json()["text"]
    for private in ("Ada Lovelace", "ada@example.org", "+44 7700 900123", str(Path.home())):
        assert private not in text


def test_an_unexpected_error_is_a_message_and_lands_in_the_problem_report(home, monkeypatch):
    """No bare "Internal Server Error": any error becomes a message the page shows, its details go to app.log, and
    the problem report carries them with the last AI errors."""
    from jobgambit.app import server
    from jobgambit.core import ai
    c = TestClient(server.app, base_url="http://127.0.0.1", headers={"x-token": server.TOKEN}, raise_server_exceptions=False)
    with monkeypatch.context() as m:
        m.setattr(pf, "read", lambda kind: (_ for _ in ()).throw(PermissionError("master_cv.yaml is open in another program")))
        r = c.get("/api/state")
    assert r.status_code == 500 and "PermissionError: master_cv.yaml is open in another program" in r.json()["detail"]
    assert "Traceback" in (home / "app.log").read_text(encoding="utf-8")
    ai.record("Profile", "", "claude", "", 1.0, "Invalid API key - Please run /login")
    text = client().get("/api/problem-report").json()["text"]
    assert "claude Profile: Invalid API key" in text and "master_cv.yaml is open in another program" in text


def test_practice_ids_are_numbers(home):
    c = client()
    assert c.get("/api/practice/abc").status_code == 404
    assert c.post("/api/practice/abc/generate").status_code == 404
    assert c.post("/api/practice/abc/answer", json={"question": "q", "answer": "a"}).status_code == 404


def test_a_folder_made_private_is_this_users_alone(tmp_path):
    """Current application holds passports and permits; a repo on D:\\ lets every account on the computer change it."""
    import os
    import subprocess
    import sys
    from jobgambit.core import system
    repo = tmp_path / "repo"
    repo.mkdir()
    if sys.platform == "win32":  # like D:\ : every signed-in account may change what's below (S-1-5-11 = Authenticated Users)
        subprocess.run(["icacls", str(repo), "/grant", "*S-1-5-11:(OI)(CI)M"], check=True, capture_output=True)
    folder = repo / "Current application"
    folder.mkdir()
    acl = lambda: subprocess.run(["icacls", str(folder)], capture_output=True, text=True).stdout.replace(str(folder), "")
    if sys.platform == "win32":
        assert "Authenticated Users" in acl()  # inherited before
    system.private(folder)
    if sys.platform == "win32":
        assert os.environ["USERNAME"].lower() in acl().lower()
        assert not any(who in acl() for who in ("Authenticated Users", "BUILTIN\\Users", "Everyone"))
    else:
        assert folder.stat().st_mode & 0o777 == 0o700


def test_update_installs_the_newest_release_never_main(monkeypatch):
    """An update installs a released version (a tag), so one bad push to main never reaches anyone. No tag readable:
    nothing is installed."""
    import sys
    from jobgambit.core import system
    ran = []
    monkeypatch.setattr(system.shutil, "which", lambda name: sys.executable)  # "uv" is there
    monkeypatch.setattr(system.subprocess, "run", lambda cmd, **k: ran.append(cmd) or type("R", (), {"stdout": "ok", "stderr": ""})())
    monkeypatch.setattr(net, "get_json", lambda url, **k: [{"name": "v0.9.0"}, {"name": "v0.12.0"}, {"name": "v0.10.1"}, {"name": "nightly"}])
    system.update()
    assert ran[-1][-1] == "jobgambit @ https://github.com/Joshi595/JobGambit/archive/refs/tags/v0.12.0.zip"
    ran.clear()

    def offline(url, **k):
        raise RuntimeError("HTTP 404")
    monkeypatch.setattr(net, "get_json", offline)
    assert "Nothing was changed" in system.update() and not ran


def test_documents_with_secret_shaped_text_are_blocked(home):
    """An AI with tools (Codex, Antigravity) tricked by a posting could copy a key from this computer into a CV line:
    the PDFs are where it would leave, so the checks stop them there."""
    from jobgambit.core import check
    plain = "Built a shipment tracking service in Python, see linkedin.com/in/alexandra-example-engineer-berlin."
    assert not check.check(plain)["fails"]
    head = "-----BEGIN OPENSSH " + "PRIVATE KEY-----"  # split: the release's own secret scan reads this file too
    for leak in ("Token ghp_" + "a1B2c3D4e5" * 4, head + " b3BlbnNzaC1rZXk",
                 "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl me@pc",
                 "Notes: Q2hhbmdlIHRoaXMgdG8geW91ciBvd24gc2VjcmV0IGtleSBub3c9"):
        assert any("password, key or token" in f for f in check.check(plain + " " + leak)["fails"]), leak


def test_ai_answer_runs_start_in_an_empty_folder(monkeypatch, tmp_path):
    """An answer run never starts inside the app's or the person's folders, so relative paths find nothing. A file given
    to the run (a scanned CV) is the only thing in it."""
    import os
    import sys
    from jobgambit.core import ai
    monkeypatch.setenv("JOBGAMBIT_HOME", str(tmp_path))

    class Looks(ai.Agent):  # says where it started and what it found there
        name = label = "looks"

        def path(self):
            return sys.executable

        def command(self, schema, step="", folder=""):
            return ["-c", "import json, os; print(json.dumps({'cwd': os.getcwd(), 'files': sorted(os.listdir())}))"]
    seen = Looks().run("p", {"type": "object"})
    assert seen["files"] == [] and seen["cwd"] != os.getcwd() and not os.path.exists(seen["cwd"])  # gone afterwards
    assert Looks().run("p", {"type": "object"}, files={"cv.png": b"\x89PNG"})["files"] == ["cv.png"]


def test_a_test_cannot_look_up_a_real_host():
    """Tests never reach the internet (22 Nov: about 205 did real lookups): a lookup of anything but this computer
    fails, so net.http answers "unreachable"; the browser-like client is stubbed too."""
    import socket
    from curl_cffi import requests as browser
    with pytest.raises(socket.gaierror):
        socket.getaddrinfo("example.com", 443)
    assert socket.getaddrinfo("127.0.0.1", 80) and socket.getaddrinfo("localhost", 80)
    assert net.http("https://example.com/")[0] == 0
    with pytest.raises(OSError):
        browser.request("GET", "https://www.stepstone.de/")


def test_a_stepstone_answer_from_a_private_address_is_dropped(monkeypatch):
    from curl_cffi import requests as browser

    class Answer:
        status_code, text, url = 200, "the app's own data", "http://127.0.0.1:8790/api/health"
    monkeypatch.setattr(browser, "request", lambda *a, **k: Answer())
    status, body, _ = net.http("https://www.stepstone.de/jobs/nurse")
    assert status == 0 and body == ""


def test_no_password_store_reads_as_nothing_saved(tmp_path, monkeypatch):
    """Linux without a Secret Service (a minimal desktop, a server, CI): reading a secret says "none saved" instead of
    breaking Needs you and every page that asks whether email is connected."""
    import keyring
    from fastapi.testclient import TestClient
    from keyring.errors import NoKeyringError
    monkeypatch.setenv("JOBGAMBIT_HOME", str(tmp_path))
    monkeypatch.setattr(keyring, "get_password", lambda *a: (_ for _ in ()).throw(NoKeyringError("no backend")))
    from jobgambit.app import server
    from jobgambit.core import secrets
    assert secrets.get("email_password") == "" and secrets.names() == []
    c = TestClient(server.app, base_url="http://127.0.0.1", headers={"x-token": server.TOKEN})
    assert c.get("/api/mail/items").status_code == 200


def test_atomic_write_preserves_the_old_file_on_failure(tmp_path, monkeypatch):
    from jobgambit.core import data
    target = tmp_path / "state.json"
    target.write_text("old", encoding="utf-8")
    monkeypatch.setattr(data.os, "replace", lambda *a: (_ for _ in ()).throw(PermissionError("locked")))
    with pytest.raises(PermissionError):
        data.atomic_write(target, "new")
    assert target.read_text() == "old"
    assert list(tmp_path.iterdir()) == [target]


def test_backup_excludes_launch_credentials_and_logs(home):
    import io
    import zipfile
    from jobgambit.core import system
    for name in ("instance.json", "open.html", "browser-port", "app.log"):
        (home / name).write_text("private", encoding="utf-8")
    pf.write("profile", {"basics": {"name": "Example"}})
    names = zipfile.ZipFile(io.BytesIO(system.backup())).namelist()
    assert "profile/master_cv.yaml" in names
    assert not {"instance.json", "open.html", "browser-port", "app.log"} & set(names)


def test_unexpected_errors_redact_saved_secrets(home, monkeypatch):
    from jobgambit.app import server
    from jobgambit.core import secrets
    secrets.put("email_password", "private-password-777")
    monkeypatch.setattr(pf, "read", lambda kind: (_ for _ in ()).throw(ValueError("private-password-777")))
    c = TestClient(server.app, base_url="http://127.0.0.1", headers={"x-token": server.TOKEN}, raise_server_exceptions=False)
    response = c.get("/api/state")
    assert "private-password-777" not in response.text
    assert "private-password-777" not in (home / "app.log").read_text(encoding="utf-8")


def test_partial_deletion_reports_what_remains(home, monkeypatch):
    (home / "keep.txt").write_text("example", encoding="utf-8")
    unlink = Path.unlink
    def locked(path, *args, **kwargs):
        if path.name == "keep.txt":
            raise PermissionError("locked")
        return unlink(path, *args, **kwargs)
    monkeypatch.setattr(Path, "unlink", locked)
    response = client().post("/api/delete-everything", json={"confirm": "DELETE"})
    assert response.status_code == 200 and not response.json()["ok"]
    assert any(item["path"].endswith("keep.txt") for item in response.json()["remaining"])


def test_failed_secret_deletion_retains_its_index(home, monkeypatch):
    from jobgambit.core import secrets
    secrets.put("example_password", "example-only")
    monkeypatch.setattr(keyring, "delete_password", lambda *a: (_ for _ in ()).throw(keyring.errors.PasswordDeleteError("locked")))
    assert secrets.delete_all() == ["example_password"]
    assert secrets.names() == ["example_password"]


def test_a_backup_is_complete_or_absent(home, monkeypatch):
    """22 Nov a broken zip was left under the final name: a backup is written beside it and only then takes the name, so
    a failure leaves the last good backup (or nothing), never half of one. The mail check's state goes in too (a restore
    without it read two weeks of mail again and sent old interview alerts once more)."""
    import zipfile
    from jobgambit.core import system
    pf.write("profile", {"basics": {"name": "Synthetic"}})
    (home / "mail_state.json").write_text('{"seen": ["<a@x>"]}', encoding="utf-8")
    with db() as con:
        con.execute("insert into jobs(key, title, url, status) values ('k', 'Nurse', 'https://x/1', 'new')")
    target = home.parent / "backup.zip"
    system.backup(target)
    good = target.read_bytes()
    assert {"jobgambit.db", "mail_state.json", "profile/master_cv.yaml"} <= set(zipfile.ZipFile(target).namelist())
    write = zipfile.ZipFile.write
    monkeypatch.setattr(zipfile.ZipFile, "write", lambda self, f, name=None, *a, **k: (_ for _ in ()).throw(OSError("disk full"))
                        if str(name).startswith("profile") else write(self, f, name, *a, **k))
    with pytest.raises(OSError):
        system.backup(target)
    assert target.read_bytes() == good and not list(home.parent.glob("backup.zip.*"))




def test_backup_then_restore_round_trips_a_data_folder(home):
    """There was no restore. It puts a backup back as the data folder, keeps the folder it replaces beside it, carries
    over what a backup leaves out (browser sign-ins, uploads, run logs), and refuses a backup from a newer version."""
    import sqlite3
    from jobgambit.core import system
    pf.write("profile", {"basics": {"name": "Synthetic"}})
    with db() as con:
        con.execute("insert into jobs(key, title, url, status) values ('k', 'Nurse', 'https://x/1', 'new')")
    saved = home.parent / "saved.zip"
    system.backup(saved)
    (home / "browser").mkdir()
    (home / "browser" / "Cookies").write_text("signed in", encoding="utf-8")
    with db() as con:
        con.execute("delete from jobs")
    pf.write("profile", {"basics": {"name": "Changed"}})
    con = None
    __import__("gc").collect()  # db() leaves its connections open until collected: a restore runs with none
    said = system.restore(saved)
    assert "vectors" in said
    with db() as con:
        assert con.execute("select key from jobs").fetchall()[0][0] == "k"
    assert pf.read("profile")["basics"]["name"] == "Synthetic" and (home / "browser" / "Cookies").read_text(encoding="utf-8") == "signed in"
    before = list(home.parent.glob(f"{home.name}.before-restore-*"))
    assert len(before) == 1 and (before[0] / "jobgambit.db").exists()
    newer = home.parent / "newer.zip"
    with db() as con:
        con.execute("pragma user_version = 9999")
    system.backup(newer)
    with db() as con:
        con.execute(f"pragma user_version = {len(__import__('jobgambit.core.data', fromlist=['x']).MIGRATIONS)}")
    con = None
    __import__("gc").collect()
    with pytest.raises(SystemExit, match="newer"):
        system.restore(newer)
    assert sqlite3.connect(home / "jobgambit.db").execute("select count(*) from jobs").fetchone()[0] == 1  # untouched


def test_the_log_keeps_its_history(home):
    """The log wiped itself at 1 MB, history and all: past 1 MB it becomes app.log.1 and a new one starts."""
    import logging
    from jobgambit.app import server
    (home / "app.log").write_text("x" * 1_000_001, encoding="utf-8")
    server.AppLog().emit(logging.LogRecord("jobgambit", logging.INFO, "", 0, "after the turn", None, None))
    assert (home / "app.log.1").stat().st_size == 1_000_001 and "after the turn" in (home / "app.log").read_text(encoding="utf-8")


def test_backup_can_stream_to_a_file(home):
    import zipfile
    from jobgambit.core import system
    pf.write("profile", {"basics": {"name": "Synthetic"}})
    target = home.parent / "streamed.zip"
    system.backup(target)
    with zipfile.ZipFile(target) as archive:
        assert archive.read("profile/master_cv.yaml")
        assert all(info.compress_type == zipfile.ZIP_STORED for info in archive.infolist())
