"""What the search sees, and what it may miss: one read-only report in six parts (the Coverage page).

1. sources: per source its health, and for 30 days what it found, put on the Board, what the person went for, and what
   only it found. 2. queries: per board the words, the ones never searched, and the ones its cap cut off; plus what
   the words don't find (fitting postings from career sites and feeds whose title holds none of the person's words).
3. boards_vs_sites: of the fitting postings a career site listed, the share a word-searched board also had (a floor:
   title mismatches lower it). 4. employers: career sites working or failing, each preferred employer's site, fitting
   companies without one. 5. reading: postings judged on their title still waiting for their text. 6. hidden: the
   filtered postings of the week by reason, and the daily audit's estimate.
"""
import csv
import json
import re
import time
import urllib.parse
from collections import Counter
from datetime import date, timedelta

from jobgambit.core import audit, countries, queries, score, search
from jobgambit.core import profile as pf
from jobgambit.core.data import db, home

WENT_FOR = audit.WENT_FOR
SEEN_FROM = "2026-11-22"  # a second source's sighting is kept from 0.34.0 on (data.seen): "only here" and boards against
# career sites count postings first seen since then, else every older posting looks found by one source only
STOP = {"m", "w", "d", "f", "x", "div", "all", "und", "and", "the", "for", "mit", "in", "im", "of", "de", "der", "die", "das",
        "senior", "junior", "working", "student", "werkstudent", "praktikant", "intern", "phd", "gn", "mwd"}


def _ago(n: int) -> str:
    return (date.today() - timedelta(days=n)).isoformat()


_CACHE: dict = {}
KEEP = 300  # seconds a report is shown again while the database and the search state stay as they were


def report() -> dict:
    """The report, made again when the database or the search state changed or after KEEP seconds (4.8 s each open)."""
    files = [search.state_path(), pf.folder() / "preferences.yaml"]
    with db() as con:  # what the report reads, in one cheap look (the file times change on every connection, not only on writes)
        seen = tuple(con.execute("select count(*), total(score), total(length(status)), max(first_seen), (select count(*) || "
                                 "total(length(status)) from applications), (select count(*) || total(last_count) || total(fails) "
                                 "from sites) from jobs").fetchone())
    stamp = tuple(f.stat().st_mtime_ns if f.exists() else 0 for f in files) + seen + (str(home()),)
    if _CACHE.get("stamp") == stamp and time.monotonic() - _CACHE["at"] < KEEP:
        return _CACHE["report"]
    out = _report()
    _CACHE.update(stamp=stamp, at=time.monotonic(), report=out)
    return out


def _report() -> dict:
    prefs = pf.Preferences.model_validate(pf.read("preferences")).model_dump()
    state, matcher = search.load_state(), score.Matcher(prefs, pf.profile().model_dump())
    min_score = prefs.get("board_min_score") or score.BANDS["good"]
    with db() as con:
        rows = [dict(r) for r in con.execute("select key, title, company, url, source, status, score, why, first_seen, data "
                                             "from jobs where first_seen >= ?", (_ago(max(30, matcher.max_age)),))]
        site_rows = [dict(r) for r in con.execute("select * from sites")]
    for r in rows:
        r["data"] = json.loads(r["data"] or "{}")
        r["by"] = {r["source"], *(r["data"].get("seen") or {})}  # every source that found it
        r["went"] = r["status"] in WENT_FOR  # not data.kept: an undone skip sets it too
        r["fits"] = (r["score"] or 0) >= min_score and not (r["why"] or "").startswith(("[type]", "[excluded]"))
    month = [r for r in rows if r["first_seen"] >= _ago(30)]
    feeds = {f for t in prefs["targets"] for f in queries.pack_sources(t["code"])[2]}
    word_boards = {k.split(":")[0] for k in state.get("last_q", {})}  # boards searched with the person's words
    return {"sources": _sources(month, state), "queries": _queries(prefs, state),
            "unsearched": _unsearched(month, matcher, feeds), "boards_vs_sites": _boards_vs_sites(rows, word_boards),
            "employers": _employers(prefs, month, site_rows), "reading": _reading(rows, matcher), "hidden": _hidden(rows)}


def _sources(month, state):
    out = []
    for s in sorted({x for r in month for x in r["by"]}):
        mine = [r for r in month if s in r["by"]]
        since = [r for r in mine if r["first_seen"] >= SEEN_FROM]
        out.append({"source": s, "health": state.get("health", {}).get(s), "found": len(mine),
                    "board": sum(r["status"] in ("new", "shortlisted") for r in mine), "went_for": sum(r["went"] for r in mine),
                    "only_here": sum(r["went"] and r["by"] == {s} for r in since) if since else None})
    return out


