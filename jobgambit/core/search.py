"""One search run: every board for each target country, the remote feeds, and company career sites; then
dedupe, score, store, fetch missing descriptions, re-check open postings. Ported from the original jobs.py search().

Run from the app (Board → Search now), from the daily schedule (`jobgambit search`), or tests.
"""
import contextlib
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from babel import Locale

from jobgambit.core import boards, enrich, places, queries, rescore, score, sites, skillmap, sources, store
from jobgambit.core import profile as pf
from jobgambit.core.data import db, home, locked

STATUS = {"running": False, "log": [], "summary": ""}  # what the Board shows while a search runs
LOCK = threading.Lock()
RESCORE = threading.RLock()  # one full re-judge (and skill-map AI run) at a time: upkeep, a search and a settings change
BUSY = threading.Event()  # a full re-judge is running: the app doesn't stop itself meanwhile (server.watchdog)
SLOTS = {"workday": threading.Semaphore(2)}  # 21 Nov: 91 of 119 Workday sites, asked at once, answered with empty pages


def say(msg):
    STATUS["log"] = (STATUS["log"] + [msg])[-200:]


def state_path():
    return home() / "jobs" / "search_state.json"


def load_state():
    try:
        return json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):  # none yet, or half a file from a crash: start empty (the next save repairs it)
        return {"last_q": {}, "health": {}}


def save_state(s):
    state_path().parent.mkdir(parents=True, exist_ok=True)
    from jobgambit.core import data
    data.atomic_write(state_path(), json.dumps(s, ensure_ascii=False, indent=1))


def patch_state(**keys):
    """Only these keys, on the state file as it is now: what another writer saved meanwhile (the app's score_version,
    sites_seeded) stays. ponytail: load-and-save is not locked; two writers in the same millisecond can still clash."""
    s = load_state()
    s.update(keys)
    save_state(s)


def run(only: str = "") -> str:
    """The whole search. Returns a one-line summary."""
    if not LOCK.acquire(blocking=False):
        return "A search is already running."
    try:  # and in another process: the hourly LinkedIn batch, the app, the 09:00 task (freed even if one is killed)
        with locked("search") as ok:
            if not ok:
                return "A search is already running."
            STATUS.update(running=True, log=[], summary="")
            try:
                return _run(only)
            finally:
                STATUS["running"] = False
    finally:
        LOCK.release()


