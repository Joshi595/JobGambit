import json
import re
from datetime import date, timedelta

import pytest

from jobgambit.core import ats, boards, enrich, liveness, net, pages, queries, rescore, score, search, second_look, sources, store
from jobgambit.countries.de import sources as de

PREFS = {"titles": ["Staff Nurse"], "keywords": {"en": ["Registered Nurse"], "de": ["Pflegefachkraft"]}, "job_types": ["full_time"],
         "places": ["Leeds"], "radius_km": 30, "remote": "onsite"}
PROFILE = {"skills": {"Clinical": ["Patient assessment", "NEWS2"]}, "languages": [{"name": "English", "level": "Native"}],
           "experience": [{"start": "2021-06", "end": "present",
                           "bullets": [{"tags": ["patient-care"]}, {"tags": ["patient-care", "news2"]}]}]}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBGAMBIT_HOME", str(tmp_path))
    return tmp_path


def test_ats_ref_and_liveness():
    assert ats.ats_ref("https://boards.greenhouse.io/acme/jobs/1") == ("greenhouse", "acme")
    # a careers page that embeds its board names the company after ?for=
    assert ats.ats_ref("https://boards.eu.greenhouse.io/embed/job_board/js?for=acme") == ("greenhouse", "acme")
    assert ats.ats_ref("https://acme.wd3.myworkdayjobs.com/en-US/External/job/x") == ("workday", "https://acme.wd3.myworkdayjobs.com/External")
    assert ats.ats_ref("https://apply.workable.com/acme/j/123") == ("workable", "acme")
    assert liveness.classify(404, "")[0] == "expired"
    assert liveness.classify(200, "<p>This position has been filled.</p>" + "x " * 200)[0] == "expired"
    assert liveness.classify(200, "<p>Apply until the role has been filled.</p> apply now " + "x " * 200)[0] == "active"
    assert sources.clean_title("Krankenpfleger (m/w/d)") == "Krankenpfleger"


def test_a_linkedin_posting_is_checked_on_its_public_page(monkeypatch):
    asked = []
    closed = '<figure class="closed-job"><figcaption>No longer accepting applications</figcaption></figure>' + "x " * 200
    monkeypatch.setattr(net, "http", lambda url, timeout=20: asked.append(url) or (200, closed, url))
    assert liveness.alive("https://de.linkedin.com/jobs/view/robotics-engineer-at-acme-4012345678?trk=x")[0] == "expired"
    assert asked == ["https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/4012345678"]  # no login wall
    assert liveness.check_url("https://acme.com/jobs/1") == "https://acme.com/jobs/1"


def test_the_board_marks_postings_not_confirmed_open(home):
    from datetime import timedelta
    from jobgambit.app import jobs_api
    from jobgambit.core.data import db
    old, today = (date.today() - timedelta(days=10)).isoformat(), date.today().isoformat()
    with db() as con:
        con.executemany("insert into jobs(key, title, url, status, first_seen, why, data) values (?, 't', ?, 'new', ?, '', ?)",
                        [("seen", "https://b/1", old, json.dumps({"checked": today})), ("unseen", "https://b/2", old, "{}"),
                         ("today", "https://b/3", today, "{}")])
    got = {r["key"]: r["unconfirmed"] for r in jobs_api.board()}
    assert got == {"seen": False, "unseen": True, "today": False}


def test_matcher():
    m = score.Matcher(PREFS, PROFILE)
    assert 5 < m.years < 30 and m.speaks == {"en"}
    good, off = m.assess({"title": "Staff Nurse - Acute Medicine", "company": "NHS", "location": "Leeds, UK", "country": "GB"},
                         "We need a staff nurse for patient assessment and NEWS2 observations. Closing date: 15/11/2099. " * 5)
    assert not off and good["score"] > 20 and good["deadline"] == "2099-11-15" and good["language"] == "en"
    _, off = m.assess({"title": "Software Engineer", "company": "X", "location": "London"}, "Python " * 50)
    assert off == "junk"
    intern, off = m.assess({"title": "Praktikum Pflege", "company": "Klinik", "location": "Berlin", "country": "DE"}, "")
    assert intern["type"] == "internship" and off == "type"
    de_post, _ = m.assess({"title": "Pflegefachkraft", "company": "Klinik", "location": "München", "country": "DE"},
                          "Wir suchen eine Pflegefachkraft mit sehr guten Deutschkenntnissen für unsere Station und das Team. " * 4)
    assert "posting in de" in de_post["why"] and "far away" in de_post["why"]


def test_store_dedupes_across_boards(home):
    m = score.Matcher(PREFS, PROFILE)
    a = sources.job("Staff Nurse (Band 6)", "Example NHS Trust", "Leeds", "https://a/1", "indeed", desc="We are hiring a staff nurse for our acute ward. You will care for patients and work with the team. " * 6)
    b = sources.job("Staff Nurse - Band 6", "Example NHS Trust Leeds", "Leeds", "https://b/2", "linkedin")
    c = sources.job("Staff Nurse (Band 6)", "Other Hospital", "Leeds", "https://c/3", "indeed", desc="We are hiring a staff nurse for our acute ward. You will care for patients and work with the team. " * 6)
    assert store.store([a, b, c], m) == (2, 0)
    assert store.store([a], m) == (0, 0)


def test_stepstone_rows():
    page = 'x"items":[{"label":"filter"}] y "items":[{"title":"Nurse","datePosted":"2026-10-20T08:00","url":"/a"}] z'
    assert de.stepstone_rows(page)[0]["title"] == "Nurse"


def test_experience_years_overlap():
    p = {"experience": [{"start": "2020-01", "end": "2021-12"}, {"start": "2021-06", "end": "2022-12"}]}
    assert score.experience_years(p) == 3.0


def test_store_keeps_junk_and_expires(home):
    from datetime import date, timedelta
    from jobgambit.core.data import db
    m, gone = score.Matcher(PREFS, PROFILE), (date.today() - timedelta(days=5)).strftime("%d/%m/%Y")
    junk = sources.job("Software Engineer", "X", "London", "https://x/1", "indeed", desc="Python " * 80)
    old = sources.job("Staff Nurse", "NHS", "Leeds", "https://x/2", "indeed",
                      desc=("We need a staff nurse for patient assessment and NEWS2. Closing date: " + gone + ". ") * 5)
    assert store.store([junk, old], m) == (0, 1)  # expired counts as neither
    with db() as con:
        got = {r["url"]: (r["status"], r["why"][:6]) for r in con.execute("select url, status, why from jobs")}
    assert got["https://x/1"] == ("filtered", "[junk]") and got["https://x/2"][0] == "expired"


def test_a_repost_of_an_expired_posting_is_judged_again(home):
    """A job posted again under its old title kept its old row (expired, too old, or judged on its title alone): the
    new posting never reached the Board. It is judged again now; what the person did with a posting stays."""
    from jobgambit.core.data import db
    m, text = score.Matcher(PREFS, PROFILE), "We need a staff nurse for patient assessment and NEWS2 on our ward. " * 10
    nurse = sources.job("Staff Nurse", "NHS", "Leeds", "https://x/old", "indeed")
    skipped = sources.job("Staff Nurse Night", "NHS", "Leeds", "https://x/s", "indeed")
    with db() as con:
        con.execute("insert into jobs(key, title, company, location, url, source, status, why, first_seen, data) values "
                    "(?, 'Staff Nurse', 'NHS', 'Leeds', 'https://x/old', 'indeed', 'expired', '[expired] ', '2026-09-01', '{}')", (nurse["key"],))
        con.execute("insert into jobs(key, title, company, location, url, source, status, why, first_seen, data) values "
                    "(?, 'Staff Nurse Night', 'NHS', 'Leeds', 'https://x/s', 'indeed', 'skipped', '', '2026-09-01', '{}')", (skipped["key"],))
    store.store([{**nurse, "url": "https://x/new", "desc": text}, {**skipped, "url": "https://x/s2", "desc": text}], m)
    with db() as con:
        got = {r["key"]: dict(r) for r in con.execute("select key, url, status, first_seen from jobs")}
    assert got[nurse["key"]]["status"] == "new" and got[nurse["key"]]["url"] == "https://x/new"
    assert got[nurse["key"]]["first_seen"] == date.today().isoformat() and (home / "jobs" / "desc" / f"{nurse['key']}.txt").exists()
    assert got[skipped["key"]]["status"] == "skipped" and got[skipped["key"]]["url"] == "https://x/s"
    assert len(got) == 2


def test_board_reason_link_and_expired_migration(home):
    from jobgambit.app import jobs_api
    from jobgambit.core.data import db
    rows = [("a", "filtered", "[weak] low · ⚠ far away", {}), ("b", "filtered", "[type] internship", {}),
            ("c", "filtered", "[excluded] hidden", {}), ("d", "filtered", "[junk] x", {}), ("e", "filtered", "imported", {}),
            ("f", "new", "good match", {"site_url": "https://acme.com/jobs/1"}), ("g", "filtered", "[expired] late", {})]
    with db() as con:
        con.executemany("insert into jobs(key, title, url, status, why, data) values (?, 't', ?, ?, ?, ?)",
                        [(k, f"https://board/{k}", s, w, json.dumps(d)) for k, s, w, d in rows])
        con.execute("pragma user_version=2")
    db().close()  # re-runs the [expired] migration
    got = {r["key"]: r for r in jobs_api.board("all")}
    assert [got[k]["reason"] for k in "abcdef"] == ["weak", "type", "excluded", "offtopic", "offtopic", ""]
    assert got["a"]["why"] == "low · ⚠ far away" and got["e"]["why"] == "imported"
    assert got["f"]["link"] == "https://acme.com/jobs/1" and got["a"]["link"] == "https://board/a"
    assert got["g"]["status"] == "expired" and "g" not in {r["key"] for r in jobs_api.board("filtered")["rows"]}


def test_kept_rows_are_not_refiltered(home, monkeypatch):
    from fastapi.testclient import TestClient
    from jobgambit.app import server
    from jobgambit.core.data import db
    with db() as con:
        con.executemany("insert into jobs(key, title, company, location, url, status, first_seen, data) values (?, 'Software Engineer',"
                        " 'X', 'London', ?, 'filtered', '2020-01-01', '{}')", [("k", "https://x/k"), ("n", "https://x/n")])
    c = TestClient(server.app, base_url="http://127.0.0.1", headers={"x-token": server.TOKEN})
    c.put("/api/jobs/k/status", json={"status": "new"})
    with db() as con:
        con.execute("update jobs set status='new' where key='n'")  # same row, not moved by the person
    page = "<html><body><p>" + "We build Python services for our customers and need a software engineer. " * 12 + "</p></body></html>"
    monkeypatch.setattr(net, "http", lambda url, timeout=20: (200, page, url))
    enrich.enrich(score.Matcher(PREFS, PROFILE))
    with db() as con:
        got = {r["key"]: (r["status"], json.loads(r["data"]).get("kept")) for r in con.execute("select key, status, data from jobs")}
    assert got == {"k": ("new", True), "n": ("filtered", None)}


