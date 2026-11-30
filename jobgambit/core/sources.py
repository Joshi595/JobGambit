"""Where postings come from. Worldwide: the big boards through JobSpy, free remote-job APIs, and company career
sites on common hiring systems. Country packs (countries/<cc>/sources.py) add national boards.

A board is `fn(query, ctx) -> [job dicts]` with ctx = {country, country_name, location, days, remote}.
A scanner is `fn(company_name, ref, ctx) -> [job dicts]`: every posting on one company's career site.
Scanners and liveness rules are adapted from the original pipeline and career-ops (MIT). Nothing here applies or sends.
"""
import hashlib
import html
import re
import unicodedata
from datetime import date, datetime
from jobgambit.core import net

GENDER = r"\s*[\(\[]\s*(?:all genders?|alle geschlechter|[mwfdxih*]{1,3}(?:\s*[/|,]\s*(?:[mwfdxih*]|div|divers|nb)){1,3})\s*[\)\]]"


def clean_title(title):
    return re.sub(GENDER, "", html.unescape(str(title or "")), flags=re.I).strip(" -–|")


def slug(text, cap):
    s = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode().lower()).strip("-")
    return s if len(s) <= cap else s[:cap].rstrip("-") + "-" + hashlib.sha1(s.encode()).hexdigest()[:6]


BOARDS = ("linkedin.", "indeed.", "glassdoor.", "xing.", "stepstone.", "arbeitnow.", "arbeitsagentur.", "monster.", "naukri.",
          "bayt.", "ziprecruiter.", "himalayas.", "remoteok.", "jobicy.")  # job boards, not a company's own site
LEGAL = r"\b(gmbh|ag|se|kg|co|inc|ltd|llc|plc|group|gruppe|sa|sas|bv|nv|pvt|limited)\b\.?"  # legal suffixes of company names


def job_key(company, title):
    company = re.sub(LEGAL, "", str(company), flags=re.I)
    return f"{slug(company, 40) or 'unknown'}_{slug(clean_title(title), 60) or 'untitled'}"


def job(title, company, location, url, source, posted="", desc="", country=""):
    return {"key": job_key(company, title), "title": clean_title(title), "company": str(company or "").strip(),
            "location": str(location or "").strip(), "url": net.web(url), "source": source, "posted": str(posted or "")[:10],
            "desc": net.plain(desc) if desc else "", "country": country}


def posted_ok(posted: str, days: int) -> bool:
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y", "%m/%d/%y"):  # boards also give German 23.10.2026, 14.10.26 and US 10/14/26
        try:
            return datetime.strptime(posted[:10], fmt).date() >= date.fromordinal(date.today().toordinal() - days)
        except ValueError:
            pass
    return True  # no date: keep, the dedupe drops repeats
