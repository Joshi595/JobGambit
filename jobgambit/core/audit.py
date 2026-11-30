"""The daily audit: how many postings the person would want does the filter hide? Every day 10 hidden postings of the
last WINDOW days are drawn at random, a fixed share from each group below; the person labels each "good one", "rightly
hidden" or "not sure". From the labels: per group the share of good ones (with a Wilson 95% interval), times the
group's postings this week, is what the filter hides a week. This is "elusion testing", the standard way to measure
what a filter loses. Postings filed by the person's own settings (a type, an age) or as duplicates are not audited.
"""
import json
import math
import os
import random
from datetime import date, timedelta

from jobgambit.core import profile as pf
from jobgambit.core import places, score
from jobgambit.core.data import db, home

WINDOW = 7  # days of postings (by first seen) a day's sample is drawn from
SHARE = {"excluded": 1, "ai_passed": 1, "unread": 3, "no_text": 1, "near": 2, "weak": 1, "offtopic": 1}  # a day
SPARE = ("unread", "near")  # where a short group's share goes
LABELS = ("good", "ok", "unsure")
WENT_FOR = ("shortlisted", "applying", "applied")  # statuses that say the person went for a posting


def _min_score() -> float:
    return pf.Preferences.model_validate(pf.read("preferences")).board_min_score or score.BANDS["good"]


def group(r: dict, has_text: bool, min_score: float) -> str:
    """The one group a filtered posting belongs to (first match wins), '' when it is not audited."""
    why, data = r["why"] or "", json.loads(r["data"] or "{}")
    if why.startswith("[excluded]"):
        return "excluded" if (r["score"] or 0) >= min_score else ""
    if not why.startswith(("[junk]", "[weak]")):
        return ""
    if data.get("looked"):
        return "ai_passed"
    if not has_text:
        return "no_text" if data.get("read") else "unread"
    if why.startswith("[weak]"):
        return "near" if (r["score"] or 0) >= min_score - 10 else "weak"
    return "offtopic"


_TEXTS: dict = {}


def texts() -> dict[str, float]:
    """key -> modification time of every stored posting text (58,000 files: listed once while the folder is unchanged;
    the audit and the Coverage page each listed it again)."""
    folder = home() / "jobs" / "desc"
    if not folder.exists():
        return {}
    stamp = (str(folder), folder.stat().st_mtime_ns)
    if _TEXTS.get("stamp") != stamp:
        _TEXTS.update(stamp=stamp, files={e.name[:-4]: e.stat().st_mtime for e in os.scandir(folder) if e.name.endswith(".txt")})
    return _TEXTS["files"]


def _groups() -> dict[str, list[dict]]:
    """group -> the filtered postings of the last WINDOW days in it."""
    since, min_score = (date.today() - timedelta(days=WINDOW - 1)).isoformat(), _min_score()  # today and 6 days back
    texts_ = texts()
    targets = [t.code for t in pf.Preferences.model_validate(pf.read("preferences")).targets]
    with db() as con:  # the person's countries only (or not known): a job abroad is no posting they'd want
        rows = [dict(r) for r in con.execute(f"select * from jobs where status='filtered' and first_seen >= ? and (coalesce(country, '') = '' "
                                             f"or country in ({','.join('?' * len(targets)) or 'null'}))", (since, *targets))]
    out = {g: [] for g in SHARE}
    for r in rows:
        where = places.country_of(r["location"], targets)  # a board's row carries the searched country: its place decides
        if targets and where and where not in targets:
            continue
        g = group(r, r["key"] in texts_, min_score)
        if g:
            out[g].append(r)
    return out


def _card(r: dict, g: str) -> dict:
    return {"key": r["key"], "title": r["title"], "company": r["company"], "location": r["location"], "url": r["url"],
            "source": r["source"], "why": r["why"], "score": r["score"], "group": g,
            "label": json.loads(r["data"] or "{}").get("audit", {}).get("label")}