def _run(only):
    rescore.migrate()
    prefs = pf.Preferences.model_validate(pf.read("preferences")).model_dump()
    profile = pf.profile().model_dump()
    skillmap.ensure(profile, prefs)  # what the postings are matched on, made again if what it's made from changed
    if skillmap.STATE["error"]:
        say(f"Skill map not made: {skillmap.STATE['error']}")
    matcher = score.Matcher(prefs, profile)
    state, today = load_state(), date.today().isoformat()
    tasks = []  # (source name, country, fn, query or None, ctx)
    for target in prefs["targets"]:
        cc = target["code"]
        ctx = queries.board_ctx(prefs, cc)
        pack_boards, scanners, feeds = queries.pack_sources(cc)
        for bname, fn in {**boards.global_boards(cc), **pack_boards}.items():
            if (only and only != bname) or bname in prefs["sources_off"]:
                continue
            if bname in feeds:
                tasks.append((bname, cc, fn, None, {**ctx, "days": getattr(queries.pack_module(cc), "FEED_DAYS", {}).get(bname, 3)}))
                continue
            for q, kind in queries.queries(prefs, cc, bname, state):
                tasks.append((bname, cc, fn, q, {**ctx, "days": queries.days_back(state, bname, cc, q), "kind": kind}))
    if prefs["remote"] in ("remote", "any", "hybrid") and not only:
        for bname, fn in boards.REMOTE_BOARDS.items():
            if bname in prefs["sources_off"]:
                continue
            for q in prefs["titles"][:3]:
                tasks.append((bname, "", fn, q, {"country": "", "days": 7}))
    say(f"Searching {len({t[0] for t in tasks})} sources with {len(tasks)} searches…")

    by_board = {}
    for t in tasks:
        by_board.setdefault(t[0], []).append(t)

    def board_run(items):
        rows, ok, err, counts = [], [], "", []  # counts: (country, query, found, days, error) per search
        for bname, cc, fn, q, ctx in items:
            for wait in (0, 20):
                time.sleep(wait)
                boards.JOBSPY_ERRORS.pop(bname, None)
                try:
                    got = fn(q, ctx)
                    err = "; ".join(boards.JOBSPY_ERRORS.get(bname, []))[:200]
                except Exception as e:  # one broken query never stops the run
                    got, err = [], f"{type(e).__name__}: {str(e)[:150]}"
                if not err or "not available" in err.lower():
                    break
            rows += [{**r, "country": r.get("country") or cc} for r in got if sources.posted_ok(r.get("posted", ""), ctx.get("days", 30))]
            if not err and q:
                ok.append((cc, q))
            if q:
                counts.append((cc, q, len(got), ctx.get("days", 0), err))
            say(f"{bname}{' ' + cc if cc else ''} · {q or 'feed'}: {len(got)}" + (f" (problem: {err[:80]})" if err else ""))
            time.sleep(2 if bname == "linkedin" else 0)
        return bname, rows, ok, err, counts

    scanners = sites.scanners()
    # one target country: sites that can filter by it do (Workday, SmartRecruiters, SuccessFactors), else read all
    site_ctx = queries.board_ctx(prefs, prefs["targets"][0]["code"]) if len(prefs["targets"]) == 1 else {"country": "", "country_name": ""}

    def scan(c):
        fn = scanners.get(c["kind"])
        if not fn:
            return c, [], "unknown hiring system"
        try:
            with SLOTS.get(c["kind"], contextlib.nullcontext()):
                return c, fn(c["company"] or c["ref"], c["ref"], site_ctx), ""
        except Exception as e:
            return c, [], f"{type(e).__name__}: {str(e)[:100]}"

    if not only:
        sites.seed()
    todo = [] if only else sites.active()
    with ThreadPoolExecutor(max(1, len(by_board)) + 4) as pool:
        site_jobs = pool.map(scan, todo)
        board_results = list(pool.map(board_run, by_board.values()))
        site_results = list(site_jobs)
    wanted = {t["code"] for t in prefs["targets"]}
    open_to_all = re.compile(r"anywhere|worldwide|global|remote|work from home|europe|emea", re.I)

    def reachable(r):  # remote feeds list jobs limited to one region: keep the ones open to the person's countries
        if r["source"] not in boards.REMOTE_BOARDS:
            return True
        here = places.place(r["location"])
        return (here and here[2] in wanted) or bool(open_to_all.search(r["location"])) or any(
            Locale("en").territories.get(c, "~").lower() in r["location"].lower() for c in wanted)

    found = [r for _, rows, _, _, _ in board_results for r in rows if reachable(r)]
    for c, rows, err in site_results:  # a company's whole career site: keep its postings in the target countries (or where
        keep = []                      # it can't tell): "Brazil" and "Newtown Square, us" are abroad (places.country_of)
        for r in rows:
            where = places.country_of(r["location"], wanted)
            if not where or where in wanted:
                keep.append({**r, "country": where or r.get("country", "")})  # a reader's own country stays
        found += keep
        sites.record(c["kind"], c["ref"], len(rows), err)
        say(f"career site {c['company']}: {len(keep)}" + (f" (problem: {err})" if err else ""))

    # health + query dates (a failed query keeps its old date and is searched again next run)
    for bname, rows, ok, err, counts in board_results:
        for cc, q, n, days, e in counts:  # what each word found, and whether the board's cap cut it off (coverage)
            state.setdefault("queries", {}).setdefault(f"{bname}:{cc}", {})[q] = {
                "at": today, "n": n, "cap": bool(boards.cap(bname) and n >= boards.cap(bname)), "days": days, "err": e[:120]}
        h = state["health"].setdefault(bname, {"streak": 0})
        h.update(last=today, count=len(rows), error=err if not ok else "")
        h["streak"] = 0 if rows else h["streak"] + 1  # an error or nothing found: 3 runs in a row means it broke
        if h["streak"] == 3 and not only:
            from jobgambit.core import alerts
            try:
                alerts.send("sources", f"JobGambit: {bname} found nothing 3 searches in a row",
                            err or "It may have changed its pages. Settings › Search shows each source's last result.")
            except Exception as e:
                say(f"Alert not sent: {e}")
        for cc, q in ok:
            state["last_q"].setdefault(f"{bname}:{cc}", {})[q] = today
    if todo:
        bad = sum(1 for _, _, e in site_results if e)
        state["health"]["career sites"] = {"last": today, "count": sum(len(r) for _, r, _ in site_results),
                                           "error": f"{bad} of {len(todo)} failed" if bad else "", "streak": 0}
    new, filtered = store.store(found, matcher)
    if not only:  # a source that no longer exists (google, remoteok) leaves the health list, else it shows as broken forever
        known = {"career sites", *boards.REMOTE_BOARDS} | {b for t in prefs["targets"] for b in
                                                          [*boards.global_boards(t["code"]), *queries.pack_sources(t["code"])[0]]}
        state["health"] = {k: v for k, v in state["health"].items() if k in known}
    # only this run's own keys: the copy loaded at the start is up to two hours old (score_version, sites_seeded, probed)
    patch_state(health=state["health"], last_q=state["last_q"], queries=state.get("queries", {}),
                dropped=store.DROPPED[:])  # dropped: the titles filtered this run, for Settings › Search
    if not only:
        # 120 a run: about 2,200 fitting companies waited at 30 (21 Nov); the best-scored are checked first
        say(f"Checked company names on common hiring systems: {sites.probe(limit=120)} new career sites.")
        enrich.enrich(matcher)
    with db() as con:  # postings the person added by hand that no search had found: recall
        missed = con.execute("select count(*) from jobs where json_extract(data, '$.missed') >= ?",
                             ((date.today() - timedelta(days=30)).isoformat(),)).fetchone()[0]
    summary = f"{new} new postings on your board, {filtered} filtered out" + (
        f". In the last 30 days you added {missed} postings the search had missed" if missed else "") + (
        f". Sources with problems: {', '.join(b for b, h in state['health'].items() if h.get('error'))}" if any(
            h.get("error") for h in state["health"].values()) else "")
    STATUS["summary"] = summary
    say(summary)
    if not only:
        after_search(prefs)
    return summary


