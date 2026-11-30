"""Company career sites on common hiring systems (Greenhouse, Ashby, Lever, Workday, SuccessFactors, d.vinci,
Eightfold…): each reader lists every posting on one company's site, `fn(company_name, ref, ctx) -> [job dicts]`; and
which hiring system a link or page belongs to (ats_ref, find_ats)."""
import html
import json
import re
import time
import urllib.parse

from jobgambit.core import net, pages, places, sources

# ---------------------------------------------------------------- company career sites (public JSON of each hiring system)
def greenhouse(name, ref, ctx):
    d = net.get_json(f"https://boards-api.greenhouse.io/v1/boards/{ref}/jobs?content=true")
    return [sources.job(r.get("title"), name, (r.get("location") or {}).get("name"), r.get("absolute_url"), "career site",
                r.get("updated_at"), html.unescape(r.get("content") or "")) for r in d["jobs"]]


def with_country(where: str, country: str) -> str:
    """The place, followed by the country the hiring system names when the place doesn't say it ("Remote" with "United
    States"): places.country_of can tell it then (as BeeSite's and d.vinci's readers do since 0.35)."""
    return f"{where}, {country}" if country and country.lower() not in where.lower() else where


def ashby(name, ref, ctx):
    d = net.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{ref}")
    country = lambda r: ((r.get("address") or {}).get("postalAddress") or {}).get("addressCountry") or ""
    return [sources.job(r.get("title"), name, with_country(" / ".join([r.get("location") or ""] + [s.get("location", "") for s in
                                                                                                 r.get("secondaryLocations") or []]), country(r)),
                r.get("jobUrl"), "career site", r.get("publishedAt"), r.get("descriptionPlain") or "") for r in d["jobs"]]


def lever(name, ref, ctx):
    from babel import Locale
    try:
        d = net.get_json(f"https://api.lever.co/v0/postings/{ref}?mode=json")
    except RuntimeError:  # a board on Lever's EU host (Mobileye): the global API answers 404
        d = net.get_json(f"https://api.eu.lever.co/v0/postings/{ref}?mode=json")
    country = lambda r: Locale("en").territories.get((r.get("country") or "").upper(), "")  # "US" -> "United States"
    return [sources.job(r.get("text"), name, with_country(" / ".join((r.get("categories") or {}).get("allLocations")
                                                                     or [(r.get("categories") or {}).get("location") or ""]), country(r)),
                r.get("hostedUrl"), "career site", "", r.get("descriptionPlain") or "") for r in d]


def eightfold(name, ref, ctx):
    """Eightfold (Forvia: Faurecia and Hella): the public job list its careers page reads, 10 a page. ref: the careers
    host (jobs.faurecia.com); the company's domain is the host without its first part."""
    from datetime import datetime
    domain, out, start = ref.split(".", 1)[1], [], 0
    while start < 3000:
        d = net.get_json(f"https://{ref}/api/apply/v2/jobs?" + urllib.parse.urlencode({"domain": domain, "start": start, "num": 10}))
        rows = d.get("positions") or []
        for p in rows:
            when = datetime.fromtimestamp(p["t_create"]).date().isoformat() if p.get("t_create") else ""
            out.append(sources.job(p.get("name"), name, " / ".join(p.get("locations") or [p.get("location") or ""]), p.get("canonicalPositionUrl"),
                           "career site", when))
        start += len(rows)
        if not rows or start >= (d.get("count") or 0):
            break
    return out


def personio(name, ref, ctx):
    import xml.etree.ElementTree as ET
    status, body, _ = net.http(f"https://{ref}.jobs.personio.de/xml")
    if status != 200:
        raise RuntimeError(f"HTTP {status}")
    return [sources.job(p.findtext("name"), name, p.findtext("office") or "", f"https://{ref}.jobs.personio.de/job/{p.findtext('id')}",
                "career site", p.findtext("createdAt") or "", " ".join(d.findtext("value") or "" for d in p.iter("jobDescription")))
            for p in ET.fromstring(body).iter("position") if p.findtext("name")]


