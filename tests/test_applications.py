"""My applications: the job description in the drawer (for interviews), read from what was archived."""
import pytest
from fastapi.testclient import TestClient

from jobgambit.core import boards
from jobgambit.core.data import db


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBGAMBIT_HOME", str(tmp_path))
    from jobgambit.app import server
    return TestClient(server.app, base_url="http://127.0.0.1", headers={"x-token": server.TOKEN})


def test_the_apply_page_asks_how_many_applied_once_a_day(client, monkeypatch):
    """One request when the Apply page opens a LinkedIn posting; the answer is kept for a day; LinkedIn switched off in
    Settings: never asked."""
    from datetime import date
    from jobgambit.core import profile as pf
    asked = []
    monkeypatch.setattr(boards, "applicants",
                        lambda url: asked.append(url) or {"n": 39, "text": "39 applicants", "at": date.today().isoformat()})
    with db() as con:
        con.execute("insert into jobs(key, title, url, status, data) values ('k', 'Nurse', 'https://www.linkedin.com/jobs/view/123456', 'new', '{}')")
    assert client.post("/api/jobs/k/applicants").json()["applicants"]["n"] == 39
    client.post("/api/jobs/k/applicants")
    assert len(asked) == 1  # kept for the day
    prefs = pf.read("preferences")
    prefs["sources_off"] = ["linkedin"]
    pf.write("preferences", prefs)
    with db() as con:
        con.execute("update jobs set data='{}' where key='k'")
    assert client.post("/api/jobs/k/applicants").json()["applicants"] is None and len(asked) == 1


def test_a_follow_up_to_an_unknown_address_needs_a_yes(client, monkeypatch, tmp_path):
    """A follow-up goes to an address the application's mails or its posting showed; any other needs the person's yes
    (the page asks first), so a wrong or injected address is never written to by itself."""
    import json
    from jobgambit.core import mail
    sent = []
    monkeypatch.setattr(mail, "configured", lambda: True)
    monkeypatch.setattr(mail, "send", lambda to, subject, body: sent.append(to) or "sent")
    (tmp_path / "applications" / "acme").mkdir(parents=True)
    (tmp_path / "applications" / "acme" / "posting.md").write_text("Questions: jobs@acme.example", encoding="utf-8")
    with db() as con:
        con.execute("insert into applications(id, company, role, status, folder, data) values (1, 'Acme', 'Engineer', 'applied', 'acme', ?)",
                    (json.dumps({"replies": [{"from": "Ana Meier <ana.meier@acme.example>", "subject": "Hi"}]}),))
    say = {"subject": "Following up", "body": "Hello"}
    assert client.post("/api/applications/1/send", json={**say, "to": "jobs@acme.example"}).status_code == 200
    assert client.post("/api/applications/1/send", json={**say, "to": "ANA.MEIER@acme.example"}).status_code == 200
    refused = client.post("/api/applications/1/send", json={**say, "to": "someone@elsewhere.example"})
    assert refused.status_code == 409 and sent == ["jobs@acme.example", "ANA.MEIER@acme.example"]
    assert client.post("/api/applications/1/send", json={**say, "to": "someone@elsewhere.example", "confirm_new": True}).status_code == 200
    assert sent[-1] == "someone@elsewhere.example"


def test_a_skip_can_say_why(client):
    """A skip stores no reason, so the score could never learn from it: one click on the toast now says why (never
    required)."""
    import json
    with db() as con:
        con.execute("insert into jobs(key, title, status, data) values ('k', 'Nurse', 'new', '{}')")
    assert client.put("/api/jobs/k/status", json={"status": "skipped"}).json() == {"ok": True}
    assert client.put("/api/jobs/k/status", json={"status": "skipped", "reason": "nonsense"}).status_code == 422
    client.put("/api/jobs/k/status", json={"status": "skipped", "reason": "language"})
    with db() as con:
        status, data = con.execute("select status, data from jobs where key='k'").fetchone()
    assert status == "skipped" and json.loads(data)["skip"]["reason"] == "language"


