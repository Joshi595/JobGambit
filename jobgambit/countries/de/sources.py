"""Germany pack: national boards and German career portals (ported from the original pipeline's jobs.py)."""
import datetime
import email.utils
import html
import json
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET

from jobgambit.core.net import get_json, http, plain, web
from jobgambit.core.sources import job

AA = {"X-API-Key": "jobboerse-jobsuche", "accept": "application/json"}  # the public client key arbeitsagentur.de itself uses


# Offer types (angebotsart) per job type: 1 = regular jobs, 34 = internships, trainee and working-student jobs, 4 = Ausbildung.
OFFERS = {"student": (34,), "internship": (34,), "graduate": (34,), "apprenticeship": (4,), "thesis": (1, 34)}
# Job types a board filters by itself: searched with the person's plain words (a "Werkstudent" in front only narrows it).
TYPED = {"arbeitsagentur": {"student", "internship", "graduate", "apprenticeship"}}


def arbeitsagentur(query, ctx):
    """Federal employment agency (v6), in the offer types of the job types the query is for (ctx["kind"], "a+b")."""
    out = []
    for offer in sorted({o for k in ctx.get("kind", "").split("+") for o in OFFERS.get(k, (1,))}):
        for pg in range(1, ctx.get("pages", 3) + 1):
            # no "wo" (place): it wants German place names; the score judges the distance instead
            q = urllib.parse.urlencode({"was": query, "angebotsart": offer, "veroeffentlichtseit": min(ctx["days"], 100),
                                        "size": 100, "page": pg})
            status, body, _ = http(f"https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs?{q}", headers=AA)
            if status != 200:
                raise RuntimeError(f"HTTP {status}")
            rows = json.loads(body).get("ergebnisliste", [])
            for r in rows:
                ref, title = r.get("referenznummer"), r.get("stellenangebotsTitel")
                if ref and title:
                    loc = ((r.get("stellenlokationen") or [{}])[0].get("adresse") or {}).get("ort", "")
                    out.append({**job(title, r.get("firma", ""), loc, "https://www.arbeitsagentur.de/jobsuche/jobdetail/" + urllib.parse.quote(ref),
                                      "arbeitsagentur", r.get("aktuelleVeroeffentlichungsdatum", ""), country="DE"),
                                **({"apply_url": web(r["externeURL"])} if web(r.get("externeURL")) else {})})
            if len(rows) < 100:
                break
    return out


def stepstone_rows(page):
    for m in re.finditer(r'"items":(?=\[\{)', page):
        try:
            rows = json.JSONDecoder().raw_decode(page, m.end())[0]
        except ValueError:
            continue
        if rows[0].get("datePosted"):
            return rows
    return []


def stepstone(query, ctx):
    out, since = [], (datetime.date.today() - datetime.timedelta(days=ctx["days"])).isoformat()
    age = "ag=age_1&" if ctx["days"] <= 1 else "ag=age_7&" if ctx["days"] <= 7 else ""
    for pg in range(1, 6):
        status, body, _ = http(f"https://www.stepstone.de/jobs/{urllib.parse.quote(query.lower().replace(' ', '-'))}/in-deutschland?{age}page={pg}")
        if status != 200:
            raise RuntimeError(f"HTTP {status}")
        rows = stepstone_rows(body)
        out += [job(r.get("title"), r.get("companyName") or "", r.get("location") or "", r.get("url"), "stepstone", r["datePosted"][:10], country="DE")
                for r in rows if r.get("title") and r.get("url") and r["datePosted"][:10] >= since]
        if len(rows) < 25:
            break
        time.sleep(0.5)
    return out


def arbeitnow(query, ctx):
    """Arbeitnow's DACH feed, newest first. It ignores search terms; the score filters."""
    out = []
    for p in range(1, 4):
        try:
            d = get_json(f"https://www.arbeitnow.com/api/job-board-api?page={p}")
        except RuntimeError:
            if p == 1:
                raise
            break
        out += [job(r["title"], r.get("company_name") or "", r.get("location") or "", r.get("url"), "arbeitnow",
                    datetime.date.fromtimestamp(r["created_at"]).isoformat() if r.get("created_at") else "", r.get("description") or "", "DE")
                for r in d.get("data", [])]
        if not (d.get("links") or {}).get("next"):
            break
    return out