def smartrecruiters(name, ref, ctx):
    out, offset = [], 0
    while offset < 3000:
        d = net.get_json(f"https://api.smartrecruiters.com/v1/companies/{ref}/postings?limit=100&offset={offset}"
                     + (f"&country={ctx['country'].lower()}" if ctx.get("country") else ""))
        out += [sources.job(r.get("name"), name, (r.get("location") or {}).get("fullLocation")  # "Hamburg, HH, Germany": the country by name
                            or ", ".join(filter(None, [(r.get("location") or {}).get("city"), (r.get("location") or {}).get("country")])),
                    f"https://jobs.smartrecruiters.com/{ref}/{r.get('id')}", "career site", r.get("releasedDate")) for r in d.get("content", [])]
        offset += 100
        if offset >= d.get("totalFound", 0):
            break
    return out


def workday_facet(facets, country):
    """{facet: [id]} for the value named like the country, wherever the site nests it (NVIDIA: locationMainGroup ›
    locationHierarchy1 › "Germany"; others: locationCountry › "Germany")."""
    for f in facets or []:
        for v in f.get("values") or []:
            if "values" in v:
                hit = workday_facet([v], country)
                if hit:
                    return hit
            elif (v.get("descriptor") or "").strip().lower() == country:
                return {f["facetParameter"]: [v["id"]]}
    return {}


def workday(name, ref, ctx):
    """ref: the public site URL, https://<tenant>.wd<N>.myworkdayjobs.com/<site>. Only the country's postings when the
    site has a facet for it (else its name as the search text). The total comes with the first page only."""
    u = urllib.parse.urlparse(ref)
    base, site = f"https://{u.netloc}", u.path.strip("/").split("/")[-1]
    api, country = f"{base}/wday/cxs/{u.netloc.split('.')[0]}/{site}/jobs", ctx.get("country_name", "")

    def ask(offset, facets, text):
        for wait in (5, 20, None):  # Workday answers a burst with an empty page: wait and ask again
            try:
                return net.get_json(api, {"limit": 20, "offset": offset, "searchText": text, "appliedFacets": facets})
            except ValueError:
                if wait is None:
                    raise
                time.sleep(wait)

    d, facets, text = ask(0, {}, ""), {}, ""
    if country:
        facets = workday_facet(d.get("facets"), country)
        text = "" if facets else country
        d = ask(0, facets, text)
    out, offset, total = [], 0, d.get("total", 0)
    while True:
        posts = d.get("jobPostings", [])
        out += [sources.job(r.get("title"), name, r.get("locationsText", ""), f"{base}/{site}{r.get('externalPath', '')}", "career site") for r in posts]
        offset += 20
        if not posts or offset >= min(total, 1000):
            return out
        d = ask(offset, facets, text)


def recruitee(name, ref, ctx):
    d = net.get_json(f"https://{ref}.recruitee.com/api/offers/")
    return [sources.job(r.get("title"), name, f"{r.get('city') or ''} {r.get('country') or ''}", r.get("careers_url"), "career site",
                r.get("published_at"), f"{r.get('description') or ''} {r.get('requirements') or ''}") for r in d.get("offers", [])]


def workable(name, ref, ctx):
    d = net.get_json(f"https://apply.workable.com/api/v1/widget/accounts/{ref}?details=true")
    return [sources.job(r.get("title"), name, ", ".join(filter(None, [r.get("city"), r.get("country")])), r.get("url") or r.get("shortlink"),
                "career site", r.get("published_on"), r.get("description") or "") for r in d.get("jobs", [])]


def teamtailor(name, ref, ctx):
    """ref: the career site host, e.g. example.teamtailor.com. Its public feed is RSS with tt:city / tt:country."""
    import email.utils
    status, body, _ = net.http(f"https://{ref}/jobs.rss")
    if status != 200:
        raise RuntimeError(f"HTTP {status}")
    tag = lambda item, t: html.unescape((re.search(rf"<{t}[^>]*>(.*?)</{t}>", item, re.S) or [None, ""])[1]).replace("<![CDATA[", "").replace("]]>", "").strip()
    out = []
    for item in re.findall(r"<item>(.*?)</item>", body, re.S):
        when = tag(item, "pubDate")
        posted = email.utils.parsedate_to_datetime(when).date().isoformat() if when else ""
        out.append(sources.job(tag(item, "title"), name, ", ".join(filter(None, [tag(item, "tt:city"), tag(item, "tt:country")])),
                       tag(item, "link"), "career site", posted, tag(item, "description")))
    return out