ATS_URLS = {"https://boards.greenhouse.io/acme/jobs/1": ("greenhouse", "acme"),
            "https://job-boards.eu.greenhouse.io/acme2/jobs/2": ("greenhouse", "acme2"),
            "https://jobs.lever.co/acme/abc-123": ("lever", "acme"), "https://jobs.eu.lever.co/mobileye/1-x": ("lever", "mobileye"),
            "https://jobs.ashbyhq.com/acme/9f": ("ashby", "acme"),
            "https://acme.jobs.personio.de/job/12": ("personio", "acme"), "https://jobs.smartrecruiters.com/Acme/7444": ("smartrecruiters", "Acme"),
            "https://acme.recruitee.com/o/engineer": ("recruitee", "acme"), "https://apply.workable.com/acme/j/123": ("workable", "acme"),
            "https://acme.teamtailor.com/jobs/1-x": ("teamtailor", "acme.teamtailor.com"), "https://acme.breezy.hr/p/1": ("breezy", "acme"),
            "https://join.com/companies/acme/123-x": ("join", "acme"), "https://acme.bamboohr.com/careers/5": ("bamboohr", "acme"),
            "https://acme.wd3.myworkdayjobs.com/en-US/External/job/x": ("workday", "https://acme.wd3.myworkdayjobs.com/External")}


def test_sites_learn_every_ats_form(home, monkeypatch):
    from jobgambit.core import sites
    from jobgambit.core.data import db
    monkeypatch.setattr(net, "http", lambda *a, **k: pytest.fail("a posting link must not be fetched"))
    for url, want in ATS_URLS.items():
        assert sites.learn(url, "Acme", "posting") == want
    assert sites.learn("https://www.linkedin.com/jobs/view/1", "Acme", "posting") is None
    with db() as con:
        got = {(r["kind"], r["ref"]) for r in con.execute("select * from sites")}
    assert got == set(ATS_URLS.values())


SITEMAP = {  # a Wix site (Spleenlab): no hiring system, its job pages are only in its sitemap
    "https://acme.example/sitemap.xml": '<sitemapindex><sitemap><loc>https://acme.example/blog-sitemap.xml</loc></sitemap>'
                                        '<sitemap><loc>https://acme.example/dynamic-jobpostings-sitemap.xml</loc></sitemap></sitemapindex>',
    "https://acme.example/blog-sitemap.xml": "<urlset><url><loc>https://acme.example/post/drones-at-night</loc></url></urlset>",
    "https://acme.example/dynamic-jobpostings-sitemap.xml": "<urlset><url><loc>https://acme.example/jobpostings/ml-engineer-(m%2Ff%2Fd)</loc></url>"
                                                            "<url><loc>https://acme.example/jobpostings/phd-candidate</loc></url></urlset>",
    "https://acme.example/jobpostings/ml-engineer-(m%2Ff%2Fd)": '<script type="application/ld+json">{"@type": "JobPosting", "title": '
                                                                '"Machine Learning Engineer (m/f/d)", "datePosted": "2026-11-02", '
                                                                '"description": "Train perception models for drones."}</script>',
    "https://acme.example/jobpostings/phd-candidate": '<script type="application/ld+json">{}</script><h1 class="font_0"><span>PhD '
                                                      'Candidate</span> (m/f/d)</h1>',
    "https://acme.example/careers": "<p>Join our team</p>",
}


def test_sitemap_job_pages(monkeypatch):
    monkeypatch.setattr(net, "http", lambda url, *a, **k: (200, SITEMAP[url], url) if url in SITEMAP else (404, "", url))
    got = pages.sitemap("Acme", r"https://acme.example/sitemap.xml#re:acme\.example/jobpostings/[^/?#]+", {})
    assert [(r["title"], r["posted"]) for r in got] == [("Machine Learning Engineer", "2026-11-02"), ("PhD Candidate", "")]
    assert got[0]["desc"] == "Train perception models for drones." and got[1]["url"] == "https://acme.example/jobpostings/phd-candidate"


def test_own_page_falls_back_to_the_sitemap(home, monkeypatch):
    from jobgambit.core import sites
    monkeypatch.setattr(net, "http", lambda url, *a, **k: (200, SITEMAP[url], url) if url in SITEMAP else (404, "", url))
    kind, ref = sites.own_page("https://acme.example/careers", "Acme", "you", "")
    assert kind == "sitemap" and len(pages.sitemap("Acme", ref, {})) == 2


def test_sites_successfactors_and_own_page(home, monkeypatch):
    from jobgambit.core import sites
    jobs = "".join(f'<a href="/jobs/{i}">{t} (m/w/d)</a>' for i, t in enumerate(["Data Engineer", "Software Engineer", "Test Engineer"]))
    pages = {"https://jobs.acme.com/job/Munich-Data-Engineer/123": '<script src="https://rmkcdn.successfactors.com/x.js"></script>',
             "https://acme.example/careers/jobs/42": "<p>Apply</p>", "https://acme.example/careers/jobs/": jobs,
             "https://jobboard.example/search/": jobs}
    monkeypatch.setattr(net, "http", lambda url, *a, **k: (200, pages.get(url, ""), url))
    assert sites.learn("https://jobs.acme.com/job/Munich-Data-Engineer/123", "Acme", "applying") == ("successfactors", "https://jobs.acme.com")
    assert sites.learn("https://acme.example/careers/jobs/42", "Acme", "applying", "Data Engineer") == ("page", "https://acme.example/careers/jobs/")
    assert sites.learn("https://acme.example/careers/jobs/42", "Acme", "applying", "Head Chef") is None  # no title match
    assert sites.learn("https://acme.example/careers/jobs/42", "Acme", "posting") is None  # weak origin: no fetch
    assert sites.learn("https://jobboard.example/search/1", "Acme", "apply link", "Data Engineer") is None  # not Acme's domain


def test_sites_probe_needs_a_title_match(home, monkeypatch):
    from jobgambit.core import sites
    from jobgambit.core.data import db
    with db() as con:
        con.executemany("insert into jobs(key, title, company, url, source, status, score) values (?,?,?,?, 'indeed', 'new', 50)",
                        [("a", "Data Engineer (m/w/d)", "Acme GmbH", "https://x/a"), ("b", "Staff Nurse", "Beta Care AG", "https://x/b")])
        # a company whose only posting was judged junk on its title (Spleenlab's "Dual study program") is checked too
        con.execute("insert into jobs(key, title, company, url, source, status, score, why) values "
                    "('c', 'Dual study program', 'Gamma Robotics', 'https://x/c', 'linkedin', 'filtered', 19, '[junk] ')")
    calls = []

    def fake(kind):
        def scan(name, ref, ctx):
            calls.append((kind, ref))
            if kind == "teamtailor" and ref == "gammarobotics.teamtailor.com":
                return [sources.job("Dual Study Program", name, "", "https://gamma/1", "career site")]
            if kind == "personio" and ref in ("acme", "betacare"):
                return [sources.job("Senior Data Engineer" if ref == "acme" else "Accountant", name, "", f"https://{ref}/1", "career site")]
            raise RuntimeError("HTTP 404")
        return scan
    for kind in sites.PROBE:
        monkeypatch.setitem(ats.SCANNERS, kind, fake(kind))
    assert sites.probe() == 2
    with db() as con:
        assert sorted(tuple(r) for r in con.execute("select kind, ref, company, origin from sites")) == [
            ("personio", "acme", "Acme GmbH", "name check"), ("teamtailor", "gammarobotics.teamtailor.com", "Gamma Robotics", "name check")]
    assert ("lever", "beta-care") in calls and set(search.load_state()["probed"]) == {"acme gmbh", "beta care ag", "gamma robotics"}
    calls.clear()
    assert sites.probe() == 0 and not calls  # tried in the last 30 days


def test_sites_pause_after_3_fails_retry_after_7_days(home):
    from datetime import date, timedelta
    from jobgambit.core import sites
    from jobgambit.core.data import db
    sites.add("greenhouse", "acme", "Acme", "posting")
    sites.add("lever", "beta", "Beta", "posting")
    for _ in range(3):
        sites.record("greenhouse", "acme", 0, "HTTP 500")
    sites.record("lever", "beta", 4)
    assert sites.active() == []  # both scanned today
    ago = lambda n: (date.today() - timedelta(days=n)).isoformat()
    with db() as con:
        con.execute("update sites set last_scan=?", (ago(3),))
    assert [s["ref"] for s in sites.active()] == ["beta"]  # acme paused
    with db() as con:
        con.execute("update sites set last_scan=? where ref='acme'", (ago(7),))
    assert {s["ref"] for s in sites.active()} == {"acme", "beta"}  # retried after a week
    with db() as con:
        con.execute("update sites set off=1 where ref='beta'")
    sites.add("lever", "Beta", "Beta", "you")  # learned again: stays off
    assert [s["ref"] for s in sites.active()] == ["acme"]


def test_site_url_same_key_earlier_in_run_and_twin(home):
    from jobgambit.core.data import db
    m = score.Matcher(PREFS, PROFILE)
    site = lambda title, company, n: sources.job(title, company, "Leeds", f"https://acme.career/{n}", "career site")
    store.store([sources.job("Staff Nurse", "Example NHS Trust GmbH", "Leeds", "https://www.linkedin.com/jobs/view/1", "linkedin")], m)
    store.store([sources.job("Ward Nurse", "Example NHS Trust", "Leeds", "https://www.indeed.com/2", "indeed"),
                  site("Ward Nurse (m/w/d)", "Example NHS Trust", 2),  # same key, earlier in this run
                  site("Staff Nurse", "Example NHS Trust", 1),  # same key, already stored
                  sources.job("Night Nurse", "Leeds Teaching Hospitals NHS", "Leeds", "https://www.indeed.com/3", "indeed"),
                  site("Night Nurse", "Leeds Teaching Hospitals", 3)], m)  # twin: other key, near-identical company
    with db() as con:
        rows = {r["url"]: dict(r) for r in con.execute("select * from jobs")}
    site_url = lambda u: json.loads(rows[u]["data"] or "{}").get("site_url")
    assert site_url("https://www.linkedin.com/jobs/view/1") == "https://acme.career/1"
    assert site_url("https://www.indeed.com/2") == "https://acme.career/2"
    assert site_url("https://www.indeed.com/3") == "https://acme.career/3"
    assert len(rows) == 3  # the career-site copies aren't stored twice


