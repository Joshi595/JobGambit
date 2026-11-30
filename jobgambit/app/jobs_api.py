"""Routes for the search: run it, watch it, rank with AI, career sites, the daily schedule."""
import json
import logging
import re
import threading
from collections import Counter
from datetime import date, timedelta

from fastapi import APIRouter, HTTPException, Request

from jobgambit.app import settings_api
from jobgambit.app.apply_api import guard
from jobgambit.core import profile as pf
from jobgambit.core import boards, queries, search, sites
from jobgambit.core.data import db

router = APIRouter(prefix="/api")


@router.post("/search/run")
def run_search():
    if search.STATUS["running"]:
        return {"started": False}
    threading.Thread(target=run_logged, daemon=True).start()
    return {"started": True}


def run_logged():
    """search.run() in its thread: a failure goes to app.log, as a scheduled run's does (20 Nov: only the console had it)."""
    try:
        search.run()
    except Exception:
        logging.getLogger("jobgambit").exception("search run failed")


@router.get("/search/status")
def search_status():
    return {**search.STATUS, "health": search.health(), "dropped": search.load_state().get("dropped", [])}


@router.get("/search/coverage")
def search_coverage():
    """How often each search word comes round per board, and whether the look-back covers that (Settings › Search)."""
    return queries.coverage(pf.Preferences.model_validate(pf.read("preferences")).model_dump(), search.load_state())


@router.post("/search/rank")
async def rank():
    from jobgambit.core import second_look
    return {"ranked": await guard(second_look.rank)}


OPEN = ("new", "shortlisted", "applying", "paused")  # the Board's statuses; f"in {OPEN}" is the SQL list (2+ items)


COLUMNS = "key, title, company, location, country, url, source, posted, first_seen, deadline, type, status, score, why, note, data"
REASONS = ("weak", "type", "excluded", "abroad", "old", "duplicate")  # a filtered posting's tag; any other: off-topic
REASON_SQL = "case " + " ".join(f"when coalesce(why, '') like '[{r}]%' then '{r}'" for r in REASONS) + " else 'offtopic' end"
LESS_ORDER = {"fit": "coalesce(score, 0) desc", "new": "coalesce(nullif(posted, ''), first_seen) desc",
              "deadline": "coalesce(nullif(deadline, ''), '9999') asc"}


@router.get("/board")
def board(show: str = "open", reason: str = "", q: str = "", country: str = "", days: int = 0, sort: str = "new",
          offset: int = 0, limit: int = 100):
    """Postings for the board. show: open (new, starred, in progress) | filtered | all.
    Each row gets link (the company's own posting when known), and reason for filtered ones. filtered (Less relevant,
    89,000 postings: 81 MB at once) comes in pages: {rows, total, counts per reason (first page only), countries}."""
    if show == "filtered":
        return less(reason, q, country, days, sort, offset, limit)
    where = {"open": f"status in {OPEN}", "all": "1=1"}.get(show, "1=1")
    with db() as con:
        rows = [dict(r) for r in con.execute(f"select {COLUMNS} from jobs where {where} order by coalesce(score, 0) desc, first_seen desc")]
    if show == "open":  # a job already applied to (also the same job found on another site) never shows again
        from jobgambit.core import apply
        index = apply.applied_index()
        rows = [r for r in rows if not apply.applied_to(r, index)]
    return dress(rows)


def less(reason="", q="", country="", days=0, sort="new", offset=0, limit=100) -> dict:
    """One page of Less relevant, filtered and sorted in the database. Every order ends in the key: thousands of postings
    tie on one score, and pages without a fixed order repeat some rows and skip others."""
    base, args = ["status='filtered'"], []
    if q.strip():
        base.append("instr(lower(title || ' ' || coalesce(company, '') || ' ' || coalesce(location, '')), ?) > 0")
        args.append(q.strip().lower())
    if days:
        base.append("substr(coalesce(nullif(posted, ''), first_seen), 1, 10) >= ?")
        args.append((date.today() - timedelta(days=days)).isoformat())
    every = " and ".join(base)
    if country:  # no known country: shown under every country (as the Board does)
        base.append("(coalesce(country, '') = '' or country = ?)")
        args.append(country)
    some = " and ".join(base)
    where, wargs = (f"{some} and {REASON_SQL} = ?", [*args, reason]) if reason else (some, args)
    limit = max(1, min(limit, 500))
    with db() as con:
        rows = [dict(r) for r in con.execute(f"select {COLUMNS} from jobs where {where} order by {LESS_ORDER.get(sort, LESS_ORDER['new'])}, "
                                             "key limit ? offset ?", [*wargs, limit, max(0, offset)])]
        total = con.execute(f"select count(*) from jobs where {where}", wargs).fetchone()[0]
        counts = None if offset else {r[0]: r[1] for r in con.execute(f"select {REASON_SQL}, count(*) from jobs where {some} group by 1", args)}
        countries = [] if offset else [r[0] for r in con.execute(
            f"select distinct country from jobs where {every} and coalesce(country, '') != '' order by 1", args[:len(args) - bool(country)])]
    return {"rows": dress(rows), "total": total, "counts": counts, "countries": countries}


