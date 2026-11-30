"""The daily audit (core/audit.py): 10 hidden postings a day, drawn at random per group, labelled by the person, and
what the filter hides estimated from the labels."""
import json
from datetime import date, timedelta

from jobgambit.core import audit, rescore
from jobgambit.core import profile as pf
from jobgambit.core.data import db, home

PREFS = {"titles": ["Staff Nurse"], "keywords": {"en": ["Registered Nurse"]}, "job_types": ["full_time"], "places": ["Leeds"],
         "radius_km": 30, "remote": "onsite", "board_min_score": 35}


def _row(key, why, score=20, text=False, data=None, status="filtered", days=1, country=""):
    with db() as con:
        con.execute("insert into jobs(key, title, company, location, country, url, source, status, score, why, first_seen, data) "
                    "values (?,?,?,?,?,?,?,?,?,?,?,?)", (key, f"Job {key}", "Acme", "Berlin", country, f"https://x/{key}", "indeed", status,
                                                        score, why, (date.today() - timedelta(days=days)).isoformat(), json.dumps(data or {})))
    if text:
        (home() / "jobs" / "desc").mkdir(parents=True, exist_ok=True)
        (home() / "jobs" / "desc" / f"{key}.txt").write_text("text", encoding="utf-8")


def _groups(n=5):
    """n rows in every group, plus rows never audited (a type tag, an old posting, a Board posting)."""
    for i in range(n):
        _row(f"ex{i}", "[excluded] has Sales", score=60)
        _row(f"ai{i}", "[junk] off-topic", data={"looked": "2026-11-20"})
        _row(f"un{i}", "[junk] off-topic")
        _row(f"nt{i}", "[junk] off-topic", data={"read": "2026-11-20"})
        _row(f"ne{i}", "[weak] 2 of 5", score=30, text=True)
        _row(f"we{i}", "[weak] 1 of 5", score=10, text=True)
        _row(f"of{i}", "[junk] off-topic", text=True)
    _row("ty", "[type] internship")
    _row("old", "[junk] off-topic", days=30)
    _row("ex_low", "[excluded] has Sales", score=10)  # hidden by the score anyway
    _row("board", "fits", score=70, status="new")


def test_the_daily_sample_draws_from_each_group_once():
    pf.write("preferences", PREFS)
    _groups()
    today = audit.sample("2026-11-22")
    assert len(today) == 10
    got = {}
    for r in today:
        got[r["group"]] = got.get(r["group"], 0) + 1
    assert got == audit.SHARE
    assert [r["key"] for r in audit.sample("2026-11-22")] == [r["key"] for r in today]  # drawn once a day
    with db() as con:
        a = json.loads(con.execute("select data from jobs where key=?", (today[0]["key"],)).fetchone()[0])["audit"]
    assert a["day"] == "2026-11-22" and a["of"] == 5 and a["group"] == today[0]["group"]
    tomorrow = audit.sample("2026-11-23")
    assert not {r["key"] for r in tomorrow} & {r["key"] for r in today}  # a posting is drawn once


def test_a_short_group_passes_its_share_on():
    pf.write("preferences", {**PREFS, "targets": [{"code": "DE"}]})
    _row("un0", "[junk] off-topic", country="DE")
    for i in range(6):
        _row(f"un{i + 1}", "[junk] off-topic")  # no known country: drawn
        _row(f"ne{i}", "[weak] 2 of 5", score=30, text=True)
        _row(f"ca{i}", "[junk] off-topic", country="CA")  # another country: never drawn
    got = [r["group"] for r in audit.sample("2026-11-22")]
    assert got.count("unread") == 7 and got.count("near") == 3  # unread takes the rest first, then near


def test_a_good_one_goes_to_the_board_and_stays():
    pf.write("preferences", PREFS)
    _row("un0", "[junk] off-topic")
    audit.sample("2026-11-22")
    audit.label("un0", "good")
    with db() as con:
        status, data = con.execute("select status, data from jobs where key='un0'").fetchone()
    assert status == "new" and json.loads(data)["audit"]["label"] == "good" and json.loads(data)["kept"]
    rescore.rescore()
    with db() as con:
        assert con.execute("select status from jobs where key='un0'").fetchone()[0] == "new"


def test_the_audit_api_draws_labels_and_reports():
    from fastapi.testclient import TestClient
    from jobgambit.app import server
    pf.write("preferences", PREFS)
    _row("un0", "[junk] off-topic")
    c = TestClient(server.app, base_url="http://127.0.0.1", headers={"x-token": server.TOKEN})
    assert [r["key"] for r in c.get("/api/audit").json()] == ["un0"]
    assert c.put("/api/audit/un0", json={"label": "maybe"}).status_code == 400
    assert c.put("/api/audit/un0", json={"label": "ok"}).json() == {"ok": True}
    assert c.get("/api/audit").json()[0]["label"] == "ok"
    assert c.get("/api/audit/report").json()["groups"]["unread"]["ok"] == 1


def test_the_audit_keeps_to_a_week_and_the_persons_country():
    """A week is 7 days of postings, not 8; an excluded posting in London (found by a German search) is not drawn."""
    pf.write("preferences", {**PREFS, "targets": [{"code": "DE"}]})
    _row("ex_london", "[excluded] has Sales", score=60, country="DE")
    with db() as con:
        con.execute("update jobs set location='London, UK' where key='ex_london'")
    _row("un_week", "[junk] off-topic", days=7)  # first seen 7 days ago: the 8th day back
    _row("un_new", "[junk] off-topic", days=6)
    assert [r["key"] for r in audit.sample("2026-11-22")] == ["un_new"]


def test_the_report_estimates_what_the_filter_hides():
    pf.write("preferences", PREFS)
    day = date.today().isoformat()
    for i in range(10):  # near: 2 good of 10 labelled, 40 rows this week
        _row(f"ne{i}", "[weak] 2 of 5", score=30, text=True,
             data={"audit": {"day": day, "group": "near", "of": 40, "score": 30, "label": "good" if i < 2 else "ok"}})
    for i in range(30):
        _row(f"ne_more{i}", "[weak] 2 of 5", score=30, text=True)
    _row("of0", "[junk] off-topic", text=True, data={"audit": {"day": day, "group": "offtopic", "of": 1, "score": 5, "label": "unsure"}})
    for i in range(4):  # went for: 4 in 28 days, so 1 a week
        _row(f"app{i}", "fits", score=70, status="applied")
    _row("undone", "fits", score=70, status="new", data={"kept": True})  # an undone skip or a good label: not went for
    rep = audit.report()
    near = rep["groups"]["near"]
    assert (near["n"], near["good"], near["rows"]) == (10, 2, 40) and abs(near["rate"] - 0.2) < 1e-9
    assert abs(near["low"] - 0.0567) < 1e-3 and abs(near["high"] - 0.5098) < 1e-3  # Wilson 95%
    assert abs(near["hidden"] - 8) < 1e-9
    assert rep["groups"]["offtopic"]["rate"] is None and "offtopic" in rep["not_measured"]  # only "not sure": no rate
    assert abs(rep["hidden"] - 8) < 1e-9 and rep["went_for"] == 1 and abs(rep["miss_share"] - 8 / 9) < 1e-9