def test_the_board_says_which_postings_were_judged_on_the_title(home):
    from jobgambit.app import jobs_api
    from jobgambit.core.data import db
    m = score.Matcher(PREFS, PROFILE)
    store.store([sources.job("Staff Nurse", "NHS", "Leeds", "https://a/1", "indeed"),
                  {**sources.job("Staff Nurse Ward 4", "NHS North", "Leeds", "https://a/2", "indeed"),
                   "desc": "Your profile\nPatient assessment and NEWS2 every shift on our ward.\n" * 10}], m)
    with db() as con:
        con.execute("update jobs set data=json_set(data, '$.read', '2026-11-22') where url='https://a/1'")
    got = {r["url"]: r for r in jobs_api.board("all")}
    assert got["https://a/1"]["fit"]["evidence"] == "title" and got["https://a/1"]["unreadable"]
    assert got["https://a/2"]["fit"]["evidence"] == "text" and not got["https://a/2"]["unreadable"]
    pf_ = __import__("jobgambit.core.profile", fromlist=["x"])
    pf_.write("preferences", PREFS)
    with db() as con:
        con.execute("update jobs set data=json_remove(data, '$.fit')")
    rescore.rescore()  # a re-judge keeps them too
    assert all(r["fit"] for r in jobs_api.board("all"))


def test_a_posting_seen_on_a_second_source_remembers_it(home):
    """A second sighting was thrown away, so nobody could say how much each source finds alone."""
    from jobgambit.core.data import db
    m = score.Matcher(PREFS, PROFILE)
    store.store([sources.job("Staff Nurse", "NHS Leeds", "Leeds", "https://in/1", "indeed"),
                  sources.job("Staff Nurse", "NHS Leeds", "Leeds", "https://sj/1", "stepstone")], m)  # one run, two boards
    store.store([sources.job("Staff Nurse", "NHS Leeds", "Leeds", "https://li/1", "linkedin"),
                  sources.job("Staff Nurse", "NHS Leeds", "Leeds", "https://in/2", "indeed")], m)  # its own board again: not a new source
    with db() as con:
        rows = con.execute("select source, data from jobs").fetchall()
    assert len(rows) == 1 and rows[0]["source"] == "indeed"
    seen = json.loads(rows[0]["data"])["seen"]
    assert set(seen) == {"indeed", "stepstone", "linkedin"} and set(seen.values()) == {date.today().isoformat()}


def test_sites_seed_runs_once_and_backfills(home):
    from jobgambit.core import profile as pf
    from jobgambit.core import sites
    from jobgambit.core.data import db
    pf.write("companies", [{"name": "Mercedes-Benz", "kind": "beesite", "ref": "https://mb.app.beesite.de"}])
    with db() as con:
        con.executemany("insert into jobs(key, title, company, url, why, data) values (?, 't', ?, ?, ?, ?)",
                        [("a", "Acme", "https://boards.greenhouse.io/acme/jobs/1", "good", "{}"),
                         ("b", "Junk Co", "https://jobs.lever.co/junkco/1", "[junk] off-topic", "{}"),
                         ("c", "Beta", "https://www.arbeitsagentur.de/x", "ok", json.dumps({"apply_url": "https://beta.jobs.personio.de/job/1"}))])
        con.execute("insert into applications(company, data) values ('Gamma', ?)", (json.dumps({"url": "https://jobs.ashbyhq.com/gamma/1"}),))
    sites.seed()
    with db() as con:
        got = {(r["kind"], r["ref"], r["origin"]) for r in con.execute("select * from sites")}
        assert got == {("beesite", "https://mb.app.beesite.de", "you"), ("greenhouse", "acme", "posting"),
                       ("personio", "beta", "posting"), ("ashby", "gamma", "posting")}
        con.execute("delete from sites")
    sites.seed()
    with db() as con:  # the link check over stored postings ran once; the person's own list is read every run
        assert {r["origin"] for r in con.execute("select origin from sites")} == {"you"}


def test_a_company_added_to_companies_yaml_later_is_scanned(home):
    from jobgambit.core import profile as pf
    from jobgambit.core import sites
    from jobgambit.core.data import db
    sites.seed()
    pf.write("companies", [{"name": "Porsche", "kind": "beesite", "ref": "https://porsche.app.beesite.de"}])
    sites.seed()
    with db() as con:
        assert [tuple(r) for r in con.execute("select kind, ref, origin from sites")] == [("beesite", "https://porsche.app.beesite.de", "you")]


def test_page_with_link_pattern_keeps_postings_sharing_a_title(monkeypatch):
    """A "<url>#<regex>" page ref keeps every link whose href matches, also when titles repeat; navigation is dropped."""
    body = ('<a href="/jobs/1">Wissenschaftliche*r Mitarbeiter*in (m/w/d)</a><a href="/jobs/2">Wissenschaftliche*r Mitarbeiter*in (m/w/d)</a>'
            '<a href="/forschung">Wissenschaftliche Weiterbildung und Forschung</a>')
    monkeypatch.setattr(net, "http", lambda url: (200, body, "https://uni.example/list"))
    got = pages.page("Uni", r"https://uni.example/list#re:/jobs/\d+", {})
    assert [g["url"] for g in got] == ["https://uni.example/jobs/1", "https://uni.example/jobs/2"]


def test_page_card_links_and_plain_fragments(monkeypatch):
    """Card links give title, employer and place; a normal #fragment in a career-page link is not a filter."""
    card = ('<a href="/berlin/data-engineer-261021-1"><div><p>Data Engineer (m/w/d)</p></div>'
            '<p>Acme GmbH<span>·</span>Berlin, Deutschland</p><span>vor 2 Stunden</span></a>')
    monkeypatch.setattr(net, "http", lambda url: (200, card + '<a href="/jobs/9">Software Engineer (m/w/d)</a>', "https://x.example/b/"))
    got = pages.page("Board", r"https://x.example/b/#re:/berlin/[a-z0-9-]+$", {})
    assert [(g["title"], g["company"], g["location"]) for g in got] == [("Data Engineer", "Acme GmbH", "Berlin, Deutschland")]
    plain = pages.page("Acme", "https://x.example/careers#open-positions", {})
    assert "Software Engineer" in [g["title"] for g in plain]


def test_ledger_counts_error_answers_as_failed(tmp_path):
    from jobgambit.core import ai
    ai.record("Tailor", "k", ai.Claude(), '{"is_error": true, "result": "overloaded", "modelUsage": {}}', 1.0)
    ai.record("Review", "k", ai.Claude(), '{"modelUsage": {"m": {"inputTokens": 5, "outputTokens": 2, "costUSD": 0.01}}}', 1.0)
    rows = ai.calls("k")
    assert [(r["step"], r["error"], r["input"]) for r in rows] == [("Tailor", "overloaded", 0), ("Review", "", 5)]


def test_browser_only_sites_connect_like_chrome(monkeypatch):
    """StepStone stalls any non-browser connection: its pages go through curl_cffi as Chrome, everything else stays urllib."""
    import curl_cffi.requests
    calls = []
    monkeypatch.setattr(curl_cffi.requests, "request", lambda method, url, **kw: calls.append((method, url, kw["impersonate"])) or
                        type("R", (), {"status_code": 200, "text": "ok", "url": url})())
    assert net.http("https://www.stepstone.de/stellenangebote--X--1-inline.html")[:2] == (200, "ok")
    assert calls == [("GET", "https://www.stepstone.de/stellenangebote--X--1-inline.html", "chrome")]
    assert net.BROWSER_ONLY.match("https://stepstone.at/x") and not net.BROWSER_ONLY.match("https://jobs.example/stepstone.de")


def test_only_web_links_and_only_the_internet(monkeypatch):
    """Links come from other people's pages: a javascript: link is never stored; file: links, this computer and the
    local network are never fetched."""
    import socket
    from jobgambit.core import sources
    assert sources.job("Nurse", "Acme", "", "javascript:alert(1)", "career site")["url"] == ""
    assert sources.job("Nurse", "Acme", "", "https://acme.example/jobs/1", "career site")["url"] == "https://acme.example/jobs/1"
    ips = {"acme.example": "93.184.215.14", "router.example": "192.168.1.1"}
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port: [(0, 0, 0, "", (ips.get(host, host), 0))])
    assert net.public("https://acme.example/jobs/1")
    for url in ("file:///C:/Windows/win.ini", "http://127.0.0.1:8790/api/quit", "http://10.0.0.1/", "https://router.example/",
                "http://[::1]/"):
        assert not net.public(url), url
    assert net.http("file:///C:/Windows/win.ini") == (0, "", "file:///C:/Windows/win.ini")


def test_queries_follow_the_job_types():
    """Each chosen job type searches with its own words in front of the person's; every chosen type counts the same."""
    base, st = {"titles": ["Data Analyst"], "keywords": {"de": ["Datenanalyse"]}}, {"last_q": {}}
    q = lambda **p: queries.queries({**base, **p}, "DE", "stepstone", st)
    student = q(job_types=["student"])
    assert {k for _, k in student} == {"student"} and "Werkstudent Data Analyst" in dict(student)
    assert "working student Datenanalyse" in dict(student) and "Data Analyst" not in dict(student)  # no plain searches
    thesis = dict(q(job_types=["thesis"], thesis_level="master"))
    assert "Masterarbeit Data Analyst" in thesis and "master thesis Data Analyst" in thesis
    assert not any("Bachelor" in w for w in thesis)
    both = q(job_types=["full_time", "internship"])
    assert both[:2] == [("Data Analyst", ""), ("Praktikum Data Analyst", "internship")] and ("Datenanalyse", "") in both
    assert not any("Pflichtpraktikum" in w for w, _ in both) and any("Pflichtpraktikum" in w for w, _ in
                                                                     q(job_types=["internship"], mandatory_internship=True))
    assert dict(q(job_types=["student"], titles=["Werkstudent Data"], keywords={}))  == {"Werkstudent Data": "student"}  # already typed
    aa = queries.queries({**base, "job_types": ["student", "internship"]}, "DE", "arbeitsagentur", st)  # it filters types itself
    assert aa == [("Data Analyst", "student+internship"), ("Datenanalyse", "student+internship")]
    many = q(job_types=["full_time", "student", "internship", "thesis", "apprenticeship"], titles=[f"T{i}" for i in range(9)], keywords={})
    per = [sum(k == g for _, k in many) for g in ("", "student", "internship", "thesis", "apprenticeship")]
    assert len(many) == 18 and max(per) - min(per) <= 1  # three boards' worth, shared equally (not the first type first)
    two = q(job_types=["full_time", "student"], titles=[f"T{i}" for i in range(9)], keywords={})
    assert len(two) == 12 and sum(k == "student" for _, k in two) == 6
    nine = {"titles": [f"T{i}" for i in range(9)], "keywords": {}}
    lean = q(job_types=["full_time", "student"], side_types=["full_time"], **nine)
    assert len(lean) == 12 and sum(k == "student" for _, k in lean) == 8  # "Also" gets every other turn: half as many
    assert q(job_types=["full_time", "student"], side_types=["full_time", "student"], **nine) == two  # all "Also" = equal
    # a word typed for a job type that wasn't chosen is never searched (it would only fill Less relevant)
    assert dict(q(job_types=["full_time", "student"], titles=["Praktikum Robotik", "Robotik"], keywords={})).get("Praktikum Robotik") is None