def breezy(name, ref, ctx):
    d = net.get_json(f"https://{ref}.breezy.hr/json")
    return [sources.job(r.get("name"), name, (r.get("location") or {}).get("name", ""), r.get("url"), "career site", r.get("published_date") or "")
            for r in d]


def bamboohr(name, ref, ctx):
    d = net.get_json(f"https://{ref}.bamboohr.com/careers/list")
    return [sources.job(r.get("jobOpeningName"), name, ", ".join(filter(None, [(r.get("location") or {}).get("city"), (r.get("location") or {}).get("country")])),
                f"https://{ref}.bamboohr.com/careers/{r.get('id')}", "career site") for r in d.get("result", [])]


def successfactors(name, ref, ctx):
    """SAP SuccessFactors career site (BMW, VW, ZF, Bosch, Fraunhofer…): RMK html tiles, else the CSB JSON API.
    Ported from the original pipeline (career-ops successfactors.mjs); two sweeps sorted by date catch ties."""
    out, seen, start, wanted = [], set(), 0, ""
    cc = (ctx.get("country") or "").upper()
    while start < 1000:
        status, body, _ = net.http(f"{ref}/tile-search-results/?q=" + (f"&optionsFacetsDD_country={cc}" if cc else "") + f"&startrow={start}",
                               headers={"accept": "text/html"})
        blocks = re.findall(r'<li class="job-tile job-id-\d+.*?</li>', body, re.S) if status == 200 else []
        ids = [re.search(r"job-id-(\d+)", b).group(1) for b in blocks]
        if not ids and cc and not start and status == 200:  # a site without a country field (Uni Stuttgart) answers
            wanted, cc = cc, ""  # nothing to the filter: asked again without it, keeping the towns known in the country
            continue
        if not ids or set(ids) <= seen:
            break
        for jid, b in zip(ids, blocks):
            seen.add(jid)
            t = re.search(r'class="jobTitle-link[^"]*"[^>]*>(.*?)</a>', b, re.S)
            u = re.search(r'data-url="([^"]+)"', b)
            c = re.search(r'-section-city-value">(.*?)</div>', b, re.S)
            if t and u:
                path = html.unescape(u.group(1))
                city = html.unescape(c.group(1).strip()) if c else urllib.parse.unquote(path.split("/job/")[-1]).split("-")[0]
                if wanted and places.country_of(city, [wanted]) != wanted:  # a company with no postings there: its site is
                    continue                                                 # worldwide, and a tile names only a town
                out.append(sources.job(html.unescape(t.group(1).strip()), name, city, ref + path, "career site"))
        start += len(ids)
    if seen:
        return out
    for locale in ("de_DE", "en_US"):
        total = 0
        for sweep in range(2):
            got = 0
            for page in range(60):
                status, body, _ = net.http(f"{ref}/services/recruiting/v1/jobs", data={"keywords": "", "locale": locale, "location": "",
                                       "pageNumber": page, "sortBy": "date"}, headers={"content-type": "application/json", "accept": "application/json"},
                                       timeout=45)
                d = json.loads(body) if status == 200 and body else {}
                rows, total = d.get("jobSearchResult") or [], d.get("totalJobs", total)
                for r in (x["response"] for x in rows):
                    if r.get("id") in seen:
                        continue
                    seen.add(r.get("id"))
                    got += 1
                    loc = re.sub(r"<br\s*/?>", " / ", " / ".join(r.get("jobLocationShort") or []))
                    out.append(sources.job(r.get("unifiedStandardTitle") or r.get("jobTitle") or "", name, loc,
                                   f"{ref}/job/{html.unescape(r.get('unifiedUrlTitle') or r.get('urlTitle') or '')}/{r['id']}-{locale}",
                                   "career site", r.get("unifiedStandardStart", "")))
                if len(rows) < 10 or (page + 1) * 10 >= total:
                    break
            if not got:
                break
    return out