def _queries(prefs, state):
    out = {}
    for cc, boards in queries.coverage(prefs, state).items():
        for board in boards:
            key = f"{board}:{cc}"
            words = list(dict.fromkeys(q for q, _ in queries.queries(prefs, cc, board, state, every=True)))
            last, seen = state.get("last_q", {}).get(key, {}), state.get("queries", {}).get(key, {})
            out[key] = {"words": len(words), "never": [q for q in words if q not in last],
                        "recent": sum(d >= _ago(3) for d in last.values()),
                        "cut_off": [{"q": q, "n": v["n"], "days": v["days"]} for q, v in seen.items() if v.get("cap")]}
    return out


def _unsearched(month, matcher, feeds):
    """Fitting postings that came from career sites and feeds (read in full, no search word involved): how many have no
    search word in their title, and the words those titles use most. That is what the boards lose under other titles."""
    fit = [r for r in month if r["fits"] and r["by"] & ({"career site"} | feeds)]
    missing = [r for r in fit if not (matcher.either_rx and matcher.either_rx.search(matcher.clean(r["title"])))]
    words = Counter(w for r in missing for w in set(re.findall(r"[a-zäöüß+#]{2,}", r["title"].lower())) if w not in STOP)
    return {"fitting": len(fit), "no_word": len(missing), "share": len(missing) / len(fit) if fit else None,
            "top_words": words.most_common(20)}


def _boards_vs_sites(rows, word_boards):
    pool = [r for r in rows if r["fits"] and max(_ago(30), SEEN_FROM) <= r["first_seen"] <= _ago(3) and "career site" in r["by"]]
    both = [r for r in pool if r["by"] & word_boards]
    low, high = audit.wilson(len(both), len(pool))
    per = {b: sum(b in r["by"] for r in pool) for b in sorted(word_boards)}
    return {"sites": len(pool), "also_boards": len(both), "share": len(both) / len(pool) if pool else None,
            "low": low, "high": high, "per_board": per}


def _employers(prefs, month, site_rows):
    working = [s for s in site_rows if not s["off"] and s["fails"] < 3 and not s["empty_since"]]
    names = {(s["company"] or "").lower() for s in working}
    has = lambda c: any(c and (c in n or n in c) for n in names if n)
    preferred = []
    aliases = {k.lower(): v for t in prefs["targets"] for k, v in (countries.pack(t["code"]).get("employer_aliases") or {}).items()}
    for p in prefs.get("prefer_companies") or []:
        called = [n.lower() for n in [p, *aliases.get(p.lower(), [])]]  # RWTH's jobs are on its full name's page and karriere.nrw
        site = next((s for n in called for s in site_rows if score.word(n, s["company"] or "")), None)  # KIT is not "kittlcom"
        preferred.append({"name": p, "site": site and f"{site['kind']} {site['ref']}", "last_count": site and site["last_count"],
                          "error": site and site["error"], "off": bool(site and site["off"])})
    fitting = Counter(r["company"] for r in month if r["fits"] and r["company"] and not has(r["company"].lower()))
    probed = search.load_state().get("probed", {})
    listed = home() / "universe" / "universe.csv"  # every employer worth scanning, when the list was made (tools/universe.py)
    universe = dict(Counter(r["status"].split(" (")[0] for r in csv.DictReader(listed.open(encoding="utf-8")))) if listed.exists() else None
    return {"working": len(working), "failing": sum(s["fails"] >= 3 for s in site_rows), "universe": universe,
            "empty": sum(bool(s["empty_since"]) for s in site_rows), "preferred": preferred,
            "no_site": {"count": len(fitting), "top": [c for c, _ in fitting.most_common(20)]},
            "waiting": sum(probed.get(c.lower(), "") < _ago(30) for c in fitting)}


def _reading(rows, matcher):
    texts = audit.texts()  # one listing of the 58,000 text files, shared with the audit
    unread = [r for r in rows if r["status"] == "filtered" and (r["why"] or "").startswith(("[junk]", "[weak]"))
              and r["first_seen"] >= _ago(matcher.max_age) and r["key"] not in texts and not r["data"].get("read")]
    hosts = Counter(urllib.parse.urlparse(r["url"] or "").hostname or "" for r in unread)
    yesterday = date.today() - timedelta(days=1)
    read = sum(date.fromtimestamp(t) == yesterday for t in texts.values())
    return {"unread": len(unread), "top_sites": hosts.most_common(10), "read_yesterday": read}


def _hidden(rows):
    week = [r for r in rows if r["status"] == "filtered" and r["first_seen"] >= _ago(6)]  # today and 6 days back
    tags = Counter((re.match(r"\[(\w+)\]", r["why"] or "") or [None, "junk"])[1] for r in week)
    return {"by_tag": dict(tags), "audit": audit.report()}
