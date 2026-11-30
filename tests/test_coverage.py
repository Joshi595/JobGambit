"""The coverage report (core/coverage.py): what the search sees and what it may miss, in six parts."""
import json
from datetime import date, timedelta

from jobgambit.core import coverage, search
from jobgambit.core import profile as pf
from jobgambit.core.data import db, home

PREFS = {"titles": ["Robotics Engineer"], "keywords": {"en": ["Computer Vision"]}, "job_types": ["full_time"],
         "targets": [{"code": "DE"}], "board_min_score": 35, "prefer_companies": ["Bosch", "Porsche"]}
D = lambda n: (date.today() - timedelta(days=n)).isoformat()


def _job(key, title, source, score=60, status="new", why="fits", days=5, data=None, company="Acme", url=""):
    with db() as con:
        con.execute("insert into jobs(key, title, company, url, source, status, score, why, first_seen, data) values (?,?,?,?,?,?,?,?,?,?)",
                    (key, title, company, url or f"https://{source.replace(' ', '')}.example/{key}", source, status, score, why, D(days),
                     json.dumps(data or {})))


def _fixture():
    pf.write("preferences", {**pf.Preferences().model_dump(), **PREFS})
    _job("a", "Robotics Engineer", "linkedin", status="applied", data={"seen": {"career site": D(5)}})  # both found it
    _job("b", "Perception Engineer", "career site", status="applied", company="Bosch")  # only the site: no search word in it
    _job("c", "Embedded Developer", "career site", company="Bosch")  # fitting, site only, no search word
    _job("d", "Computer Vision Engineer", "indeed", status="filtered", why="[junk] off-topic", score=10, days=1)
    _job("e", "Robotics Engineer", "indeed", status="filtered", why="[excluded] has Sales", score=50, days=2)
    _job("f", "Data Engineer", "indeed", company="Tiny GmbH")  # fitting, a company without a site
    with db() as con:
        con.execute("insert into sites(kind, ref, company, origin, found, last_scan, last_count, fails) values "
                    "('beesite', 'https://bosch.example', 'Bosch', 'you', ?, ?, 12, 0)", (D(10), D(0)))
        con.execute("insert into sites(kind, ref, company, origin, found, last_scan, last_count, fails, error) values "
                    "('personio', 'gone', 'Gone GmbH', 'posting', ?, ?, 0, 3, 'HTTP 404')", (D(10), D(0)))
    state = search.load_state()
    state["health"] = {"linkedin": {"last": D(0), "count": 30, "error": "", "streak": 0}}
    state["last_q"] = {"linkedin:DE": {"Robotics Engineer": D(0)}}
    state["queries"] = {"linkedin:DE": {"Robotics Engineer": {"at": D(0), "n": 50, "cap": True, "days": 3, "err": ""}}}
    search.save_state(state)
    (home() / "jobs" / "desc").mkdir(parents=True, exist_ok=True)
    (home() / "jobs" / "desc" / "a.txt").write_text("text", encoding="utf-8")


def test_the_coverage_report_has_six_parts(monkeypatch):
    _fixture()
    monkeypatch.setattr(coverage, "SEEN_FROM", D(-1))  # sightings kept only from tomorrow on (the fixed date was 5 days back on 27 Nov)
    assert coverage.report()["boards_vs_sites"]["sites"] == 0  # before sightings were kept: not measured
    monkeypatch.setattr(coverage, "SEEN_FROM", D(60))
    coverage._CACHE.clear()  # nothing the cache watches changed
    rep = coverage.report()
    src = {s["source"]: s for s in rep["sources"]}
    assert src["career site"]["went_for"] == 2 and src["career site"]["only_here"] == 1 and src["linkedin"]["only_here"] == 0
    q = rep["queries"]["linkedin:DE"]
    assert q["words"] == 2 and q["never"] == ["Computer Vision"] and q["cut_off"] == [{"q": "Robotics Engineer", "n": 50, "days": 3}]
    assert rep["unsearched"]["fitting"] == 3 and rep["unsearched"]["no_word"] == 2  # b, c (career site) and a: b and c lack a word
    assert rep["boards_vs_sites"]["sites"] == 3 and rep["boards_vs_sites"]["also_boards"] == 1  # a only
    emp = rep["employers"]
    assert emp["working"] == 1 and emp["failing"] == 1
    assert {p["name"]: bool(p["site"]) for p in emp["preferred"]} == {"Bosch": True, "Porsche": False}
    assert emp["no_site"]["count"] == 2 and "Tiny GmbH" in emp["no_site"]["top"]  # Acme (a) and Tiny GmbH (f)
    assert emp["universe"] is None  # no employer list made (tools/universe.py)
    (home() / "universe").mkdir()
    (home() / "universe" / "universe.csv").write_text("name,list,url,kind,ref,postings,status\nA,ros,,,,,scanned\nB,yc,,,,,no reader\n"
                                                       "C,yc,,,,,scanned\n", encoding="utf-8")
    coverage._CACHE.clear()
    assert coverage.report()["employers"]["universe"] == {"scanned": 2, "no reader": 1}
    assert rep["reading"]["unread"] == 1  # d: filtered on its title, no text yet
    assert rep["hidden"]["by_tag"] == {"junk": 1, "excluded": 1} and "groups" in rep["hidden"]["audit"]


def test_coverage_opens_fast_the_second_time(monkeypatch):
    """4.8 s on every open: the report is kept while the database and the search state stay as they were (5 minutes at
    most), and made again as soon as either changes."""
    _fixture()
    made = []
    real = coverage._report
    monkeypatch.setattr(coverage, "_report", lambda: made.append(1) or real())
    first = coverage.report()
    assert coverage.report() is first and made == [1]
    _job("g", "Robotics Engineer", "linkedin")  # the database changed
    assert coverage.report() is not first and made == [1, 1]


def test_a_preferred_employer_found_under_another_name_has_a_site():
    """RWTH's jobs are on its full name's page and on karriere.nrw: Coverage said "no site" (the pack's aliases)."""
    _fixture()
    pf.write("preferences", {**pf.read("preferences"), "prefer_companies": ["RWTH", "Porsche"]})
    with db() as con:
        con.execute("insert into sites(kind, ref, company, origin, found, last_scan, last_count, fails) values "
                    "('karriere_nrw', 'https://api.karriere.nrw/v1.0/search', 'karriere.nrw', 'you', ?, ?, 1310, 0)", (D(10), D(0)))
    assert {p["name"]: p["site"] for p in coverage.report()["employers"]["preferred"]} == {
        "RWTH": "karriere_nrw https://api.karriere.nrw/v1.0/search", "Porsche": None}