def test_a_type_marked_also_pairs_its_words_with_the_first_titles_only():
    """112 of 288 searches were "graduate programme <every word>" for a type marked Also. Its type words now go with the
    first 5 titles only; a main type keeps every word (working student counts as much as full time)."""
    p = {"titles": [f"T{i}" for i in range(9)], "keywords": {"en": [f"K{i}" for i in range(6)]},
         "job_types": ["full_time", "student", "graduate"], "side_types": ["graduate"]}
    every = queries.queries(p, "DE", "indeed", {"last_q": {}}, every=True)
    grad = [w for w, k in every if k == "graduate"]
    assert grad and all(any(w.endswith(f" T{i}") for i in range(5)) for w in grad)
    assert any(w.endswith(" K5") for w, k in every if k == "student")


def test_a_word_that_hit_the_cap_is_searched_first_and_since_its_last_run():
    """A word whose search came back full (the board's cap) missed postings: it goes first, looks back only to its last
    run (so the cap covers fewer days), and boards other than LinkedIn get one more search a run for it."""
    from datetime import date, timedelta
    ago = lambda n: (date.today() - timedelta(days=n)).isoformat()
    prefs = {"titles": [f"T{i}" for i in range(40)], "keywords": {}, "job_types": ["full_time"], "targets": [{"code": "DE"}]}
    last = {f"T{i}": ago(10) for i in range(40)}
    last["T39"] = ago(1)  # searched yesterday: normally last in line
    st = {"last_q": {"indeed:DE": last, "linkedin:DE": last},
          "queries": {"indeed:DE": {"T39": {"at": ago(1), "n": 100, "cap": True, "days": 3, "err": ""}},
                      "linkedin:DE": {"T39": {"at": ago(1), "n": 50, "cap": True, "days": 3, "err": ""}}}}
    plain = {**st, "queries": {}}
    assert queries.queries(prefs, "DE", "indeed", st)[0][0] == "T39"
    assert len(queries.queries(prefs, "DE", "indeed", st)) == len(queries.queries(prefs, "DE", "indeed", plain)) + 1
    assert len(queries.queries(prefs, "DE", "linkedin", st)) == len(queries.queries(prefs, "DE", "linkedin", plain))
    # LinkedIn takes 3 words an hour and gets no extra search: cut-off words first would leave the rest unsearched (review)
    assert "T39" not in [q for q, _ in queries.queries(prefs, "DE", "linkedin", st)]
    # its look-back reaches back to the last search (a day ago at this hour: 2 days); others keep the 3-day floor
    assert queries.days_back(st, "indeed", "DE", "T39") == 2 and queries.days_back(plain, "indeed", "DE", "T39") == 3
    gone = {**st, "queries": {"indeed:DE": {**st["queries"]["indeed:DE"], "Removed word": {"at": ago(1), "n": 100, "cap": True}}}}
    assert len(queries.queries(prefs, "DE", "indeed", gone)) == len(queries.queries(prefs, "DE", "indeed", st))  # a removed word adds none


def test_every_word_is_searched_within_what_the_board_looks_back_on():
    """LinkedIn came round to a word every ~32 days but looked back 7: now the look-back covers the gap (30 days at
    most); a long word list gets more searches per run on boards that allow it; LinkedIn keeps its pace."""
    from datetime import date, timedelta
    ago = (date.today() - timedelta(days=21)).isoformat()
    st = {"last_q": {"linkedin:DE": {"ml": ago}}}
    assert queries.days_back(st, "linkedin", "DE", "ml") == 22 and queries.days_back(st, "linkedin", "DE", "new") == 14
    big = {"titles": [f"T{i}" for i in range(400)], "keywords": {}, "job_types": ["full_time"], "targets": [{"code": "DE"}]}
    assert len(queries.queries(big, "DE", "indeed", {"last_q": {}})) == 14  # 400 words in a 30-day window
    assert len(queries.queries(big, "DE", "linkedin", {"last_q": {}})) == 3
    cov = queries.coverage(big, {"last_q": {}})["DE"]
    assert cov["linkedin"]["runs"] == 134 and cov["linkedin"]["gap"] and not cov["indeed"]["gap"]
    # hourly LinkedIn: once every word has run, the days come from the real dates, not the number of runs
    done = {"last_q": {"linkedin:DE": {f"T{i}": (date.today() - timedelta(days=i % 6)).isoformat() for i in range(400)}}}
    cov = queries.coverage(big, done)["DE"]
    assert cov["linkedin"]["days"] == 6 and not cov["linkedin"]["gap"]


def test_several_places_search_the_whole_country_and_the_radius_is_used(monkeypatch):
    many = queries.board_ctx({"places": ["Munich", "Berlin"], "radius_km": 50, "remote": "any"}, "DE")
    assert many["location"] == "Germany" and many["place"] == ""  # not Munich only: the distance score judges
    one = queries.board_ctx({"places": ["Munich"], "radius_km": 80, "remote": "any"}, "DE")
    assert one["location"] == "Munich" and one["distance"] == 50  # 80 km, in the miles JobSpy wants
    seen = {}
    monkeypatch.setattr("jobspy.scrape_jobs", lambda **kw: seen.update(kw) or type("D", (), {"to_dict": lambda self, o: []})())
    boards.jobspy("indeed", "nurse", {**one, "days": 7})
    assert seen["distance"] == 50


def _filtered(key, title, today=True):
    from datetime import date, timedelta
    from jobgambit.core.data import db
    with db() as con:
        con.execute("insert into jobs(key, title, company, location, country, url, source, status, why, first_seen, data) "
                    "values (?,?,?,?,?,?,?,?,?,?,?)", (key, title, "Klinikum Nord", "Leeds", "GB", f"https://example.org/{key}", "career site",
                                                      "filtered", "[junk] ", (date.today() - timedelta(days=0 if today else 60)).isoformat(), "{}"))


def test_applicant_numbers_from_linkedins_public_page(monkeypatch):
    """LinkedIn shows how many applied, without a login: "39 applicants", "Over 200 applicants", "Be among the first 25
    applicants". Read gently: LinkedIn links only, and a 429 stops it for the rest of the run."""
    cap = lambda text: f'<figcaption class="num-applicants__caption topcard__flavor--metadata">\n  {text}\n</figcaption>'
    assert boards.parse_applicants(cap("39 applicants")) == {"n": 39, "text": "39 applicants"}
    assert boards.parse_applicants(cap("Over 200 applicants")) == {"n": 200, "text": "Over 200 applicants"}
    assert boards.parse_applicants(cap("Be among the first 25 applicants")) == {"n": 0, "text": "Be among the first 25 applicants"}
    assert boards.parse_applicants("<p>no number here</p>") is None
    asked = []
    answers = iter([(200, cap("39 applicants"), ""), (429, "", ""), (200, cap("5 applicants"), "")])
    monkeypatch.setattr(net, "http", lambda url, timeout=20: asked.append(url) or next(answers))
    monkeypatch.setattr(boards, "BLOCKED", {})
    assert boards.applicants("https://www.stepstone.de/stellenangebote--x-123") is None and asked == []  # LinkedIn only
    got = boards.applicants("https://de.linkedin.com/jobs/view/data-engineer-at-acme-4471387546")
    assert got["n"] == 39 and asked[0].endswith("/jobs-guest/jobs/api/jobPosting/4471387546")
    assert boards.applicants("https://www.linkedin.com/jobs/view/4483153231") is None  # 429
    assert boards.applicants("https://www.linkedin.com/jobs/view/4483153232") is None and len(asked) == 2  # blocked: no request


def test_the_best_new_matches_get_their_applicant_numbers(home, monkeypatch):
    from jobgambit.core.data import db
    with db() as con:
        for i, (score_, url) in enumerate([(80, "https://www.linkedin.com/jobs/view/111"), (75, "https://jobs.example/2"),
                                           (10, "https://www.linkedin.com/jobs/view/333")]):
            con.execute("insert into jobs(key, title, url, status, score, first_seen, data) values (?,?,?,?,?,?,'{}')",
                        (f"k{i}", f"Job {i}", url, "new", score_, date.today().isoformat()))  # local today, as store() writes it
    monkeypatch.setattr(boards, "applicants", lambda url: {"n": 12, "text": "12 applicants"} if "111" in url else None)
    monkeypatch.setattr(second_look.time, "sleep", lambda s: None)
    assert second_look.applicant_numbers() == 1
    with db() as con:
        data = {r[0]: json.loads(r[1]) for r in con.execute("select key, data from jobs")}
    assert data["k0"]["applicants"]["n"] == 12 and "applicants" not in data["k2"]  # a weak match isn't looked up


def test_a_board_that_blocks_us_says_so(monkeypatch):
    """JobSpy logs as "jobspy.<site>": a LinkedIn 429 was never recorded, so a blocked board showed as "0 found"."""
    import logging

    def blocked(**kw):
        logging.getLogger("jobspy.linkedin").error("response status code 429 (blocked: use a proxy)")
        return type("D", (), {"to_dict": lambda self, o: []})()
    monkeypatch.setattr("jobspy.scrape_jobs", blocked)
    boards.JOBSPY_ERRORS.clear()
    boards.jobspy("linkedin", "nurse", {"country": "GB", "country_name": "united kingdom", "location": "Leeds", "days": 7})
    assert "429" in " ".join(boards.JOBSPY_ERRORS.get("linkedin", []))