def dress(rows: list[dict]) -> list[dict]:
    """What the Board shows next to each posting: its link, the score's parts, whether it may be closed, its reason."""
    with db() as con:
        applied = Counter(r[0].lower() for r in con.execute("select company from applications"))
    week = (date.today() - timedelta(days=7)).isoformat()
    for r in rows:
        r["applied_before"] = applied[(r["company"] or "").lower()]
        data = json.loads(r.pop("data") or "{}")
        # open, but no check said so for a week (a bot check, a page built by scripts): it may be closed
        r["unconfirmed"] = r["status"] in ("new", "shortlisted") and (data.get("checked") or r["first_seen"] or "") < week
        r["site_url"], r["applicants"], r["ai"] = data.get("site_url", ""), data.get("applicants"), data.get("ai")
        r["fit"], r["unreadable"] = data.get("fit"), bool(data.get("read"))  # the score's parts; the page gave no text
        r["link"] = r["site_url"] or r["url"]
        tag, r["why"] = reason(r["why"])
        r["reason"] = tag if r["status"] == "filtered" else ""
    return rows


def reason(why):
    """'[weak] text' -> ('weak', 'text'). Untagged or [junk] -> off-topic."""
    m = re.match(r"\[(\w+)\]\s*", why or "")
    return (m[1] if m and m[1] in REASONS else "offtopic"), (why or "")[m.end() if m else 0:]


@router.get("/sources")
def all_sources():
    """Every source that can run for the person's countries, and which ones are off."""
    from jobgambit.core import profile as pf2
    prefs = pf2.Preferences.model_validate(pf2.read("preferences"))
    names = set(boards.REMOTE_BOARDS)
    for t in prefs.targets:
        names |= set(boards.global_boards(t.code)) | set(queries.pack_sources(t.code)[0])
    return {"sources": sorted(names), "off": prefs.sources_off}


@router.get("/sites")
def list_sites():
    """Every career site JobGambit knows, plus a summary: how many are on, and how each was found."""
    sites.seed()
    with db() as con:
        rows = [dict(r) for r in con.execute("select * from sites order by lower(company), kind")]
    by = {}
    for r in rows:
        by[r["origin"]] = by.get(r["origin"], 0) + 1
    return {"rows": rows, "summary": {"total": len(rows), "on": sum(not r["off"] for r in rows), "origins": by,
                                      "jobs": sum(r["last_count"] or 0 for r in rows if not r["off"])}}


@router.post("/sites")
async def add_site(request: Request):
    b = await request.json()
    url, name = b.get("url", "").strip(), b.get("name", "").strip()
    found = await guard(sites.learn, url, name, "you")
    if not found:
        raise HTTPException(422, "Couldn't recognise the hiring system behind that page. Supported: "
                                 + ", ".join(k.title() for k in sorted(sites.scanners()) if k != "page")
                                 + ", or a careers page that lists its jobs as links.")
    if not name:
        with db() as con:
            con.execute("update sites set company=? where kind=? and ref=? and coalesce(company, '')=''", (found[1], *found))
    return {"kind": found[0], "ref": found[1]}


@router.put("/sites")
async def switch_site(request: Request):
    b = await request.json()
    with db() as con:
        con.execute("update sites set off=? where kind=? and ref=?", (int(bool(b.get("off"))), b["kind"], b["ref"]))
    return {"ok": True}


@router.put("/schedule")
async def schedule(request: Request):
    at = (await request.json()).get("time", "")
    await guard(settings_api.schedule, at)  # schtasks: seconds, off the event loop
    prefs = pf.read("preferences")  # read after it: a change saved meanwhile stays
    prefs["search_time"] = at
    pf.write("preferences", prefs)
    return {"ok": True}
