"""New postings into the database: one job seen on several boards is stored once (a near-identical title at the same
employer), with every source that found it; each is judged as it arrives. The rules a re-judge shares: what a reason
files a posting under, and what holds a posting where the person (or the AI's second look) put it."""
import json
import re
from datetime import date

from jobgambit.core import places, sites, sources
from jobgambit.core.data import db, home

def off_status(why_off):
    """A posting past its deadline is expired; any other reason puts it under Less relevant."""
    return "expired" if why_off == "expired" else "filtered" if why_off else ""


def held(data, why_off):
    """The person's choice ('kept') holds against everything but expiry; the AI second look's pick only against the
    keyword filters it was asked to overrule (an excluded word, a wrong type, an old posting still file it)."""
    return bool(data.get("kept") and why_off != "expired" or data.get("pick") and why_off in ("junk", "weak"))


def kept_status(status, data, why_off):
    """The status a held posting keeps: the person's choice as it stands; a posting the AI picked goes back on the Board
    when another reason (an exclude word since removed) had filed it under Less relevant (it was read by nothing there)."""
    if data.get("pick") and not data.get("kept") and why_off in ("junk", "weak") and status == "filtered":
        return "new"
    return status


def tagged(data, why_off, why):
    """A judgement's why: its tag first, or for a posting held by the AI's pick no tag and the AI's reason after."""
    if data.get("pick") and why_off in ("junk", "weak"):
        return f"{why} · AI second look: {data['pick']['why']}"
    return (f"[{why_off}] " if why_off else "") + why


NOT_A_BRAND = {"the", "die", "der", "das", "ing", "technische", "universitat", "university", "universitatsklinikum", "hochschule",
               "institut", "institute", "deutsches", "deutsche", "stadt", "landeshauptstadt", "klinikum", "niederlassung"}


def brand(company: str) -> str:
    """The word a company's name starts with once legal forms are left out ("volkswagen" for Volkswagen Group (CARIAD)),
    '' when that word is generic or short: TU München, Hochschule München, Institut für A and Universität Hamburg have
    none (their next word is a city or a field, which two different employers share)."""
    words = sources.slug(re.sub(sources.LEGAL, " ", company or "", flags=re.I), 60).split("-")
    first = words[0] if words else ""
    return first if len(first) > 2 and first not in NOT_A_BRAND else ""


def same_company(a: dict, b: dict) -> bool:
    """One employer under two names: one name inside the other, or the same brand word in the same city (Volkswagen
    Group, Volkswagen Group (CARIAD) and Volkswagen Algérie, all in Wolfsburg). A staffing firm's branches in two
    cities stay two."""
    ca, cb = a.get("company") or "", b.get("company") or ""
    words = lambda c: set(sources.slug(re.sub(sources.LEGAL, " ", c, flags=re.I), 60).split("-")) - {""}
    wa, wb = words(ca), words(cb)
    if wa and wb and (wa <= wb or wb <= wa):  # every word of one name in the other: Bosch / Robert Bosch GmbH
        return True                          # (not TU München / Hochschule München, as a letter match had it)
    here, there = places.place(a.get("location")), places.place(b.get("location"))
    return bool(brand(ca)) and brand(ca) == brand(cb) and (not here or not there or here[:2] == there[:2])


DROPPED = []  # titles the last store() filtered, with why