def test_a_posting_judged_on_its_title_alone_is_read_and_judged_again(home, monkeypatch):
    """15,119 postings were filtered on their title alone and never read again. The newest are read now; one whose
    text fits goes to the Board, saying why."""
    from jobgambit.core.data import db
    profile = {**PROFILE, "skills": {"Clinical": ["patient assessment", "NEWS2", "wound care", "medication management", "triage"]}}
    _filtered("k1", "Pflegekraft Station 3")
    _filtered("old", "Pflegekraft Station 9", today=False)  # weeks old: not read again
    text = "Our ward needs patient assessment, NEWS2, wound care, medication management and triage every day. " * 8
    page = '<script type="application/ld+json">{"@type": "JobPosting", "title": "Pflegekraft", "description": "%s"}</script>' % text
    monkeypatch.setattr(net, "http", lambda url, timeout=20: (200, page + " Apply now", url))
    enrich.enrich(score.Matcher(PREFS, profile))
    with db() as con:
        got = {r["key"]: dict(r) for r in con.execute("select key, status, why from jobs")}
    assert got["k1"]["status"] == "new" and got["k1"]["why"].startswith("found after reading the posting")
    assert got["old"]["status"] == "filtered"


def test_the_ai_takes_a_second_look_at_titles_filtered_today(home, monkeypatch):
    from jobgambit.core import ai
    from jobgambit.core import profile as pf
    from jobgambit.core.data import db
    _filtered("k_perc", "Perception Engineer (m/w/d)")
    _filtered("k_bake", "Bäcker (m/w/d)")
    asked = []

    def answer(prompt, model, agent, timeout=600, key=""):
        asked.append(prompt)
        return model(picks=[{"key": "k_perc", "why": "camera perception is computer vision work"}, {"key": "nope", "why": "x"}])
    monkeypatch.setattr(ai, "answer", answer)
    monkeypatch.setattr(ai, "chosen", lambda *a, **k: None)
    assert second_look.second_look() == 1
    with db() as con:
        got = dict(con.execute("select key, status from jobs").fetchall())
        why = con.execute("select why from jobs where key='k_perc'").fetchone()[0]
    assert got == {"k_perc": "new", "k_bake": "filtered"} and why == "AI second look: camera perception is computer vision work"
    assert "<untrusted>" in asked[0] and "Bäcker" in asked[0]
    # the borderline too: a [weak] posting from yesterday with its text (and its why); one already looked at is not sent again
    _filtered("k_weak", "Robot Software Developer")
    with db() as con:
        con.execute("update jobs set why='[weak] meets 2 of 3 skill requirements', first_seen=? where key='k_weak'",
                    ((date.today() - timedelta(days=1)).isoformat(),))
    (search.home() / "jobs" / "desc").mkdir(parents=True, exist_ok=True)  # its text was read: the AI sees what it asks
    (search.home() / "jobs" / "desc" / "k_weak.txt").write_text(
        "About us\nWe build robots.\nYour profile\nROS 2 and C++ experience\nMotion planning for arms\n", encoding="utf-8")
    second_look.second_look()
    assert "Robot Software Developer" in asked[1] and "meets 2 of 3" in asked[1] and "Bäcker" not in asked[1]
    assert "| asks: ROS 2 and C++ experience; Motion planning for arms" in asked[1]
    prefs = pf.read("preferences")
    prefs["ai_second_look"] = False
    pf.write("preferences", prefs)
    _filtered("k_more", "Robotics Engineer")
    assert second_look.second_look() == 0 and len(asked) == 2  # switched off: no AI at all




def test_a_second_look_pick_survives_the_next_rescore(home, monkeypatch):
    """The AI's rescues were erased by the next re-judge: a pick holds against the keyword filters it overruled, not
    against the person's own exclude words."""
    from jobgambit.core import ai
    from jobgambit.core import profile as pf
    from jobgambit.core.data import db
    _filtered("k_perc", "Perception Engineer (m/w/d)")
    monkeypatch.setattr(ai, "answer", lambda prompt, model, agent, timeout=600, key="": model(
        picks=[{"key": "k_perc", "why": "camera perception is computer vision work"}]))
    monkeypatch.setattr(ai, "chosen", lambda *a, **k: None)
    assert second_look.second_look() == 1
    rescore.rescore()
    with db() as con:
        status, why = con.execute("select status, why from jobs where key='k_perc'").fetchone()
    assert status == "new" and "AI second look: camera perception is computer vision work" in why and not why.startswith("[")
    pf.write("preferences", {**pf.read("preferences"), "exclude_words": ["Perception"]})
    rescore.rescore()
    with db() as con:
        status, why = con.execute("select status, why from jobs where key='k_perc'").fetchone()
    assert status == "filtered" and why.startswith("[excluded]")


def test_arbeitsagentur_offer_types_and_thesis(monkeypatch):
    asked = []
    monkeypatch.setattr(de, "http", lambda url, **k: asked.append(url) or (200, '{"ergebnisliste": []}', url))
    for kind, offers in [("", ["1"]), ("student", ["34"]), ("apprenticeship", ["4"]), ("thesis", ["1", "34"]),
                         ("student+apprenticeship", ["34", "4"])]:
        asked.clear()
        de.arbeitsagentur("x", {"days": 7, "kind": kind})
        assert sorted(u.split("angebotsart=")[1].split("&")[0] for u in asked) == sorted(offers), kind
    m = score.Matcher({**PREFS, "job_types": ["thesis"]}, PROFILE)
    assert m.assess({"title": "Master Thesis Staff Nurse", "company": "C"}, "")[1] != "type"
    assert score.Matcher(PREFS, PROFILE).assess({"title": "Master Thesis Staff Nurse", "company": "C"}, "")[1] == "type"
    student_only = score.Matcher({**PREFS, "job_types": ["student"]}, PROFILE)  # no research jobs for a student-only search
    assert student_only.assess({"title": "Staff Nurse", "company": "Universität Bonn"}, "")[1] == "type"


def test_arbeitsagentur_research_feed_and_texts(home, monkeypatch):
    import base64
    import urllib.parse
    from jobgambit.core.data import db
    asked = []

    def http(url, **k):
        asked.append(url)
        if "/jobdetails/" in url:  # the posting's text, by base64 reference; a gone one is 404
            ref = base64.b64decode(url.rsplit("/", 1)[1]).decode()
            return (404, "", url) if ref == "GONE" else (200, json.dumps({"stellenangebotsTitel": "Doktorand Robotik",
                                                                          "stellenangebotsBeschreibung": "Wahrnehmung " * 70}), url)
        word = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["was"][0]
        return 200, json.dumps({"ergebnisliste": [{"referenznummer": "R1", "stellenangebotsTitel": f"{word} (m/w/d)",
                                                   "firma": "Uni X"}]}), url
    monkeypatch.setattr(de, "http", http)
    assert de.aa_research(None, {"days": 30, "job_types": ["full_time"]}) == [] and not asked  # only for PhD / research seekers
    rows = de.aa_research(None, {"days": 30, "job_types": ["phd"]})
    assert len(rows) == 1 and {urllib.parse.parse_qs(urllib.parse.urlparse(u).query)["was"][0] for u in asked} == set(de.RESEARCH_WORDS)
    assert "veroeffentlichtseit=30" in asked[0] and de.FEED_DAYS["arbeitsagentur research"] == 30
    with db() as con:
        con.executemany("insert into jobs(key, title, company, url, country, status, first_seen, why, data) values (?, 'Doktorand', 'Uni X', ?, 'DE', "
                        "'filtered', ?, '[junk] ', '{}')", [("a", "https://www.arbeitsagentur.de/jobsuche/jobdetail/R1", date.today().isoformat()),
                                                         ("b", "https://www.arbeitsagentur.de/jobsuche/jobdetail/GONE", date.today().isoformat())])
    enrich.enrich(score.Matcher(PREFS, PROFILE))
    assert (home / "jobs" / "desc" / "a.txt").read_text(encoding="utf-8").startswith("Doktorand Robotik")
    with db() as con:
        assert con.execute("select status from jobs where key='b'").fetchone()[0] == "expired"




def test_rescore_follows_new_job_types(home):
    from jobgambit.core import profile as pf
    from jobgambit.core.data import db
    pf.write("preferences", {**PREFS, "job_types": ["full_time"]})
    m = score.Matcher(PREFS, PROFILE)
    store.store([sources.job("Registered Nurse", "NHS", "Leeds", "https://a/1", "indeed"),
                  sources.job("Working Student Registered Nurse", "NHS", "Leeds", "https://a/2", "indeed"),
                  sources.job("Senior Registered Nurse", "NHS", "Leeds", "https://a/3", "indeed")], m)
    with db() as con:
        con.execute("update jobs set status='shortlisted' where url='https://a/3'")
        before = {r[0]: r[1] for r in con.execute("select url, status from jobs")}
    assert before["https://a/2"] == "filtered" and before["https://a/1"] == "new"
    pf.write("preferences", {**PREFS, "job_types": ["student"]})
    assert rescore.rescore() == 2
    with db() as con:
        after = {r[0]: r[1] for r in con.execute("select url, status from jobs")}
    assert after == {"https://a/1": "filtered", "https://a/2": "new", "https://a/3": "shortlisted"}  # a star stays


def test_a_failing_site_lets_the_company_be_looked_for_again(home):
    """23 Personio sites answered 404 (the company moved to a new address): the name check skipped them for good."""
    from jobgambit.core import sites
    sites.add("personio", "acme-old", "Acme", "posting")
    for _ in range(3):
        sites.record("personio", "acme-old", 0, "RuntimeError: HTTP 404")
    assert "acme" not in sites.companies()


def test_empty_site_is_noticed_and_looked_for_again(home):
    from datetime import date, timedelta
    from jobgambit.core import sites
    from jobgambit.core.data import db
    sites.add("greenhouse", "acme", "Acme", "posting")
    sites.add("lever", "never", "Never", "posting")
    sites.record("greenhouse", "acme", 5)
    for _ in range(sites.EMPTY_AFTER):
        sites.record("greenhouse", "acme", 0)
        sites.record("lever", "never", 0)
    with db() as con:
        rows = {r["ref"]: dict(r) for r in con.execute("select * from sites")}
        con.execute("update sites set last_scan=?", ((date.today() - timedelta(days=2)).isoformat(),))
    assert rows["acme"]["zeros"] == 7 and rows["acme"]["empty_since"] == date.today().isoformat()
    assert rows["never"]["zeros"] == 0 and rows["never"]["empty_since"] is None  # never had jobs: not "moved"
    assert "acme" not in sites.companies() and [s["ref"] for s in sites.active()] == ["never"]  # weekly now
    sites.record("greenhouse", "acme", 3)
    with db() as con:
        assert dict(con.execute("select zeros, empty_since from sites where ref='acme'").fetchone()) == {"zeros": 0, "empty_since": None}