def bund_rss(query, ctx):
    """service.bund.de RSS: the newest public-sector postings (it ignores search terms)."""
    status, body, _ = http("https://www.service.bund.de/Content/Globals/Functions/RSSFeed/RSSGenerator_Stellen.xml")
    if status != 200:
        raise RuntimeError(f"HTTP {status}")
    field = lambda label, d: html.unescape(re.sub(r"<[^>]+>", "", (re.search(rf"{label}:\s*(.*?)<br", d, re.S) or [""] * 2)[1])).strip()
    return [job(i.findtext("title"), field("Arbeitgeber", d), field("Ort", d), i.findtext("guid") or i.findtext("link"), "service.bund.de",
                email.utils.parsedate_to_datetime(i.findtext("pubDate")).date().isoformat() if i.findtext("pubDate") else "", country="DE")
            for i in ET.fromstring(body).iter("item") for d in [i.findtext("description") or ""]]


def beesite(name, ref, ctx):
    """milch & zucker search backend (Mercedes-Benz, Porsche, Daimler Truck). ref: https://<tenant>.app.beesite.de.
    Its country filter takes each tenant's own ids (Mercedes: 329 = Germany; Porsche and Daimler Truck answered nothing
    to it), so every posting is read and kept by its country's name (one target country: ctx country_name)."""
    out, first, want = [], 1, ctx.get("country_name") or ""
    while first < 4000:
        q = {"LanguageCode": "EN", "SearchParameters": {"FirstItem": first, "CountItem": 100, "Sort": [{"Criterion": "PublicationStartDate", "Direction": "DESC"}],
             "MatchedObjectDescriptor": ["PositionID", "PositionTitle", "PositionURI", "PositionLocation.CityName",
                                         "PositionLocation.CountryName", "PublicationStartDate"]}, "SearchCriteria": []}
        items = get_json(f"{ref.rstrip('/')}/search?data={urllib.parse.quote(json.dumps(q))}").get("SearchResult", {}).get("SearchResultItems") or []
        for d in (i.get("MatchedObjectDescriptor") or {} for i in items):
            places = [c for c in d.get("PositionLocation") or [] if not want or (c.get("CountryName") or "").lower() == want]
            if places:
                out.append(job(html.unescape(re.sub(r"<[^>]+>", " ", d.get("PositionTitle") or "")), name,
                               " / ".join(f"{c.get('CityName', '')}, {c.get('CountryName', '')}".strip(", ") for c in places),
                               d.get("PositionURI"), "career site", d.get("PublicationStartDate")))
        first += 100
        if len(items) < 100:
            break
    return out


def successfactors_xml(name, ref, ctx):
    """Older SuccessFactors sites (IAV, EDAG): the public XML feed of every posting. ref "<host>:<company id>"
    (career5.successfactors.eu:iavgmbh). The feed names no place. Its XML can be broken (EDAG, 24 Nov: a stray character
    a strict parser refuses), so it is read posting by posting."""
    host, company = ref.split(":", 1)
    status, body, _ = http(f"https://{host}/career?company={company}&career_ns=job_listing_summary&resultType=XML")
    if status != 200:
        raise RuntimeError(f"HTTP {status}")
    field = lambda tag, block: (re.search(rf"<{tag}>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</{tag}>", block, re.S) or [None, ""])[1].strip()
    out = []
    for block in re.findall(r"<Job>(.*?)</Job>", body, re.S):
        title, rid = html.unescape(field("JobTitle", block)), field("ReqId", block)
        if title and rid.isdigit():
            out.append(job(title, name, "", f"https://{host}/career?company={company}&career_job_req_id={rid}&career_ns=job_listing",
                           "career site", desc=plain(field("Job-Description", block))))
    return out


def dspace(name, ref, ctx):
    """dSPACE's own job finder: every posting sits in the page's results-data (title, place, link). ref: the page."""
    status, body, _ = http(ref)
    found = re.search(r":results-data='(.*?)'\s", body or "", re.S)
    if status != 200 or not found:
        raise RuntimeError(f"HTTP {status}" if status != 200 else "no job list in the page")
    return [job(r["title"], name, r.get("location") or "", urllib.parse.urljoin(ref, r["href"]), "career site")
            for r in json.loads(html.unescape(found[1])) if r.get("title") and r.get("href")]


