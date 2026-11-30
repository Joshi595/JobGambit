"""Reading postings' pages: the text of every open posting that came without one (and of filtered ones judged on
their title alone), judged again from it; open Board postings re-checked, a taken-down one marked expired."""
import html
import itertools
import json
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from jobgambit.core import ats, liveness, net, posting, queries, sites, store
from jobgambit.core.data import db, home


def say(msg):
    """The search's log (search.STATUS), looked up when used: search imports this module."""
    from jobgambit.core import search
    search.say(msg)


def by_host(rows, cap=None):
    """Rows taken in turns from each site, so parallel requests go to different sites; at most cap from one site."""
    hosts = {}
    for r in rows:
        hosts.setdefault(urllib.parse.urlparse(r["url"] or "").netloc, []).append(r)
    return [r for turn in itertools.zip_longest(*(h[:cap] for h in hosts.values())) for r in turn if r]


RECHECK = 3  # days between checks that a Board posting is still open (the Board holds only the good, recent ones)
CHUNK = 300  # pages read, then saved: a run cut short keeps what it read (31 Oct-21 Nov one write at the end saved nothing)
PER_SITE = 200  # pages one site is asked for per run: an aggregator's thousands of rows wait their turn


def enrich(matcher):
    """Fetch the descriptions of every open posting that came without one (LinkedIn, university lists…), and of every
    one within the person's maximum age filtered on its title alone, and judge them again from their text: one whose
    text fits goes to the Board, saying so. Also re-checks every open posting not checked for RECHECK days: one that was
    taken down is marked expired. A site that says "too many requests" (429) is left alone for the rest of the run. A
    page that answered without a usable text is marked read and not asked again."""
    due, recent = (date.today() - timedelta(days=RECHECK)).isoformat(), (date.today() - timedelta(days=matcher.max_age)).isoformat()
    unread = lambda r: not (home() / "jobs" / "desc" / f"{r['key']}.txt").exists() and not json.loads(r["data"] or "{}").get("read")
    with db() as con:
        rows = [dict(r) for r in con.execute("select * from jobs where status in ('new', 'shortlisted') order by score desc")]
        titled = [dict(r) for r in con.execute("select * from jobs where status='filtered' and (why like '[junk]%' or why like '[weak]%') "
                                               "and first_seen >= ? order by score desc, first_seen desc, key", (recent,))]
    titled = [r for r in titled if unread(r)]
    todo = by_host([r for r in rows if unread(r)] + titled, PER_SITE)
    stale = [r for r in rows if r["first_seen"] <= due and json.loads(r["data"] or "{}").get("checked", r["first_seen"]) <= due]
    busy = set()  # sites that answered 429

    def fetch(r):  # one odd page is "uncertain", never the end of the check (20 Nov: an address in a list of lists)
        try:
            return read(r)
        except Exception:
            return r, "", "uncertain"

    def read(r):
        host = urllib.parse.urlparse(r["url"] or "").netloc
        if host in busy:
            return r, "", "busy"
        for pattern, describe in getattr(queries.pack_module(r.get("country") or ""), "DESCRIBE", {}).items():
            if re.search(pattern, r["url"] or ""):  # a page built by JavaScript: its text from the source's own API
                status, text = describe(r["url"])
                if status == 429:
                    busy.add(host)
                    return r, "", "busy"
                return r, text, "expired" if status in (404, 410) else "active" if text else "uncertain"
        try:
            status, page, final = net.http(liveness.check_url(r["url"]), timeout=20)
        except Exception:
            return r, "", "uncertain"
        if status == 429:
            busy.add(host)
            return r, "", "busy"
        refs = {ats.ats_ref(html.unescape(h)) for h in re.findall(r'href="([^"]+)"', page)} - {None}
        if len(refs) == 1:  # one hiring system linked from the posting page: the company's (several: an aggregator's list)
            sites.add(*refs.pop(), r["company"], "posting page")
        verdict = liveness.classify(status, page, r["url"], final)[0]
        jp = posting.job_posting(page)
        text = posting.from_jsonld(jp)["description"] if jp else ""
        if len(text.split()) < 60:
            import trafilatura
            text = trafilatura.extract(page) or ""
        return r, text if verdict != "expired" else "", verdict

    work, read_n, gone = todo + [r for r in stale if r not in todo], 0, 0
    with ThreadPoolExecutor(6) as pool:
        for i in range(0, len(work), CHUNK):
            results = list(pool.map(fetch, work[i:i + CHUNK]))
            save_read(results, matcher)
            read_n, gone = read_n + sum(bool(t) for _, t, _ in results), gone + sum(v == "expired" for _, _, v in results)
    say(f"Read {read_n} job descriptions; {gone} postings were taken down.")


def save_read(results, matcher):
    """One chunk of enrich(): texts, verdicts and new judgements into the database."""
    sims = {}
    with db() as con:
        for r, text, verdict in results:
            data = json.loads(r["data"] or "{}")
            if verdict == "expired":  # (where its status is still the one read: the person may have queued or sent it since)
                con.execute("update jobs set status='expired' where key=? and status=?", (r["key"], r["status"]))
                continue
            if verdict == "active":
                data["checked"] = date.today().isoformat()
            if verdict != "busy" and not (text and len(text.split()) >= 60):
                data["read"] = date.today().isoformat()  # it answered without a text to judge: not asked again
            if text and len(text.split()) >= 60:
                (home() / "jobs" / "desc").mkdir(parents=True, exist_ok=True)
                (home() / "jobs" / "desc" / f"{r['key']}.txt").write_text(text[:12000], encoding="utf-8")
                fields, why_off = matcher.assess(r, text, sims.get(r["key"]))
                rescued = r["status"] == "filtered" and not why_off  # the title said no, the posting says yes
                status = store.kept_status(r["status"], data, why_off) if store.held(data, why_off) else                     store.off_status(why_off) or ("new" if rescued else r["status"])
                why = store.tagged(data, why_off, ("found after reading the posting · " if rescued else "") + fields["why"])
                con.execute("update jobs set score=?, why=?, deadline=?, type=?, status=? where key=? and status=?",
                            (fields["score"], why, fields["deadline"], fields["type"], status, r["key"], r["status"]))
                data["language"], data["fit"] = fields["language"], fields["parts"]
            # only its own keys, minutes after it read the rows: a send attempt or an answer saved since stays
            mine = {k: data[k] for k in ("checked", "language", "read", "fit") if k in data}
            if mine:
                con.execute("update jobs set data=json_patch(coalesce(data, '{}'), ?) where key=?", (json.dumps(mine), r["key"]))