def test_softgarden_widget(monkeypatch):
    page = ('<div class="matchElement" id="job_id_7"><div class="matchValue date">21.10.26</div><div class="matchValue title">'
            '<a href="../../job/7/Werkstudent-Data?l=de">Werkstudent Data (m/w/d)</a></div><div class="matchValue ProjectGeoLocationCity">'
            '<span class="location-view-item">Augsburg</span></div></div>')
    monkeypatch.setattr(net, "http", lambda url, **k: (200, page, url))
    r = ats.softgarden("RENK", "renk", {})
    assert r[0]["url"] == "https://renk.softgarden.io/job/7/Werkstudent-Data?l=de" and r[0]["location"] == "Augsburg"
    assert ats.ats_ref("https://renk.softgarden.io/de/widgets/jobs") == ("softgarden", "renk")


def test_loose_title_match_and_type_without_country():
    assert score.loose_hit("softwareentwickler", score.norm("Werkstudent Softwareentwicklung Backend"))
    assert not score.loose_hit("backend engineer", score.norm("Werkstudent Backoffice")) and not score.loose_hit("aws", score.norm("Laws"))
    m = score.Matcher({"targets": [{"code": "DE"}], "job_types": ["student"], "titles": ["Softwareentwickler"]}, {})
    assert m.kind("Werkstudierende im Bereich NLP", "", "Fraunhofer") == "student"  # no country on the posting: theirs
    assert m.assess({"title": "Werkstudent Softwareentwicklung", "company": "C", "country": "DE"}, "")[1] is False


def test_research_org_and_phd_words():
    m = score.Matcher({"job_types": ["full_time", "phd"]}, {})
    for c in ("TU Berlin", "Max-Planck-Institut für Informatik", "Forschungszentrum Jülich", "DFKI", "Karlsruher Institut für Technologie",
              "Deutsches Zentrum für Luft- und Raumfahrt (DLR)", "Universität Stuttgart"):
        assert m.kind("Software Engineer (m/w/d)", "", c) == "phd", c
    for c in ("Matheson Rechtsanwälte", "Brightheim Partners", "Jobsether", "Synthwave GmbH", "Staatskanzlei Kultur",
              "Nordlicht Marktforschungsinstitut"):  # short names inside words: th, eth, tu; "forschungs" inside a word
        assert m.kind("Software Engineer (m/w/d)", "", c) == "full_time", c
    assert m.kind("Promotion Manager (m/w/d)", "", "Acme") == "full_time"
    assert m.kind("Promotionsstelle Robotik (m/w/d)", "", "Acme") == m.kind("Mitarbeiter mit Möglichkeit zur Promotion", "", "Acme") == "phd"


def test_research_sites_in_the_pack_are_typed_phd():
    from jobgambit.core import countries
    m = score.Matcher({"job_types": ["full_time", "phd"]}, {})
    for s in countries.pack("DE")["career_sites"]:
        if "phd" in (s.get("types") or []):
            assert s["kind"] in ats.SCANNERS or s["kind"] in de.SCANNERS, s
            assert m.kind("Sachbearbeitung (m/w/d)", "DE", s["name"]) == "phd", s["name"]  # its postings reach PhD / research


def test_enrich_reads_every_site_in_turns_and_leaves_a_busy_one(home, monkeypatch):
    from jobgambit.core.data import db
    with db() as con:
        con.executemany("insert into jobs(key, title, company, url, status, first_seen, why, data) values (?, 'Doktorand', 'X', ?, "
                        "'filtered', ?, '[junk] ', '{}')", [(f"{h}{i}", f"https://{h}.example/{i}", date.today().isoformat())
                                                             for h, n in (("busy", 20), ("fine", 3)) for i in range(n)])
    asked = []

    def http(url, timeout=20):
        asked.append(url)
        return (429, "", url) if "busy" in url else (200, "<p>" + "Robotik und Wahrnehmung. " * 40 + "</p>", url)
    monkeypatch.setattr(net, "http", http)
    enrich.enrich(score.Matcher(PREFS, PROFILE))
    # no cap, and the busy site is left alone once it said 429 (a few parallel requests may already be on their way)
    assert sum("busy" in u for u in asked) <= 8 and sum("fine" in u for u in asked) == 3


def test_german_level_phrases_are_required():
    from jobgambit.core import countries
    rx = countries.pack("DE")["language_required"]["German"]
    hit = lambda text: re.search(rx, score.norm(text))
    for text in ("Gute Deutschkenntnisse", "Gute Deutschkenntnisse in Wort und Schrift", "sichere Deutschkenntnisse",
                 "German at B2 level or higher is required", "confident written and spoken German",
                 "Fluent in English and German"):  # the 5 real blockers, and one more
        assert hit(text), text
    for text in ("Deutschkenntnisse von Vorteil", "German is a plus", "Wohnsitz in Deutschland erforderlich",
                 "a good salary in Germany", "Gutes Team bei der Deutschen Bahn",
                 "Nice to have: German B2 or above (strongly preferred)",
                 "Knowledge of German is a plus. Fluent English is required.", "German (B1) would be a plus, English fluent",
                 "Deutschkenntnisse sind von Vorteil, sehr gutes Englisch", "Fluent English and basic German"):
        assert not hit(text), text


def test_http_survives_an_answer_cut_off(monkeypatch):
    from http.client import IncompleteRead

    class Cut:
        status, headers, url = 200, {}, "https://x.example/"
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): raise IncompleteRead(b"partial")
    monkeypatch.setattr(net, "public", lambda url: True)
    monkeypatch.setattr(net.OPENER, "open", lambda req, timeout=25: Cut())
    assert net.http("https://x.example/") == (0, "", "https://x.example/")


def test_a_successfactors_site_that_has_no_country_facet_is_read_without_it(monkeypatch):
    """Uni Stuttgart's site answers nothing to the country filter (it has no country field): asked again without it."""
    tile = ('<li class="job-tile job-id-7 x"><a class="jobTitle-link" href="#">PostDoc Foundation Models</a>'
            '<div data-url="/job/Stuttgart-PostDoc/7/"></div><div class="x-section-city-value">Stuttgart</div></li>')
    asked = []

    def http(url, **k):
        asked.append(url)
        return (200, "" if "optionsFacetsDD_country" in url or "startrow=1" in url else tile, url)
    monkeypatch.setattr(net, "http", http)
    got = ats.successfactors("Uni Stuttgart", "https://careers.uni-stuttgart.de", {"country": "DE"})
    assert [(g["title"], g["location"]) for g in got] == [("PostDoc Foundation Models", "Stuttgart")]
    assert "optionsFacetsDD_country=DE" in asked[0]
    # read without the filter, only postings in a known town of the country stay: a company without German postings
    # would hand over its whole worldwide site (review); an error answer is no reason to read it all
    toronto = tile.replace("Stuttgart", "Toronto").replace("job-id-7", "job-id-8")
    monkeypatch.setattr(net, "http", lambda url, **k: (200, "" if "optionsFacetsDD_country" in url or "startrow=1" in url else tile + toronto, url))
    assert [g["location"] for g in ats.successfactors("Acme", "https://jobs.acme.example", {"country": "DE"})] == ["Stuttgart"]
    asked.clear()
    monkeypatch.setattr(net, "http", lambda url, **k: asked.append(url) or (503, "", url))
    ats.successfactors("Acme", "https://jobs.acme.example", {"country": "DE"})
    assert not any("tile-search-results/?q=&startrow" in u for u in asked)  # no worldwide retry after a 503


def test_eightfold_lists_every_page(monkeypatch):
    """Forvia (Faurecia, Hella) runs Eightfold: its public job list, 10 a page, each posting with its places."""
    pages = {0: [{"name": "Werkstudent Sales (m/w/d)", "locations": ["HANNOVER HQ,DE-NI,Germany"], "t_create": 1792656165,
                  "canonicalPositionUrl": "https://jobs.faurecia.com/careers/job/1"}] * 10,
             10: [{"name": "Process Engineer", "locations": ["Bengaluru,India"], "t_create": 1792656165,
                   "canonicalPositionUrl": "https://jobs.faurecia.com/careers/job/2"}]}
    asked = []

    def get_json(url, **k):
        asked.append(url)
        start = int(re.search(r"start=(\d+)", url)[1])
        return {"count": 11, "positions": pages.get(start, [])}
    monkeypatch.setattr(net, "get_json", get_json)
    got = ats.eightfold("Forvia", "jobs.faurecia.com", {})
    assert len(got) == 11 and got[0]["location"] == "HANNOVER HQ,DE-NI,Germany" and got[-1]["url"].endswith("/job/2")
    assert "domain=faurecia.com" in asked[0] and len(asked) == 2 and got[0]["posted"].startswith("2026-")
    assert "eightfold" in ats.SCANNERS


def test_a_lever_site_in_the_eu_is_read(monkeypatch):
    """Mobileye's Lever board lives on Lever's EU host: api.lever.co answers 404 for it."""
    posting = [{"text": "Perception Engineer", "hostedUrl": "https://jobs.eu.lever.co/mobileye/1", "categories": {"location": "Munich"}}]
    asked = []

    def http(url, **k):
        asked.append(url)
        return (200, json.dumps(posting), url) if "api.eu.lever.co" in url else (404, "", url)
    monkeypatch.setattr(net, "http", http)
    got = ats.lever("Mobileye", "mobileye", {})
    assert [(g["title"], g["location"]) for g in got] == [("Perception Engineer", "Munich")] and "api.lever.co" in asked[0]


def test_dvinci_list_with_texts(monkeypatch):
    rows = [{"position": "Doktorand Robotik (w/m/d)", "jobPublicationURL": "https://jobs.uni.example/de/jobs/7/doktorand",
             "startDate": "2026-10-20", "tasks": "<ul><li>Wahrnehmung</li></ul>", "profile": "<p>Python</p>"},
            {"position": "", "jobPublicationURL": "https://jobs.uni.example/de/jobs/8/x"}]
    monkeypatch.setattr(net, "http", lambda url, **k: (200, json.dumps(rows), url))
    got = ats.dvinci("Uni X", "jobs.uni.example", {})
    assert len(got) == 1 and got[0]["url"].endswith("/7/doktorand") and "Wahrnehmung" in got[0]["desc"] and "Python" in got[0]["desc"]
    assert ats.ats_ref("https://jobs.uni.example/appo/public/jobWidgetLoader/abc.js") == ("dvinci", "jobs.uni.example")
    # FEV lists jobs in Riyadh and Tokyo too: the place comes from the posting's opening, so a job abroad can be told
    rows[0]["jobOpening"] = {"locations": [{"name": "Riyadh", "country": {"name": "Saudi Arabia", "isoA2": "SA"}}]}
    assert ats.dvinci("FEV", "career.fev.com", {})[0]["location"] == "Riyadh, Saudi Arabia"