def join_com(name, ref, ctx):
    """join.com company page: the postings sit in its page data (first page, ~20: fine for the small firms on join)."""
    status, body, _ = net.http(f"https://join.com/companies/{ref}")
    i = body.find('"jobs":{"items":')
    if status != 200 or i < 0:
        raise RuntimeError(f"HTTP {status}" if status != 200 else "no job list in the page")
    items = json.JSONDecoder().raw_decode(body, i + len('"jobs":{"items":'))[0]
    return [sources.job(r.get("title"), name, " ".join(filter(None, [(r.get("city") or {}).get("cityName"), (r.get("city") or {}).get("countryName")])),
                f"https://join.com/companies/{ref}/{r.get('idParam')}", "career site", r.get("createdAt")) for r in items]


def dvinci(name, ref, ctx):
    """d.vinci, used by German universities and institutes (KIT, …): the public list its job widget reads, at
    https://{ref}/jobPublication/list.json, with each posting's text."""
    rows = net.get_json(f"https://{ref}/jobPublication/list.json")
    text = lambda r: net.plain("\n\n".join(str(r.get(k) or "") for k in ("introduction", "tasks", "profile", "weOffer", "closingText")))
    where = lambda r: " / ".join(", ".join(x for x in (p.get("name"), (p.get("country") or {}).get("name")) if x)
                                 for p in (r.get("jobOpening") or {}).get("locations") or [])  # "Riyadh, Saudi Arabia": abroad is told
    return [sources.job(r["position"], name, where(r), r["jobPublicationURL"], "career site", r.get("startDate") or "", desc=text(r))
            for r in rows if r.get("position") and r.get("jobPublicationURL")]


def bite_search(script: str) -> dict:
    """The channel and filter a B-ITE listing's script searches with (e.g. custom.zuordnung in "wbs": research staff).
    A customer's listings (research staff, professorships, apprenticeships…) share one key; the filter makes the list
    the listing's own. Values are literals or variables set earlier in the script; one built by the page is left out,
    as are empty ones (the widget drops those too)."""
    i = script.find("createSearchConfig(")
    if i < 0:
        return {}
    var = dict(re.findall(r'\b([A-Za-z_$][\w$]*)=("[^"]*"|\d+|\[[^\]]*\])', script[:i]))  # the last value each name was given
    cfg = script[i:i + 1500]

    def strings(tok):
        tok = var.get(tok, tok)
        items = re.findall(r'"[^"]*"|[A-Za-z_$][\w$]*', tok) if tok.startswith("[") else [tok]
        return [v.strip('"') for v in (var.get(t, t) for t in items) if v.startswith('"') and v.strip('"')]
    channel = var.get(m[1], m[1]) if (m := re.search(r"channel:([\w$]+)", cfg)) else "0"
    rules = re.findall(r'("[\w.-]+"|[A-Za-z_]\w*):\{in:(\[[^\]]*\]|[\w$]+)\}', cfg[cfg.find("filter:{"):][:800]) if "filter:{" in cfg else []
    filt = {k.strip('"'): {"in": v} for k, tok in rules if (v := strings(tok))}
    return {"channel": int(channel) if channel.isdigit() else 0, **({"filter": filt} if filt else {})}


def bite(name, ref, ctx):
    """B-ITE, used by German universities (TU Ilmenau, …): the list its page widget loads. ref "<customer>:<listing>" is
    the page's data-bite-jobs-api-listing; the widget's own public key and search are in that listing's script."""
    customer, listing, *kind = ref.split(":")
    status, script, _ = net.http(f"https://cs-assets.b-ite.com/{customer}/jobs-api/{listing}.min.js")
    var = re.search(r'createClient\(\{key:([\w$]+)\}', script or "")  # the key in a variable: var c="47d6…",b=createClient({key:c})
    key = re.search(r'createClient\(\{key:"([0-9a-f]+)"', script or "") or var and re.search(rf'(?<![\w$]){re.escape(var[1])}="([0-9a-f]+)"', script)  # $c too
    if not key:
        if status != 200:
            raise RuntimeError(f"HTTP {status}")
        return bite4(name, script, *kind)
    found = net.get_json("https://jobs.b-ite.com/api/v1/postings/search", data={"key": key[1], **bite_search(script), "page": {"num": 1000}},
                     headers={"Bite-JobsApi-Client": "v5"})
    return [sources.job(p["title"], name, (p.get("address") or {}).get("city") or "", p["url"], "career site", p.get("activatedOn") or "")
            for p in found.get("jobPostings") or [] if p.get("title") and p.get("url")]


