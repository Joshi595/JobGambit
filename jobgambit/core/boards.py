"""The job boards searched with the person's words: LinkedIn, Indeed, Glassdoor and the regional ones through JobSpy
(each search returns at most its board's cap), how many applied to a LinkedIn posting, and the free remote-job feeds."""
import logging
import re
import urllib.parse
from datetime import date, datetime

from jobgambit.core import liveness, net, sources

# ---------------------------------------------------------------- big boards through JobSpy
JOBSPY_ERRORS = {}
_catch = logging.Handler(logging.ERROR)
# JobSpy logs as "jobspy.<site>" (older versions "JobSpy:<site>"): the site is the last part either way
_catch.emit = lambda record: JOBSPY_ERRORS.setdefault(re.split(r"[:.]", record.name)[-1].lower(), []).append(record.getMessage())
logging.getLogger("jobspy").addHandler(_catch)  # every site's logger sends its errors up here
# Regional boards JobSpy reads, by target country.
REGIONAL = {"naukri": {"IN"}, "bayt": {"AE", "SA", "QA", "KW", "BH", "OM", "EG", "JO", "LB"}, "bdjobs": {"BD"},
            "hellowork": {"FR"}, "zip_recruiter": {"US", "CA"}}
GLASSDOOR = {"AR", "AU", "AT", "BE", "BR", "CA", "FR", "DE", "HK", "IN", "IE", "IT", "MY", "MX", "NL", "NZ", "SG", "ES", "CH", "GB",
             "US", "VN"}


def jobspy(site, query, ctx, n=60):
    from jobspy import scrape_jobs
    df = scrape_jobs(site_name=[site], search_term=query, google_search_term=f"{query} jobs in {ctx['location']}",
                     location=ctx["location"], country_indeed=ctx["country_name"], hours_old=ctx["days"] * 24,
                     results_wanted=n, is_remote=ctx.get("remote") == "remote", description_format="html",
                     distance=ctx.get("distance") or 50,  # miles around the place (the person's radius)
                     job_type="internship" if ctx.get("kind") == "internship" else None,  # Indeed, Glassdoor, Google
                     fetch_description=site in ("glassdoor",), verbose=0)
    val = lambda v: "" if v is None or str(v) == "nan" else str(v)
    return [sources.job(val(r.get("title")), val(r.get("company")), val(r.get("location")), val(r.get("job_url_direct")) or val(r.get("job_url")),
                site, val(r.get("date_posted")), val(r.get("description")), ctx["country"])
            for r in df.to_dict("records") if val(r.get("title"))]


BLOCKED = {}  # board -> the day it answered 429: no more requests to it that day


def parse_applicants(page: str) -> dict | None:
    """{n, text} from LinkedIn's public job page: "39 applicants" (39), "Over 200 applicants" (200), "Be among the first
    25 applicants" (0: hardly anyone yet)."""
    cap = re.search(r'class="num-applicants__caption[^"]*"[^>]*>\s*([^<]+?)\s*<', page or "")
    if not cap:
        return None
    text = " ".join(cap[1].split())
    n = re.search(r"\d[\d,.]*", text)
    return {"n": 0 if re.search(r"among the first|unter den ersten", text, re.I) else int(re.sub(r"\D", "", n[0])) if n else 0,
            "text": text}


def applicants(url: str) -> dict | None:
    """How many applied, for a LinkedIn posting (its public page, no login; other boards don't show it). One request;
    after a 429 none for the rest of the day. None when unknown."""
    if not re.search(liveness.LINKEDIN_JOB, url or "") or BLOCKED.get("linkedin") == date.today().isoformat():
        return None
    status, page, _ = net.http(liveness.check_url(url), timeout=20)
    if status == 429:
        BLOCKED["linkedin"] = date.today().isoformat()
        return None
    got = parse_applicants(page) if status == 200 else None
    return {**got, "at": date.today().isoformat()} if got else None


CAPS = {"linkedin": 50, "indeed": 100, "glassdoor": 30}  # postings a board returns a search at most (else REGIONAL_CAP)
REGIONAL_CAP = 40


def global_boards(country: str) -> dict:
    # ponytail: Google Jobs left out: JobSpy 1.4 gets "no job data returned" from it (2026-10), so it only used up 18
    # searches a run. Put "google": lambda q, c: jobspy("google", q, c, 30) back when a JobSpy update reads it again.
    boards = {b: (lambda s: lambda q, c: jobspy(s, q, c, CAPS[s]))(b) for b in ("linkedin", "indeed")}
    if country in GLASSDOOR:
        boards["glassdoor"] = lambda q, c: jobspy("glassdoor", q, c, CAPS["glassdoor"])
    for site, where in REGIONAL.items():
        if country in where:
            boards[site] = (lambda s: lambda q, c: jobspy(s, q, c, REGIONAL_CAP))(site)
    return boards


def cap(board: str) -> int | None:
    """The most a search on this board returns (None: not known, a pack's own board)."""
    return CAPS.get(board) or (REGIONAL_CAP if board in REGIONAL else None)


# ---------------------------------------------------------------- free remote-job feeds (keyless); each asks to link back to the posting
def jobicy(query, ctx):
    d = net.get_json(f"https://jobicy.com/api/v2/remote-jobs?count=50&tag={urllib.parse.quote(query)}")
    return [sources.job(r.get("jobTitle"), r.get("companyName"), r.get("jobGeo") or "Remote", r.get("url"), "jobicy", r.get("pubDate"),
                r.get("jobDescription") or "") for r in d.get("jobs", [])]


def himalayas(query, ctx):
    d = net.get_json(f"https://himalayas.app/jobs/api/search?q={urllib.parse.quote(query)}&limit=50")
    return [sources.job(r.get("title"), r.get("companyName"), ", ".join(r.get("locationRestrictions") or []) or "Remote",
                r.get("applicationLink") or r.get("guid"), "himalayas",
                datetime.fromtimestamp(r["pubDate"]).date().isoformat() if isinstance(r.get("pubDate"), (int, float)) else "",
                r.get("description") or "") for r in d.get("jobs", [])]


def remoteok(query, ctx):
    rows = net.get_json("https://remoteok.com/api")[1:]  # first item is the legal notice
    words = query.lower().split()
    return [sources.job(r.get("position"), r.get("company"), r.get("location") or "Remote", r.get("url"), "remoteok", r.get("date"),
                r.get("description") or "") for r in rows
            if all(w in f"{r.get('position', '')} {' '.join(r.get('tags') or [])}".lower() for w in words)]


# ponytail: remoteok left out (24 Nov): nothing in 31 runs; its feed is its newest 100 postings, 64 of them US-only,
# and even any-word matching found none open to Germany or Europe. Put "remoteok": remoteok back if that changes.
REMOTE_BOARDS = {"jobicy": jobicy, "himalayas": himalayas}