def test_bite_widget_list(monkeypatch):
    sent = []

    def http(url, data=None, headers=None, **k):
        sent.append((url, data))
        if url.endswith("/jobs-api/main-listing.min.js"):
            return 200, 'var l=s.createClient({key:"ab12"}),a=1', url
        return 200, json.dumps({"jobPostings": [{"title": "Doktorand*in Robotik (w/m/d)", "url": "https://jobs.uni.example/jobposting/9f",
                                                 "address": {"city": "Ilmenau"}}, {"title": "", "url": "x"}]}), url
    monkeypatch.setattr(net, "http", http)
    got = ats.bite("Uni X", "uni-x:main-listing", {})
    assert [(r["url"], r["location"]) for r in got] == [("https://jobs.uni.example/jobposting/9f", "Ilmenau")]
    assert sent[1][1]["key"] == "ab12"  # the widget's own public key
    assert ats.ats_in('<div data-bite-jobs-api-listing="uni-x:main-listing"></div>', "https://uni.example/jobs") == ("bite", "uni-x:main-listing")


def test_posted_ok_reads_german_full_year_dates():
    assert sources.posted_ok("01.01.2026", 60) is False
    assert sources.posted_ok(date.today().strftime("%d.%m.%Y"), 60) is True


def test_a_posting_changed_while_the_search_read_it_keeps_the_change(home, monkeypatch):   # 0.30 O3
    from jobgambit.core.data import db
    with db() as con:
        con.executemany("insert into jobs(key, title, company, location, url, status, first_seen, data) values (?, 'Software Engineer',"
                        " 'X', 'London', ?, 'new', '2020-01-01', '{}')", [("q", "https://x/q"), ("u", "https://x/u")])
    page = "<html><body><p>" + "We build Python services for our customers and need a software engineer. " * 12 + "</p></body></html>"

    def http(url, timeout=20):
        if url.endswith("/q"):  # while the search reads it, the person marks it applied and saves a note
            with db() as con:
                con.execute("update jobs set status='applied', data=json_set(data, '$.mine', json('{\"saved\": true}')) where key='q'")
        return 200, page, url
    monkeypatch.setattr(net, "http", http)
    enrich.enrich(score.Matcher(PREFS, PROFILE))
    with db() as con:
        got = {r["key"]: (r["status"], json.loads(r["data"])) for r in con.execute("select key, status, data from jobs")}
    assert got["q"][0] == "applied" and got["q"][1]["mine"] == {"saved": True}
    assert got["u"][1].get("checked") and (home / "jobs" / "desc" / "u.txt").exists()


def test_a_broken_search_state_starts_empty(home):   # 0.30 O4
    path = search.state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"a":', encoding="utf-8")  # a crash while it was written
    assert search.load_state() == {"last_q": {}, "health": {}}
    search.save_state({"last_q": {"x": "2026-11-18"}, "health": {}})
    assert search.load_state()["last_q"] == {"x": "2026-11-18"}


def test_a_posting_address_given_as_a_list_of_lists_is_read():   # 20 Nov: it stopped the Board check
    from jobgambit.core import posting
    jp = {"title": "Engineer", "jobLocation": [{"address": [{"addressLocality": "Berlin", "addressCountry": "DE"}]}]}
    assert posting.from_jsonld(jp)["location"] == "Berlin, DE"


def test_enrich_keeps_what_it_read_when_the_run_is_cut_short(home, monkeypatch):
    """Nothing was saved from 31 Oct to 21 Nov: every read was kept for one write at the end, and the runs never got
    there. Each chunk is saved as it is read."""
    for i in range(4):
        _filtered(f"k{i}", f"Doktorand Robotik {i}")
    monkeypatch.setattr(enrich, "CHUNK", 2)
    calls = []
    page = '<script type="application/ld+json">{"@type": "JobPosting", "description": "%s"}</script>' % ("Robotik und Wahrnehmung. " * 40)

    def http(url, timeout=20):
        calls.append(url)
        if len(calls) == 3:
            raise KeyboardInterrupt  # the run stops here (the app closed, the computer slept)
        return 200, page, url
    monkeypatch.setattr(net, "http", http)
    with pytest.raises(KeyboardInterrupt):
        enrich.enrich(score.Matcher(PREFS, PROFILE))
    assert len(list((home / "jobs" / "desc").glob("*.txt"))) == 2


def test_workday_reads_every_page_and_only_the_country(monkeypatch):
    """Workday gives the total on the first page only (later ones say 0): the reader stopped at 40 of NVIDIA's 2,000,
    worldwide. It reads every page now, filtered by the country's facet (nested as on NVIDIA's site)."""
    facets = [{"facetParameter": "locationMainGroup", "values": [{"facetParameter": "locationHierarchy1", "values": [
        {"descriptor": "France", "id": "fr1", "count": 9}, {"descriptor": "Germany", "id": "de1", "count": 45}]}]}]
    asked = []

    def http(url, data=None, headers=None, timeout=25):
        asked.append(data)
        n = min(20, 45 - data["offset"])
        rows = [{"title": f"Engineer {data['offset'] + i}", "externalPath": f"/job/{data['offset'] + i}", "locationsText": "Munich"} for i in range(n)]
        return 200, json.dumps({"total": 45 if data["offset"] == 0 else 0, "jobPostings": rows, "facets": facets}), url
    monkeypatch.setattr(net, "http", http)
    got = ats.workday("NVIDIA", "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite", {"country": "DE", "country_name": "germany"})
    assert len(got) == 45 and len({r["url"] for r in got}) == 45
    assert [a["appliedFacets"] for a in asked if a["offset"] > 0] == [{"locationHierarchy1": ["de1"]}] * 2


def test_workday_retries_a_non_json_answer(monkeypatch):
    answers = iter([(200, "", "u"), (200, json.dumps({"total": 1, "jobPostings": [{"title": "Engineer", "externalPath": "/job/1"}]}), "u")])
    monkeypatch.setattr(net, "http", lambda url, data=None, headers=None, timeout=25: next(answers))
    monkeypatch.setattr(ats.time, "sleep", lambda s: None)
    assert len(ats.workday("X", "https://x.wd3.myworkdayjobs.com/Ext", {})) == 1


def test_a_page_without_text_is_not_read_again(home, monkeypatch):
    _filtered("k1", "Doktorand Robotik")
    asked = []
    monkeypatch.setattr(net, "http", lambda url, timeout=20: asked.append(url) or (200, "<p>Short.</p>", url))
    enrich.enrich(score.Matcher(PREFS, PROFILE))
    enrich.enrich(score.Matcher(PREFS, PROFILE))
    assert len(asked) == 1


def test_one_unreadable_posting_page_leaves_the_rest_of_the_board_check(home, monkeypatch):
    from jobgambit.core import posting
    from jobgambit.core.data import db
    old = (date.today() - timedelta(days=10)).isoformat()
    with db() as con:
        con.executemany("insert into jobs(key, title, company, url, status, first_seen, data) values (?, 'Engineer', 'X', ?, 'new', ?, '{}')",
                        [("bad", "https://x.example/bad", old), ("ok", "https://x.example/ok", old)])
    page = "<html><body><p>" + "We build Python services for our customers and need a software engineer. " * 12 + " Apply now</p></body></html>"
    monkeypatch.setattr(net, "http", lambda url, timeout=20: (200, page.replace("Python", "Bad") if "bad" in url else page, url))
    real = posting.job_posting
    monkeypatch.setattr(posting, "job_posting", lambda p: (_ for _ in ()).throw(AttributeError("odd page")) if "Bad" in p else real(p))
    enrich.enrich(score.Matcher(PREFS, PROFILE))
    with db() as con:
        checked = {r["key"]: json.loads(r["data"]).get("checked") for r in con.execute("select key, data from jobs")}
    assert checked == {"bad": None, "ok": date.today().isoformat()}


def test_a_search_started_in_the_app_logs_its_failure(home, monkeypatch, caplog):
    from jobgambit.app import jobs_api
    monkeypatch.setattr(search, "run", lambda: 1 / 0)
    jobs_api.run_logged()
    assert "search run failed" in caplog.text and "ZeroDivisionError" in caplog.text




def test_a_beesite_site_is_read_in_the_persons_country_by_name(monkeypatch):
    """BeeSite's country filter takes a tenant's own id (Mercedes: 329 = Germany): Porsche's and Daimler Truck's sites
    answered with nothing. The country is read by name from each posting instead."""
    item = lambda n, title, country, city: {"MatchedObjectDescriptor": {"PositionTitle": title, "PositionURI": f"https://jobs.porsche.com/{n}",
                                                                         "PositionLocation": [{"CountryName": country, "CityName": city}],
                                                                         "PublicationStartDate": "2026-11-20"}}
    asked = []
    monkeypatch.setattr(de, "get_json", lambda url: asked.append(url) or {"SearchResult": {"SearchResultItems": [
        item(1, "Robotics Engineer", "Germany", "Weissach"), item(2, "Sales Manager", "China", "Shanghai")]}})
    got = de.beesite("Porsche", "https://porsche-beesite-production-gjb.app.beesite.de", {"country": "DE", "country_name": "germany"})
    assert [(j["title"], j["location"]) for j in got] == [("Robotics Engineer", "Weissach, Germany")]
    assert "329" not in asked[0]
    assert len(de.beesite("Porsche", "https://x.app.beesite.de", {"country": "", "country_name": ""})) == 2  # several countries: all


def test_a_repost_from_another_source_keeps_the_first_source(home):
    """A posting judged on its title alone is judged again from a copy with a text; the copy's source becomes the row's,
    and the first source was lost, so coverage counted the job as found by the career site alone (review)."""
    from jobgambit.core.data import db
    m = score.Matcher(PREFS, PROFILE)
    store.store([sources.job("Ward helper", "NHS Leeds", "Leeds", "https://li/1", "linkedin")], m)
    store.store([{**sources.job("Ward helper", "NHS Leeds", "Leeds", "https://nhs.example/1", "career site"),
                  "desc": "Your profile\nPatient assessment and NEWS2 on every shift.\n" * 10}], m)
    with db() as con:
        source, data = con.execute("select source, data from jobs").fetchone()
    assert source == "career site" and set(json.loads(data)["seen"]) >= {"linkedin", "career site"}