def store(found, matcher):
    """New postings only (by key, link, or a near-identical title at the same company). Returns (kept, filtered).
    A career-site posting that matches a board posting is not stored twice: it becomes that row's site_url. A repost of
    a row that is expired or too old, or was judged on its title alone when this one has a text, is judged again in
    that row (what the person did with a posting stays)."""
    with db() as con:
        rows = con.execute("select key, url, company, title, source, location, status, why from jobs").fetchall()
        known_urls, source = {r["url"] for r in rows}, {r["key"]: r["source"] for r in rows}
        info, redo = {r["key"]: r for r in rows}, {}  # redo: key -> a fresh posting (first seen today) or a text for it
        by_title = {}  # one job, several boards: near-identical title at one employer (same_company)
        for r in rows:
            by_title.setdefault(sources.slug(sources.clean_title(r["title"]), 60), []).append(dict(r))
        twin = lambda j: next((r["key"] for r in by_title.get(sources.slug(j["title"], 60), []) if same_company(j, r)), None)
        new, site_url, seen = {}, {}, {}  # seen: key -> the sources that found it too (data.seen: coverage, plan 3.1)
        for j in found:
            if not j.get("url") or not j.get("title") or j["url"] in known_urls:
                continue
            same = j["key"] if j["key"] in source or j["key"] in new else twin(j)
            old = info.get(same) if same not in new else None
            gone = old and (old["status"] == "expired" or (old["why"] or "").startswith("[old]"))
            if old and (gone or old["status"] == "filtered" and j.get("desc") and not (home() / "jobs" / "desc" / f"{same}.txt").exists()):
                new[same], redo[same] = {**j, "key": same}, bool(gone)
                if j["source"] != source[same]:  # the row takes this copy's source: the first one is remembered
                    seen.setdefault(same, set()).update({source[same], j["source"]})
                continue
            if same:
                own = new[same]["source"] if same in new else source[same]
                if j["source"] != own:  # found today on two sources: both are remembered
                    seen.setdefault(same, {own} if same in new else set()).add(j["source"])
                if j["source"] == "career site" and own != "career site":
                    site_url.setdefault(same, j["url"])
                if same in new and j.get("desc") and not new[same].get("desc"):
                    new[same]["desc"] = j["desc"]
                continue
            by_title.setdefault(sources.slug(j["title"], 60), []).append(j)
            new[j["key"]] = j
        sims = {}
        for k, u in site_url.items():
            if k not in new:
                con.execute("update jobs set data=json_set(coalesce(data, '{}'), '$.site_url', ?) where key=?", (u, k))
        kept = off = 0
        links = []
        DROPPED.clear()
        for k, j in new.items():
            fields, why_off = matcher.assess(j, j.get("desc", ""), sims.get(k))  # nothing is thrown away: junk shows as off-topic
            status = off_status(why_off) or "new"
            kept += status == "new"
            off += status == "filtered"
            if status == "filtered":
                DROPPED.append(f"{j['title']} · {j['company']} · {why_off}")
            if why_off not in ("junk", "excluded"):
                links += [(j["url"], j["company"], "posting", j["title"]), (j.get("apply_url"), j["company"], "apply link", j["title"])]
            if j.get("desc"):
                (home() / "jobs" / "desc").mkdir(parents=True, exist_ok=True)
                (home() / "jobs" / "desc" / f"{k}.txt").write_text(j["desc"][:12000], encoding="utf-8")
            if k in redo:
                con.execute("update jobs set url=?, source=?, posted=?, first_seen=case when ? then ? else first_seen end, deadline=?, "
                            "type=?, status=?, score=?, why=?, data=json_set(coalesce(data, '{}'), '$.language', ?, '$.fit', json(?)) where key=?",
                            (j["url"], j["source"], j.get("posted", ""), redo[k], date.today().isoformat(), fields["deadline"], fields["type"],
                             status, fields["score"], (f"[{why_off}] " if why_off else "") + fields["why"], fields["language"],
                             json.dumps(fields["parts"]), k))
                continue
            con.execute("insert or ignore into jobs(key, title, company, location, country, url, source, posted, first_seen, deadline,"
                        " type, status, score, why, data) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (k, j["title"], j["company"], j["location"], j.get("country", ""), j["url"], j["source"], j.get("posted", ""),
                         date.today().isoformat(), fields["deadline"], fields["type"], status, fields["score"],
                         (f"[{why_off}] " if why_off else "") + fields["why"],
                         json.dumps({"language": fields["language"], "fit": fields["parts"],
                                     **({"apply_url": j["apply_url"]} if j.get("apply_url") else {}),
                                     **({"site_url": site_url[k]} if k in site_url else {})})))
        for k, found_by in seen.items():  # the first date a source saw it wins
            for s in found_by:
                path = f'$.seen."{s}"'
                con.execute("update jobs set data=json_set(coalesce(data, '{}'), ?, ?) where key=? and "
                            "json_extract(coalesce(data, '{}'), ?) is null", (path, date.today().isoformat(), k, path))
    sites.learn_all(links)
    return kept, off
