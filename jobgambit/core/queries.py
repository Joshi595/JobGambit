"""What a search asks each board: the person's words per job type and board, how far each search looks back, how often
every word comes round, and the country pack's own boards, hiring systems and feeds."""
import importlib
import re
from datetime import date

from babel import Locale

from jobgambit.core import boards, countries, places, score

QUERIES_PER_BOARD = {"linkedin": 3}  # LinkedIn rate-limits bursts; the rest rotates through more
DEFAULT_QUERIES = 6
MAX_LOOKBACK = 30  # days a search looks back at most: a word searched again after N days looks back N + 1 (up to this)
MAX_PER_RUN = 30  # searches per board and run when a long word list needs more to come round within MAX_LOOKBACK
SIDE_TITLES = 5  # a job type marked "Also" searches its words with this many of the person's titles


def pack_module(country):
    try:
        return importlib.import_module(f"jobgambit.countries.{country.lower()}.sources") if country else None
    except ModuleNotFoundError:
        return None


def pack_sources(country):
    mod = pack_module(country)
    return getattr(mod, "BOARDS", {}), getattr(mod, "SCANNERS", {}), getattr(mod, "FEEDS", set())


PLAIN = {"full_time", "part_time", "freelance", "phd"}  # job types searched with the person's words alone


def type_words(kind, country, prefs) -> list[str]:
    """The words searched in front of the person's words for a job type: the country pack's, then the worldwide ones."""
    words = [*(countries.pack(country).get("search_words") or {}).get(kind, []), *score.SEARCH_WORDS.get(kind, [])]
    level = (prefs.get("thesis_level") or "").lower()
    if kind == "thesis" and level in ("bachelor", "master"):
        words = [f"{level} thesis" if w == "thesis" else w for w in words if not re.search("bachelor|master", w, re.I) or level in w.lower()]
    if kind == "internship" and not prefs.get("mandatory_internship"):
        words = [w for w in words if w.lower() != "pflichtpraktikum"]
    return list(dict.fromkeys(words))