def test_the_drawer_shows_the_posting_it_was_written_for(client, tmp_path):
    (tmp_path / "applications" / "a1").mkdir(parents=True)
    (tmp_path / "applications" / "a1" / "posting.md").write_text("# Nurse at Acme\n- URL: https://acme.example/1\n\nNight shifts on ward 3.",
                                                                  encoding="utf-8")
    (tmp_path / "jobs" / "desc").mkdir(parents=True)
    (tmp_path / "jobs" / "desc" / "k2.txt").write_text("Data Engineer, Python and SQL.", encoding="utf-8")
    with db() as con:
        con.execute("insert into applications(id, company, role, status, folder) values (1, 'Acme', 'Nurse', 'interview', 'a1')")
        con.execute("insert into applications(id, company, role, status, job_key) values (2, 'Beta', 'Data Engineer', 'offer', 'k2')")
        con.execute("insert into applications(id, company, role, status) values (3, 'Gamma', 'Cook', 'interview')")
    assert client.get("/api/applications/1/posting").json()["text"] == "Night shifts on ward 3."  # the archive's own header left out
    assert client.get("/api/applications/2/posting").json()["text"] == "Data Engineer, Python and SQL."
    assert client.get("/api/applications/3/posting").json()["text"] == ""  # nothing archived: the drawer says so
    assert client.get("/api/applications/99/posting").status_code == 404


def test_the_posting_reads_as_text_not_markdown(client, tmp_path):
    (tmp_path / "applications" / "a1").mkdir(parents=True)
    (tmp_path / "applications" / "a1" / "posting.md").write_text(
        "# Nurse at Acme\n- URL: x\n\n## Your tasks\n- **Night** shifts\n### Profile\nC# and 3 # signs", encoding="utf-8")
    with db() as con:
        con.execute("insert into applications(id, company, role, status, folder) values (1, 'Acme', 'Nurse', 'interview', 'a1')")
    assert client.get("/api/applications/1/posting").json()["text"] == "Your tasks\n- Night shifts\nProfile\nC# and 3 # signs"


def test_a_status_set_by_hand_keeps_its_day(client):
    """Closed is sorted by when an application closed: a status set by hand has no reply to date it, so it keeps the day."""
    import json
    from datetime import date
    with db() as con:
        con.execute("insert into applications(id, company, role, status, data) values (1, 'Acme', 'Nurse', 'applied', '{}')")
    client.put("/api/applications/1", json={"status": "rejected"})
    with db() as con:
        assert json.loads(con.execute("select data from applications where id=1").fetchone()[0])["status_at"] == date.today().isoformat()


def test_apply_myself_reopens_a_not_sent_application_on_the_apply_page(client, tmp_path):
    """Its saved CV and letter go back into the work folder (the Apply page opens at Documents, no new draft); "I
    applied" there updates the same row. A sent application can't be reopened."""
    from jobgambit.core import apply, posting
    posting.save({"key": "k", "title": "Nurse", "company": "Acme", "url": "https://acme.example/1", "description": "d"})
    w = apply.work("k")
    (w / "Ana_CV_Acme.pdf").write_bytes(b"%PDF")
    apply.dump("k", "fit", {"company": "Acme", "role": "Nurse", "score": 70, "country": "DE"})
    apply.dump("k", "state", {"stage": "ready"})
    app_id = apply.finish("k", "pending", clear=False)["id"]
    assert apply.state("k")["stage"] == "new"  # finish() emptied the work folder
    assert client.post(f"/api/applications/{app_id}/reopen").json()["key"] == "k"
    assert apply.state("k")["stage"] == "ready" and apply.state("k")["files"] == ["Ana_CV_Acme.pdf"]
    apply.finish("k", "applied", "company website")
    with db() as con:
        assert [tuple(r) for r in con.execute("select id, status from applications")] == [(app_id, "applied")]
    assert client.post(f"/api/applications/{app_id}/reopen").status_code == 404