def sample(day: str = "") -> list[dict]:
    """Today's postings to label: drawn once a day (seeded by the day), each posting at most once ever."""
    day = day or date.today().isoformat()
    with db() as con:
        # only that day's window can hold its draw: json_extract is read for a week of postings, not for all of them
        since = (date.fromisoformat(day) - timedelta(days=WINDOW - 1)).isoformat()
        drawn = [dict(r) for r in con.execute("select * from jobs where first_seen >= ? and json_extract(data, '$.audit.day')=? "
                                              "order by key", (since, day))]
    if drawn:
        return [_card(r, json.loads(r["data"])["audit"]["group"]) for r in drawn]
    rng, pools = random.Random(day), {}
    for g, rows in _groups().items():
        pools[g] = (len(rows), sorted((r for r in rows if "audit" not in json.loads(r["data"] or "{}")), key=lambda r: r["key"]))
    picks, short = [], 0
    for g, n in SHARE.items():
        size, pool = pools[g]
        got = rng.sample(pool, min(n, len(pool)))
        picks += [(g, size, r) for r in got]
        short += n - len(got)
        pools[g] = (size, [r for r in pool if r not in got])
    for g in SPARE:
        size, pool = pools[g]
        got = rng.sample(pool, min(short, len(pool)))
        picks += [(g, size, r) for r in got]
        short -= len(got)
    with db() as con:
        con.executemany("update jobs set data=json_set(coalesce(data, '{}'), '$.audit', json(?)) where key=?",
                        [(json.dumps({"day": day, "group": g, "of": size, "score": r["score"]}), r["key"]) for g, size, r in picks])
    return sorted((_card(r, g) for g, _, r in picks), key=lambda c: c["key"])


def label(key: str, value: str) -> dict:
    """The person's answer for one drawn posting. A good one also goes to the Board and stays (as "Move to my board")."""
    if value not in LABELS:
        raise ValueError(value)
    with db() as con:
        n = con.execute("update jobs set data=json_set(data, '$.audit.label', ?, '$.audit.at', ?) where key=? and "
                        "json_extract(data, '$.audit') is not null", (value, date.today().isoformat(), key)).rowcount
        if n and value == "good":
            con.execute("update jobs set status='new', data=json_set(data, '$.kept', json('true')) where key=? and status='filtered'", (key,))
    return {"ok": bool(n)}


def wilson(good: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if not n:
        return 0.0, 1.0
    p, d = good / n, 1 + z * z / n
    mid, half = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, mid - half), min(1.0, mid + half)


def report(days: int = 28) -> dict:
    """Per group: labels (n, good, ok), the good rate with its interval, the group's postings this week and the wanted
    ones it hides a week. Totals over the measured groups; went_for: postings a week the person went for (applied,
    queued, starred); miss_share: hidden ÷ (hidden + went_for), "at most" (unseen Board postings aren't counted)."""
    since = (date.today() - timedelta(days=days)).isoformat()
    with db() as con:
        labelled = [json.loads(r[0])["audit"] for r in con.execute(
            "select data from jobs where json_extract(data, '$.audit.label') is not null and json_extract(data, '$.audit.day') >= ?", (since,))]
        # by status only: data.kept is also set by an undone skip and by a "good one" label (review, 22 Nov)
        went = con.execute(f"select count(*) from jobs where first_seen >= ? and status in ({','.join('?' * len(WENT_FOR))})",
                           (since, *WENT_FOR)).fetchone()[0]
    sizes = {g: len(rows) for g, rows in _groups().items()}
    groups, not_measured = {}, []
    for g in SHARE:
        mine = [a for a in labelled if a["group"] == g]
        good, ok = sum(a["label"] == "good" for a in mine), sum(a["label"] == "ok" for a in mine)
        rate = good / (good + ok) if good + ok else None
        low, high = wilson(good, good + ok) if rate is not None else (None, None)
        groups[g] = {"n": len(mine), "good": good, "ok": ok, "rate": rate, "low": low, "high": high, "rows": sizes[g],
                     "hidden": rate * sizes[g] if rate is not None else None,
                     "hidden_low": low * sizes[g] if rate is not None else None, "hidden_high": high * sizes[g] if rate is not None else None}
        if rate is None:
            not_measured.append(g)
    measured = [v for v in groups.values() if v["rate"] is not None]
    hidden = sum(v["hidden"] for v in measured)
    went_for = went * 7 / days
    return {"groups": groups, "not_measured": not_measured, "hidden": hidden,
            "hidden_low": sum(v["hidden_low"] for v in measured), "hidden_high": sum(v["hidden_high"] for v in measured),
            "went_for": went_for, "miss_share": hidden / (hidden + went_for) if hidden + went_for else None,
            "labels": len(labelled)}