def test_an_ai_pick_filed_by_another_reason_comes_back_when_that_reason_goes(home, monkeypatch):
    """A pick filed "[excluded]" (an exclude word), then judged off-topic again once the word is gone, kept its filtered
    status: held, but under Less relevant, and read by nothing (review). The pick puts it back on the Board."""
    from jobgambit.core import profile as pf
    from jobgambit.core.data import db
    pf.write("preferences", PREFS)
    _filtered("k_pick", "Perception Engineer (m/w/d)")
    with db() as con:
        con.execute("update jobs set why='[excluded] has Perception', data=? where key='k_pick'",
                    (json.dumps({"pick": {"at": "2026-11-22", "why": "camera perception is computer vision work"}}),))
    rescore.rescore()
    with db() as con:
        status, why = con.execute("select status, why from jobs where key='k_pick'").fetchone()
    assert status == "new" and "AI second look" in why


def test_germantechjobs_feed_reads_title_company_and_text(monkeypatch):
    item = ('<item><title>{t} @ {c} [50.000 - 60.000 €]</title><link>https://germantechjobs.de/jobs/{s}?utm_source=our_rss_feed</link>'
            '<pubDate>Sat, 21 Nov 2026 15:44:22 GMT</pubDate><description>&lt;b&gt;Requirements:&lt;/b&gt;&lt;ul&gt;&lt;li&gt;C++ and ROS 2&lt;/li&gt;&lt;/ul&gt;'
            '</description></item>')
    rss = ('<?xml version="1.0" encoding="utf-8"?><rss><channel>' + item.format(t="Robotics Engineer (m/w/d)", c="Acme GmbH", s="a")
           + item.format(t="Data Engineer", c="Beta AG", s="b") + '</channel></rss>')
    monkeypatch.setattr(de, "http", lambda url, **k: (200, rss, url))
    got = de.germantechjobs("", {"days": 3})
    assert [(j["title"], j["company"], j["url"], j["posted"]) for j in got] == [
        ("Robotics Engineer", "Acme GmbH", "https://germantechjobs.de/jobs/a", ""),  # pubDate is the feed's build time
        ("Data Engineer", "Beta AG", "https://germantechjobs.de/jobs/b", "")]
    assert "ROS 2" in got[0]["desc"] and "germantechjobs" in de.FEEDS




def test_a_search_remembers_what_each_word_found(home, monkeypatch):
    """A board returns at most so many postings a search (LinkedIn 50): a word that hits that cap misses postings, and
    nothing said so. Each search's count is kept, with whether it hit the cap."""
    from jobgambit.core import profile as pf
    pf.write("preferences", {**pf.Preferences().model_dump(), "targets": [{"code": "DE"}], "titles": ["Staff Nurse"],
                             "keywords": {"en": ["Midwife"]}, "remote": "onsite"})
    hits = lambda q: [sources.job(f"{q} {i}", f"Clinic {i}", "Leeds", f"https://li/{q}/{i}", "linkedin") for i in range(50 if q == "Staff Nurse" else 3)]
    monkeypatch.setattr(queries, "pack_sources", lambda cc: ({}, {}, set()))
    monkeypatch.setattr(boards, "global_boards", lambda cc: {"linkedin": lambda q, ctx: hits(q)})
    for name in ("seed", "probe", "learn_all"):
        monkeypatch.setattr(search.sites, name, lambda *a, **k: 0)
    monkeypatch.setattr(search.sites, "active", lambda: [])
    monkeypatch.setattr(enrich, "enrich", lambda *a, **k: None)
    monkeypatch.setattr(search, "after_search", lambda *a, **k: None)
    monkeypatch.setattr(search.time, "sleep", lambda s: None)
    search.run()
    got = search.load_state()["queries"]["linkedin:DE"]
    assert got["Staff Nurse"]["n"] == 50 and got["Staff Nurse"]["cap"] is True and got["Staff Nurse"]["at"] == date.today().isoformat()
    assert got["Midwife"]["n"] == 3 and got["Midwife"]["cap"] is False and got["Midwife"]["err"] == "" and got["Midwife"]["days"] >= 1


def test_a_search_keeps_what_others_saved_meanwhile(home, monkeypatch):
    """A search loads the state file at its start and saved that copy up to two hours later: what the app saved meanwhile
    was lost (score_version: then all postings are judged again; sites_seeded: the once-only link check runs again)."""
    from jobgambit.core import profile as pf
    pf.write("preferences", {**pf.Preferences().model_dump(), "targets": [{"code": "DE"}], "titles": ["Nurse"], "remote": "onsite"})

    def board(q, ctx):  # while the search runs, the app finishes a re-judge and the link check
        search.patch_state(score_version="later", sites_seeded=True)
        return [sources.job("Nurse", "Clinic", "Leeds", "https://li/1", "linkedin")]
    monkeypatch.setattr(queries, "pack_sources", lambda cc: ({}, {}, set()))
    monkeypatch.setattr(boards, "global_boards", lambda cc: {"linkedin": board})
    for name in ("seed", "probe", "learn_all"):
        monkeypatch.setattr(search.sites, name, lambda *a, **k: 0)
    monkeypatch.setattr(search.sites, "active", lambda: [])
    monkeypatch.setattr(search.rescore, "migrate", lambda: 0)
    monkeypatch.setattr(enrich, "enrich", lambda *a, **k: None)
    monkeypatch.setattr(search, "after_search", lambda *a, **k: None)
    monkeypatch.setattr(search.time, "sleep", lambda s: None)
    search.patch_state(health={"google": {"streak": 31, "error": "no job data"}})  # a source taken out: no longer shown as broken
    search.run()
    st = search.load_state()
    assert st["score_version"] == "later" and st["sites_seeded"] is True and st["health"]["linkedin"]["count"] == 1
    assert "google" not in st["health"]


def test_older_successfactors_sites_are_read_from_their_xml_feed(monkeypatch):
    """IAV and EDAG list their postings only in the old SuccessFactors XML feed (live 24 Nov: 13 and 32 postings);
    EDAG's XML has a character a strict parser refuses, so it is read posting by posting."""
    feed = ("<?xml version='1.0'?><Job-Listing>\n<Job>\n<JobTitle><![CDATA[Cloud Solution Architect]]></JobTitle>\n"
            "<Job-Description><![CDATA[<p>Job-ID: 23057</p><p>Berlin, cloud work.</p>]]></Job-Description>\n<ReqId>23057</ReqId>\n</Job>\n"
            "<Job>\n<JobTitle><![CDATA[*CFRP-Designer]]></JobTitle>\n<Job-Description><![CDATA[CATIA V5 \x01 & more]]></Job-Description>\n"
            "<ReqId>881</ReqId>\n<label>Segment</label><value>Vehicle</value>\n</Job>\n</Job-Listing>")
    asked = []
    monkeypatch.setattr(de, "http", lambda url, **k: asked.append(url) or (200, feed, url))
    got = de.SCANNERS["successfactors_xml"]("IAV", "career5.successfactors.eu:iavgmbh", {})
    assert asked == ["https://career5.successfactors.eu/career?company=iavgmbh&career_ns=job_listing_summary&resultType=XML"]
    assert [(j["title"], j["url"]) for j in got] == [
        ("Cloud Solution Architect", "https://career5.successfactors.eu/career?company=iavgmbh&career_job_req_id=23057&career_ns=job_listing"),
        ("*CFRP-Designer", "https://career5.successfactors.eu/career?company=iavgmbh&career_job_req_id=881&career_ns=job_listing")]
    assert "Berlin, cloud work." in got[0]["desc"] and got[0]["company"] == "IAV"


def test_career_sites_say_the_country_their_hiring_system_names(monkeypatch):
    """Ashby's "Remote" with addressCountry "United States", Lever's country "US", SmartRecruiters' full place: the
    country goes with the place, so a posting abroad is told (live answers, 24 Nov)."""
    answers = {"ashby": {"jobs": [{"title": "Robotics Engineer", "location": "Remote", "jobUrl": "https://jobs.ashbyhq.com/x/1",
                                   "address": {"postalAddress": {"addressCountry": "United States"}}},
                                  {"title": "Perception Engineer", "location": "Munich, Germany", "jobUrl": "https://jobs.ashbyhq.com/x/2",
                                   "address": {"postalAddress": {"addressCountry": "Germany"}}}]},
               "lever": [{"text": "Robotics Engineer", "country": "US", "hostedUrl": "https://jobs.lever.co/x/1",
                          "categories": {"location": "Austin, TX", "allLocations": ["Austin, TX"]}}],
               "smartrecruiters": {"totalFound": 1, "content": [{"name": "Robotics Engineer", "id": "1", "location": {
                   "city": "Hamburg", "country": "de", "fullLocation": "Hamburg, HH, Germany"}}]}}
    monkeypatch.setattr(ats.net, "get_json", lambda url, **k: next(v for k_, v in answers.items() if k_ in url))
    assert [j["location"] for j in ats.ashby("X", "x", {})] == ["Remote, United States", "Munich, Germany"]
    assert ats.lever("X", "x", {})[0]["location"] == "Austin, TX, United States"
    assert ats.smartrecruiters("X", "x", {})[0]["location"] == "Hamburg, HH, Germany"


def test_dspace_is_read_from_its_job_finder_page(monkeypatch):
    """dSPACE's job finder carries every posting in its results-data (live 24 Nov: 62 postings), places abroad named."""
    rows = [{"href": "/en/pub/home/career/jobfinder/stellen.cfm?fuseaction=einzel&jid=38208&t=Recruiter", "location": "Paderborn",
             "title": "Recruiter (m/w/d)"},
            {"href": "/en/pub/home/career/jobfinder/stellen.cfm?fuseaction=einzel&jid=38207&t=Writer", "location": "Zagreb, Croatia - Remote",
             "title": "Technical Writer (m/f) Software Products"}]
    import html
    page = f"<job-finder :filter-data='{{}}'\n\t:results-data='{html.escape(json.dumps(rows))}'\n></job-finder>"
    ref = "https://www.dspace.com/en/pub/home/career/jobfinder.cfm"
    monkeypatch.setattr(de, "http", lambda url, **k: (200, page, url))
    got = de.SCANNERS["dspace"]("dSPACE", ref, {})
    assert [(j["title"], j["location"], j["url"]) for j in got] == [
        ("Recruiter", "Paderborn", "https://www.dspace.com/en/pub/home/career/jobfinder/stellen.cfm?fuseaction=einzel&jid=38208&t=Recruiter"),
        ("Technical Writer Software Products", "Zagreb, Croatia - Remote",
         "https://www.dspace.com/en/pub/home/career/jobfinder/stellen.cfm?fuseaction=einzel&jid=38207&t=Writer")]


def test_a_second_search_process_waits(home):
    """The hourly LinkedIn batch runs in its own process: it must not start while the daily search runs."""
    from jobgambit.core import data
    with data.locked("search"):  # held as another process would
        assert search.run("linkedin") == "A search is already running."