def karriere_nrw(name, ref, ctx):
    """Public-sector portal of North Rhine-Westphalia (universities): one call returns every posting."""
    return [job(r.get("title"), r.get("authority") or name, r.get("location") or "", f"https://karriere.nrw/stellenausschreibung/{r.get('uuid')}",
                "karriere.nrw", r.get("published"), country="DE")
            for r in get_json(ref)["items"] if r.get("jobtype") == "joboffer"]




RESEARCH_WORDS = ["wissenschaftlicher Mitarbeiter", "Doktorand", "PhD", "Postdoc", "Promotionsstelle"]


def aa_research(query, ctx):
    """Research posts (PhD, postdoc, research assistant) at the federal employment agency, whatever their subject: for
    people who look for PhD / research jobs, whose own words rarely appear in titles like "Wissenschaftliche/r
    Mitarbeiter/in (E13)". Universities and institutes post there; the score and the posting's text pick what fits."""
    if "phd" not in (ctx.get("job_types") or []):
        return []
    from jobgambit.core.score import RESEARCH_ORG
    found = {}
    for word in RESEARCH_WORDS:
        for r in arbeitsagentur(word, {**ctx, "kind": "", "pages": 10}):
            # a research post, not "PHD Pflege & Hilfe Daheim GmbH" matching the word PhD
            if re.search(RESEARCH_TITLE, r["title"]) or re.search(RESEARCH_ORG, r["company"], re.I):
                found[r["url"]] = r
    return list(found.values())


RESEARCH_TITLE = re.compile(r"(?i)wissenschaftl|doktorand|\bph\.?\s?d\b|post-?doc|promotion|research|forsch")


def aa_text(url):
    """A federal-employment-agency posting's own text, from the agency's job-detail API (its page is built by JavaScript).
    (status, text): 404 means the posting was taken down."""
    import base64
    ref = urllib.parse.unquote(url.rstrip("/").rsplit("/", 1)[-1])
    status, body, _ = http("https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v4/jobdetails/"
                           + base64.b64encode(ref.encode()).decode(), headers=AA)
    if status != 200 or not body.lstrip().startswith("{"):
        return status, ""
    d = json.loads(body)
    return status, "\n\n".join(x for x in (d.get("stellenangebotsTitel"), d.get("stellenangebotsBeschreibung")) if x)


def germantechjobs(query, ctx):
    """GermanTechJobs' feed: about 1,300 German tech postings, each with its requirements, tasks and technologies. The
    feed names no place (the site lists German jobs only) and no posting date: its pubDate is when the feed was built
    (21 Nov: all 1,342 within seconds), so a posting ages from the day JobGambit first saw it."""
    status, body, _ = http("https://germantechjobs.de/rss")
    if status != 200:
        raise RuntimeError(f"HTTP {status}")
    out = []
    for i in ET.fromstring(body.encode()).iter("item"):
        m = re.match(r"(.+?) @ (.+?)(?: \[[^\]]*\])?$", (i.findtext("title") or "").strip())  # "<role> @ <company> [salary]"
        if m and i.findtext("link"):
            out.append(job(m[1], m[2], "Germany", i.findtext("link").split("?")[0], "germantechjobs", "", desc=i.findtext("description") or ""))
    return out


BOARDS = {"arbeitsagentur": arbeitsagentur, "arbeitsagentur research": aa_research, "stepstone": stepstone,
          "arbeitnow": arbeitnow, "service.bund.de": bund_rss, "germantechjobs": germantechjobs}
SCANNERS = {"beesite": beesite, "karriere_nrw": karriere_nrw, "successfactors_xml": successfactors_xml, "dspace": dspace}
FEEDS = {"arbeitnow", "service.bund.de", "arbeitsagentur research", "germantechjobs"}  # ignore the query: once per run, not per search term
FEED_DAYS = {"arbeitsagentur research": 30}  # how far back a feed looks (others: 3 days)
DESCRIBE = {r"arbeitsagentur\.de/jobsuche/jobdetail/": aa_text}  # a posting's text when its page is built by JavaScript
