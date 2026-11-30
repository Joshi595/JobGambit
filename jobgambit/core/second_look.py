"""After a search: the AI's second look at the borderline postings the keyword rules filtered, the optional AI ranking
of the best new ones, and how many applied to today's best LinkedIn matches. Each is a bonus: a failure never stops a
search (search.after_search catches it)."""
import json
import time
from datetime import date, timedelta

from jobgambit.core import boards, lines, score
from jobgambit.core import profile as pf
from jobgambit.core.data import db, home


def applicant_numbers(limit: int = 10) -> int:
    """How many applied, for the best new LinkedIn matches of today (a good fit or better), 3 s apart; stops at
    LinkedIn's first 429 (boards.applicants). Stored as data.applicants for the Board. Returns how many were found."""
    with db() as con:
        rows = con.execute("select key, url, data from jobs where status in ('new', 'shortlisted') and score >= ? and "
                           "url like '%linkedin.com/jobs/view/%' and first_seen=? order by score desc limit ?",
                           (score.BANDS["good"], date.today().isoformat(), limit)).fetchall()
    found = 0
    for r in rows:
        got = boards.applicants(r["url"])
        if got:
            found += 1
            with db() as con:
                con.execute("update jobs set data=json_set(coalesce(data, '{}'), '$.applicants', json(?)) where key=?",
                            (json.dumps(got), r["key"]))
        if boards.BLOCKED.get("linkedin"):
            break
        time.sleep(3)
    return found


def second_look(limit: int = 300) -> int:
    """One AI run (economy level) over the borderline: postings of the last 2 days the keyword rules filtered as
    off-topic or weak (on the title alone, or a low keyword match), best first, each sent once. The ones that could fit
    this person go to the Board, with why ("Perception Engineer" for someone who searched "Computer Vision"). The AI only
    adds; it never filters. Postings are untrusted. Settings › Search can switch it off. Returns how many came back."""
    from jobgambit.core import ai, apply, prompts
    from jobgambit.core.profile import Model
    prefs = pf.Preferences.model_validate(pf.read("preferences"))
    if not prefs.ai_second_look:
        return 0
    with db() as con:
        rows = [dict(r) for r in con.execute(
            "select key, title, company, location, why from jobs where status='filtered' and (why like '[junk]%' or why like '[weak]%') "
            "and first_seen >= ? and json_extract(data, '$.looked') is null order by score desc, key",
            ((date.today() - timedelta(days=2)).isoformat(),))]
    rows = rows[:limit]
    if not rows:
        return 0

    class Pick(Model):
        key: str
        why: str

    class SecondLook(Model):
        picks: list[Pick]

    wants = f"titles {prefs.titles}; search words {prefs.keywords}; job types {prefs.job_types}"
    def asks(key):  # what a posting whose text was read asks for: its three heaviest lines
        path = home() / "jobs" / "desc" / f"{key}.txt"
        return " | asks: " + "; ".join(s for _, s in lines.units(path.read_text(encoding="utf-8"))[:3])[:240] if path.exists() else ""
    titles = "\n".join(f"{r['key']} | {r['title']} | {r['company']} | {r['location']} | {(r['why'] or '')[:120]}{asks(r['key'])}"
                       for r in rows)
    out = ai.answer(prompts.build("second_look", profile=apply.factsheet(pf.profile().model_dump())[:5000], wants=wants,
                                  titles=apply.untrusted(titles)), SecondLook, ai.chosen(prefs.agent, "economy"), timeout=600)
    keys, n = {r["key"] for r in rows}, 0
    with db() as con:
        con.executemany("update jobs set data=json_set(coalesce(data, '{}'), '$.looked', ?) where key=?",
                        [(date.today().isoformat(), k) for k in keys])
        for p in out.picks:
            if p.key in keys:  # data.pick holds it against the next re-judge (held())
                why = " ".join(p.why.split())[:200]
                n += con.execute("update jobs set status='new', why=?, data=json_set(coalesce(data, '{}'), '$.pick', json(?)) "
                                 "where key=? and status='filtered'",
                                 ("AI second look: " + why, json.dumps({"at": date.today().isoformat(), "why": why}), p.key)).rowcount
    return n


def rank(n: int = 20) -> int:
    """One AI answer run judges the n best new postings from their texts: its score and why are kept next to JobGambit's
    own (data.ai, a badge on the Board), which the next rescore would otherwise overwrite. Returns how many were ranked."""
    from jobgambit.core import ai, apply, prompts
    from jobgambit.core.profile import Model

    class Ranked(Model):
        key: str
        score: int
        why: str

    class Ranking(Model):
        ranking: list[Ranked]

    with db() as con:
        rows = [dict(r) for r in con.execute("select key, title, company, location from jobs where status='new' "
                                             "order by score desc limit ?", (n,))]
    if not rows:
        return 0
    desc = lambda k: (home() / "jobs" / "desc" / f"{k}.txt").read_text(encoding="utf-8")[:1200] if (home() / "jobs" / "desc" / f"{k}.txt").exists() else ""
    text = "\n\n".join(f"KEY {r['key']}: {r['title']} | {r['company']} | {r['location']}\n{desc(r['key'])}" for r in rows)
    prefs = pf.Preferences.model_validate(pf.read("preferences"))
    wants = f"titles {prefs.titles}; types {prefs.job_types}; places {prefs.places}; remote {prefs.remote}; " + \
            "; ".join(f"{t.code}: {t.permit}" for t in prefs.targets)
    out = ai.answer(prompts.build("rank", profile=apply.factsheet(pf.profile().model_dump())[:6000], wants=wants,
                                  postings=apply.untrusted(text)), Ranking, ai.chosen(prefs.agent), timeout=600)
    keys = {r["key"] for r in rows}
    with db() as con:
        for r in out.ranking:
            if r.key in keys:
                con.execute("update jobs set data=json_set(coalesce(data, '{}'), '$.ai', json(?)) where key=?",
                            (json.dumps({"score": max(0, min(100, r.score)), "why": " ".join(r.why.split())[:200]}), r.key))
    return len(out.ranking)