def after_search(prefs):
    """Optional AI ranking of the best new postings, one alert for strong new matches, and a check for replies."""
    from jobgambit.core import mail
    if mail.configured():
        try:
            r = mail.check_replies()
            say(f"Email: {len(r['changed'])} status changes from replies" + (f", {len(r['to_check'])} for you in Needs you" if r["to_check"] else ""))
        except Exception as e:
            say(f"Email check skipped: {e}")
    stale = mail.sweep()
    if stale:
        say(f"No news for {mail.STALE_DAYS} days, moved to no response: {', '.join(stale)}")
    from jobgambit.core.second_look import applicant_numbers, rank, second_look
    if prefs.get("ai_second_look"):
        try:
            n = second_look()
            say(f"AI second look: {n} filtered postings could fit you, back on the Board" if n else "AI second look: nothing more for you")
        except Exception as e:  # a bonus: no AI, or it failed
            say(f"AI second look skipped: {e}")
    if prefs.get("ai_ranking"):
        try:
            rank()
        except Exception as e:  # ranking is a bonus
            say(f"AI ranking skipped: {e}")
    if "linkedin" not in prefs.get("sources_off", []):
        try:
            say(f"How many applied: found for {applicant_numbers()} of today's best LinkedIn matches")
        except Exception as e:  # a bonus
            say(f"Applicant numbers skipped: {e}")
    with db() as con:
        top = con.execute("select title, company, score from jobs where status='new' and first_seen=? and score >= ? "
                          "order by score desc limit 5", (date.today().isoformat(), score.BANDS["strong"])).fetchall()
    if top:
        from jobgambit.core import alerts
        try:
            alerts.send("matches", f"JobGambit: {len(top)} strong new matches",
                        "\n".join(f"{int(r['score'])} · {r['title']} · {r['company']}" for r in top))
        except Exception as e:
            say(f"Alert not sent: {e}")


def normal_priority():
    """A scheduled task runs below normal, and Windows 11 then gives it about a tenth of a core: 0.17's first re-judge
    took hours that way (2026-10-31). The migration asks for normal priority."""
    if os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x20)  # NORMAL_PRIORITY_CLASS


def health() -> dict:
    return load_state().get("health", {})