BITE4_OTHER = re.compile(r"prof|hochschullehr|niwi|nicht.?wiss|verwalt|ausbild|azubi|praktik|lehre|lehrbeauftr|stipend", re.I)


def bite4(name, script, only=""):
    """B-ITE's older widget ("api-v4", used by Ulm, Hof…): jobs.b-ite.com/adsapi/jobads with the key from the listing's
    script. The lists a page shows are told apart by a custom field ("Wissenschaftlich", "NiWi", "Prof"…): all but the
    professorships, non-academic staff, apprenticeships and lecturers are read; a script naming none reads them all.
    A third part in the ref ("hs-kempten:main-listing:Verwaltung") names the one to read (Kempten keeps research posts there)."""
    key = re.search(r'"([0-9a-f]{40})"', script)
    if not key:
        raise RuntimeError("no key in the listing")
    kinds = list(dict.fromkeys(re.findall(r'\(\w+,"#[\w-]+",(?:"\d+",)?"([^"]+)"\)', script))) or [""]
    out = {}
    for kind in [only] if only else [k for k in kinds if not BITE4_OTHER.search(k)]:
        q = {"apikey": key[1], "channel": 0, **({"custom_field1[filter][enable]": "true", "custom_field1[filter][value]": kind} if kind else {})}
        for a in net.get_json("https://jobs.b-ite.com/adsapi/jobads?" + urllib.parse.urlencode(q)).get("advertisements") or []:
            if a.get("title") and net.web((a.get("url") or {}).get("href")):
                out[a["url"]["href"]] = sources.job(a["title"], name, re.sub(r"^\d+\s*", "", a.get("job_site") or ""), a["url"]["href"], "career site", a.get("ctime") or "")
    return list(out.values())




def umantis(name, ref, ctx):
    """Haufe Umantis, used by universities of applied sciences and Helmholtz centres: its public job list, a plain page
    (ref: the host, recruitingapp-<n>.de.umantis.com)."""
    return pages.page(name, f"https://{ref}/Jobs/1?lang=ger#re:/Vacancies/\\d+/Description/", ctx)


def coveto(name, ref, ctx):
    """coveto, used by research institutes: its public job list, a plain page (ref: the host, k<n>.coveto.de or the
    employer's own job domain); the postings sit on /job-<title>-<id>.html."""
    return pages.page(name, f"https://{ref}/public/jobs/#re:/job-[^/?#]+-\\d+\\.html", ctx)


