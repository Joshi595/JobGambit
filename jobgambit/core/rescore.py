"""Judging stored postings again: after the person changed what they look for or their CV (rescore, refresh), and once
after an update changed the formula (migrate). One at a time (search.RESCORE); the app doesn't stop itself meanwhile."""
import contextlib
import json
from datetime import date, timedelta

from jobgambit.core import score, search, skillmap, sources, store
from jobgambit.core import profile as pf
from jobgambit.core.data import db, home, locked


def rescore() -> int:
    with search.RESCORE, busy():
        return _rescore()


@contextlib.contextmanager
def busy():
    search.BUSY.set()
    try:
        yield
    finally:
        search.BUSY.clear()


def _rescore() -> int:
    """After the person changed what they look for (or their CV): every open posting judged again (score, type,
    reason, status), so the Board's tabs and Less relevant follow at once. The skill map is made again first if what it
    is made from changed. One posting found twice at two names of one employer shows once. Starred postings and ones
    moved to the board by hand stay where they are. Returns how many changed status."""
    prefs = pf.Preferences.model_validate(pf.read("preferences")).model_dump()
    profile = pf.profile().model_dump()
    skillmap.ensure(profile, prefs)
    matcher = score.Matcher(prefs, profile)

    def open_jobs():
        with db() as con:
            return [dict(r) for r in con.execute("select * from jobs where status in ('new', 'filtered', 'shortlisted')")]

    changed = _write(_judged(open_jobs(), matcher))  # first without the fit check: the Board has its new scores in minutes
    return changed


BLOCK = 5000  # postings judged at a time: only their texts and vectors are in memory (22 Nov: all at once, MemoryError)


def _judged(jobs: list[dict], matcher, query: str = "") -> list[tuple]:
    """(row, fields, why_off, kept, data) for every posting, judged BLOCK at a time: each block's texts are read, used,
    then let go."""
    path = lambda k: home() / "jobs" / "desc" / f"{k}.txt"
    out = []
    for i in range(0, len(jobs), BLOCK):
        block = [{**r, "company": r["company"] or "", "location": r["location"] or ""} for r in jobs[i:i + BLOCK]]
        text = {r["key"]: path(r["key"]).read_text(encoding="utf-8") if path(r["key"]).exists() else "" for r in block}
        sims = {}
        for r in block:
            fields, why_off = matcher.assess(r, text[r["key"]], sims.get(r["key"]))
            data = json.loads(r["data"] or "{}")
            out.append((r, fields, why_off, r["status"] == "shortlisted" or store.held(data, why_off), data))
    return out


def _write(judged: list[tuple]) -> int:
    """Postings judged (_judged), written in one short write (the app stays usable meanwhile). Returns how many moved."""
    changed, rows = 0, []
    shown = {}  # title -> postings on the Board: a twin at another name of the same employer goes under Less relevant
    for r, fields, why_off, kept, data in sorted(judged, key=lambda x: (not x[3], -x[1]["score"], x[0]["first_seen"] or "")):
        same = sources.slug(sources.clean_title(r["title"]), 60)
        if not kept and not why_off and any(store.same_company(r, o) for o in shown.get(same, [])):
            why_off = "duplicate"
        status = store.kept_status(r["status"], data, why_off) if kept else store.off_status(why_off) or "new"
        if status in ("new", "shortlisted"):
            shown.setdefault(same, []).append(r)
        changed += status != r["status"]
        rows.append((fields["score"], store.tagged(data, why_off, fields["why"]), fields["type"], status, json.dumps(fields["parts"]),
                     r["key"], r["status"]))
    with db() as con:  # a posting the person moved meanwhile (applying, skipped) keeps its new status
        con.executemany("update jobs set score=?, why=?, type=?, status=?, data=json_set(coalesce(data, '{}'), '$.fit', json(?)) "
                        "where key=? and status=?", rows)
    return changed


def refresh(search_too: bool):
    """What the person looks for changed (Settings): judge the stored postings again, then search with the new words."""
    search.say(f"Your search settings changed: {rescore()} postings moved.")
    if search_too:
        search.run()


def migrate() -> int:
    """Scores from an older formula (score.VERSION): every stored posting judged again, once (rescore() makes the skill
    map first). Returns how many moved."""
    with search.RESCORE, busy():  # a second caller in this process waits, then finds it done
        if search.load_state().get("score_version") == score.VERSION:
            return 0
        with locked("rescore") as ok:
            if not ok:
                return 0  # another process (the app, or a scheduled task) is on it
            search.normal_priority()
            moved = _rescore()
            search.patch_state(score_version=score.VERSION)
            return moved