def queries(prefs, country, board, state, every: bool = False):
    """(query, job type) pairs. The person's titles and keywords in the country's languages; each chosen job type with
    search words of its own (Werkstudent, Praktikum, Masterarbeit…) is its own group of "<type word> <word>" queries.
    The groups take turns, a board's worth each, at most three boards' worth in all; a type marked "Also" (side_types)
    gets every other turn, so a main type is searched twice as often, and pairs its type words with the first
    SIDE_TITLES titles only. A long word list gets more searches per run (boards other than LinkedIn, up to
    MAX_PER_RUN), so every query comes round within MAX_LOOKBACK days. Least recently searched first. A search word
    typed for a job type that wasn't chosen ("Praktikum X") is left out. every: all of them, not one run's share."""
    from babel.languages import get_official_languages
    langs = {"en", *(get_official_languages(country, de_facto=True) if country else ())}
    words = list(dict.fromkeys(prefs.get("titles", []) + [w for lang, ws in prefs.get("keywords", {}).items() if lang in langs for w in ws]))
    kinds = prefs.get("job_types") or ["full_time"]
    order = list(dict.fromkeys("" if k in PLAIN or not type_words(k, country, prefs) else k for k in kinds))
    own = [k for k in order if k in getattr(pack_module(country), "TYPED", {}).get(board, ())]
    if own:  # the board filters these job types itself: one group, the plain words, every one of these types at once
        order = list(dict.fromkeys("+".join(own) if k in own else k for k in order))
    m = score.Matcher({}, {})
    typed = {w: k for w in words if (k := m.kind(w, country)) != "full_time"}  # "Werkstudent Data": searched as it is
    wanted = lambda k: k in kinds or (k in ("graduate", "phd") and bool(set(kinds) & score.FULL))  # as score.assess shows them
    side = set(prefs.get("side_types") or ())
    group = lambda k: (lambda g: "+".join(own) if g in own else g)("" if k in PLAIN or not type_words(k, country, prefs) else k)
    main = {group(k) for k in kinds if k not in side} or set(order)  # all marked "Also": the same as none
    groups = {g: [] for g in order}
    for w in words:
        if w in typed:
            if wanted(typed[w]):
                groups[typed[w] if typed[w] in groups else order[0]].append((w, typed[w]))
        elif "" in groups:
            groups[""].append((w, ""))
    for k in order:
        if "+" in k or k in own:
            groups[k] += [(w, k) for w in words if w not in typed]
        elif k:
            pool = [w for w in prefs.get("titles", [])[:SIDE_TITLES] if w not in typed] if k not in main else words
            groups[k] += [(f"{tw} {w}", k) for tw in type_words(k, country, prefs) for w in pool if w not in typed]
    last = state["last_q"].get(f"{board}:{country}", {})
    hot = cut_off(state, board, country) & {q for g in groups.values() for q, _ in g}  # only words still searched
    first = set() if board in QUERIES_PER_BOARD else hot  # LinkedIn (3 a run, no extra) would search nothing else
    for g in groups.values():  # a word the board's cap cut off goes first (it misses postings), then least recently searched
        g.sort(key=lambda qk: (qk[0] not in first, last.get(qk[0], "")))
    total = sum(len(g) for g in groups.values())
    if every:
        return [qk for g in groups.values() for qk in g]
    cap = QUERIES_PER_BOARD.get(board, DEFAULT_QUERIES) * min(len(order), 3)
    if board not in QUERIES_PER_BOARD:  # a long word list: enough per run to come round within MAX_LOOKBACK days
        cap = min(MAX_PER_RUN, max(cap, -(-total // MAX_LOOKBACK)))
    if board != "linkedin" and hot:  # one more search a run per cut-off word (LinkedIn runs hourly anyway)
        cap = max(cap, min(MAX_PER_RUN, cap + len(hot)))
    out, rest, turn = [], [(groups[g], g in main) for g in order], 0
    while len(out) < cap and any(g for g, _ in rest):  # a group with fewer words leaves its turns to the others
        for g, is_main in rest:
            if g and len(out) < cap and (is_main or turn % 2 == 0):
                out.append(g.pop(0))
        turn += 1
    return out


def days_back(state, board, country, q):
    """How far a search looks back: since it last ran (a word comes round every few days), at most MAX_LOOKBACK. LinkedIn
    was capped at 7 days while its words came round every ~3 weeks: most postings were never searched for."""
    last = state["last_q"].get(f"{board}:{country}", {}).get(q)
    if not last:
        return 14
    days = (date.today() - date.fromisoformat(last)).days
    if q in cut_off(state, board, country):  # its last search came back full: look back only to then, so the cap covers less
        return max(1, min(MAX_LOOKBACK, days + 1))  # (+1: a day ago at a later hour is still in)
    return max(3, min(MAX_LOOKBACK, days + 1))


def cut_off(state, board, country) -> set:
    """Words whose last search on this board returned the board's cap: more postings were there (plan 3.2)."""
    return {q for q, v in state.get("queries", {}).get(f"{board}:{country}", {}).items() if v.get("cap")}


def coverage(prefs, state) -> dict:
    """{country: {board: {queries, per_run, runs (runs for every query to come round once), days, lookback, gap}}} for
    the boards searched with the person's words (Settings › Search shows it; gap: postings older than the look-back can
    be missed, fewer search words help). days: measured, from the oldest last search date once every word has run
    (LinkedIn runs hourly, so runs are not days), else runs (one daily run)."""
    out = {}
    for t in prefs.get("targets") or []:
        cc = t["code"] if isinstance(t, dict) else t.code
        pack_boards, _, feeds = pack_sources(cc)
        out[cc] = {}
        for board in [b for b in {**boards.global_boards(cc), **pack_boards} if b not in feeds and b not in prefs.get("sources_off", [])]:
            every = [q for q, _ in queries(prefs, cc, board, state, every=True)]
            total, per_run = len(every), len(queries(prefs, cc, board, state))
            runs = -(-total // max(per_run, 1))
            last = state.get("last_q", {}).get(f"{board}:{cc}", {})
            days = (date.today() - date.fromisoformat(min(last[q] for q in every))).days + 1 if every and all(q in last for q in every) else runs
            out[cc][board] = {"queries": total, "per_run": per_run, "runs": runs, "days": days, "lookback": MAX_LOOKBACK,
                              "gap": days > MAX_LOOKBACK}
    return out


def board_ctx(prefs, cc) -> dict:
    """What a board search gets for a country. One place: searched around it (the radius in miles, as JobSpy wants it).
    Several places in the country: the whole country, and the distance score judges (searching only the first place
    missed every other city)."""
    name = Locale("en").territories.get(cc, cc)
    here = [p for p in prefs.get("places") or [] if (places.place(p) or (0, 0, cc))[2] == cc]
    one, radius = (here[0] if len(here) == 1 else ""), prefs.get("radius_km") or 50
    return {"country": cc, "country_name": name.lower(), "location": one or name, "remote": prefs.get("remote", "any"),
            "place": one, "radius": radius, "distance": round(radius / 1.609), "job_types": prefs.get("job_types") or []}