def softgarden(name, ref, ctx):
    """softgarden's job widget, {ref}.softgarden.io (ported from career-ops providers/softgarden.mjs): a plain page that
    lists every posting, no paging."""
    url = f"https://{ref}.softgarden.io/de/widgets/jobs"
    status, body, _ = net.http(url)
    if status != 200:
        raise RuntimeError(f"HTTP {status}")
    text = lambda s: " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s)).split())
    out = []
    for block in body.split('<div class="matchElement" id="job_id_')[1:]:
        a = re.search(r'<a href="([^"]*/job/[^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not a or not text(a[2]):
            continue
        cities = dict.fromkeys(text(c) for c in re.findall(r'class="location-view-item"[^>]*>(.*?)</span>', block, re.S))
        # no date: the widget shows the day it was loaded for every posting
        out.append(sources.job(text(a[2]), name, " / ".join(c for c in cities if c), urllib.parse.urljoin(url, html.unescape(a[1])),
                       "career site"))
    return out


SCANNERS = {"greenhouse": greenhouse, "ashby": ashby, "lever": lever, "personio": personio, "smartrecruiters": smartrecruiters,
            "workday": workday, "recruitee": recruitee, "workable": workable, "teamtailor": teamtailor, "breezy": breezy,
            "bamboohr": bamboohr, "successfactors": successfactors, "join": join_com, "softgarden": softgarden, "dvinci": dvinci,
            "bite": bite, "umantis": umantis, "coveto": coveto, "page": pages.page, "sitemap": pages.sitemap, "eightfold": eightfold}

# The hiring system a link reveals -> (scanner, ref).
ATS = [(r"jobs\.ashbyhq\.com/([^/?#]+)", "ashby"), (r"(?:job-)?boards(?:\.eu)?\.greenhouse\.io/(?:embed/[\w/]+\?for=)?([^/?#&]+)", "greenhouse"),
       (r"jobs\.(?:eu\.)?lever\.co/([^/?#]+)", "lever"), (r"//([\w-]+)\.jobs\.personio\.(?:de|com)", "personio"),
       (r"jobs\.smartrecruiters\.com/([^/?#]+)", "smartrecruiters"), (r"//([\w-]+)\.recruitee\.com", "recruitee"),
       (r"apply\.workable\.com/([^/?#]+)", "workable"), (r"//([\w-]+\.teamtailor\.com)", "teamtailor"),
       (r"//([\w-]+)\.breezy\.hr", "breezy"), (r"join\.com/companies/([^/?#]+)", "join"), (r"//([\w-]+)\.bamboohr\.com", "bamboohr"),
       (r"//([\w-]+)\.softgarden\.io", "softgarden"), (r"//([\w.-]+)/(?:appo/public/jobWidgetLoader/|jobPublication/list\.json)", "dvinci"),
       (r"//(recruitingapp-\d+(?:\.de)?\.umantis\.com)", "umantis"), (r"//(k\d+\.coveto\.de)", "coveto"),
       (r"//([\w-]+\.wd\d+\.myworkdayjobs\.com)/(?:[a-z]{2}-[A-Z]{2}/)?([^/?#]+)", "workday")]
NOT_SLUG = {"embed", "jobs", "o", "l", "api", "v1", "careers", "www", "app", "static"}


def ats_ref(url):
    for pattern, kind in ATS:
        m = re.search(pattern, url or "")
        if m and m.group(m.lastindex) not in NOT_SLUG:
            return kind, f"https://{m.group(1)}/{m.group(2)}" if kind == "workday" else m.group(1)
    return None


def find_ats(url: str):
    """'Add a company': the hiring system behind any careers page, from its link or from links inside the page."""
    found = ats_ref(url)
    if found:
        return found
    status, body, final = net.http(url)
    return ats_in(body, final or url)


BITE = r'data-bite-jobs-api-listing="([\w-]+:[\w.-]+)(?:#[^"]*)?"'  # a B-ITE job widget (Regensburg adds "#einrichtung:0": a filter)


def bite_listings(body: str) -> list:
    """Every B-ITE job widget on a page: a university's page may hold several (research staff, professorships,
    apprenticeships…), where ats_in() names only the first. Some pages load a listing's script directly."""
    scripts = [f"{c}:{l}" for c, l in re.findall(r"cs-assets\.b-ite\.com/([\w-]+)/jobs-api/([\w.-]+?)\.min\.js", body or "")]
    return list(dict.fromkeys(re.findall(BITE, body or "") + scripts))


def ats_in(body: str, url: str):
    """The hiring system a fetched careers page uses: a widget or a link inside it, or its own address."""
    listing = re.search(BITE, body or "")
    if listing:
        return "bite", listing[1]
    own = re.search(r'src="https?://([\w.-]+)/jobs\.js', body or "") if "coveto" in (body or "") else None
    if own:  # a coveto job widget on the employer's own job domain
        return "coveto", own[1]
    if re.search(r"rmkcdn\.successfactors|job-tile", body or ""):  # SAP SuccessFactors career site (RMK)
        u = urllib.parse.urlparse(url)
        return "successfactors", f"{u.scheme}://{u.netloc}"
    for href in re.findall(r'(?:href|src)="([^"]+)"', body or ""):
        found = ats_ref(html.unescape(href))
        if found:
            return found
    return ats_ref(url)
