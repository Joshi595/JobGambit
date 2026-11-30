"""A posting's text as weighted lines: under a requirements heading a line counts fully, tasks and nice-to-haves
half, company story and benefits not at all (score.Matcher scores each line's skills)."""
import re

from jobgambit.core import score  # norm(), read when called: score imports this module

WEIGHT = {"req": 1.0, "task": 0.5, "nice": 0.5, "about": 0.0, "none": 0.8}  # how much a posting's line counts, by its section
MAX_UNITS = 30  # lines of a posting read at most, the heaviest first
# A short line that opens a section of a posting, by what it says (first match wins). Bullets are lost in stored texts,
# so a short requirement line can look like a heading: these are words such lines rarely use.
HEADINGS = [(kind, re.compile(rx, re.I)) for kind, rx in [
    ("nice", r"nice.to.have|\bbonus|pluspunkt|wünschenswert|von vorteil|preferred (qualif|skill|experience)|desirable|good to have"),
    ("none", r"about the (job|role|position)|über die stelle|stellenbeschreibung|job description"),
    ("about", r"über uns|about us|wer wir sind|who we are|was wir (dir |ihnen )?bieten|(was|das) bieten wir|wir bieten|we offer|our offer|"
              r"what.?s in it for you|why you.?ll love|your perks|"
              r"unser angebot|benefit|perks|vorteile|^(warum|why)\b|\bkontakt\b|\bcontact\b|ansprechpartner|bewerbung|how to apply|"
              r"interessiert|interesse geweckt|interested|(das|unser|über das) unternehmen|about the company|kultur|culture|"
              r"gehalt|salary|vergütung|compensation|chancengleich|equal opportunit|diversity|vielfalt|hinweis"),
    ("task", r"aufgabe|tätigkeit|\btasks?\b|responsib|you.?ll do|you will do|your role|deine rolle|ihre rolle|the role|mission|"
             r"erwartet (dich|sie)|(dich|sie) erwartet|duties|verantwortungsbereich|your impact|day.to.day|you.?ll be doing|"
             r"was du (bewegst|machst|tust)|(dein|ihr|your) job|objective|scope"),
    ("req", r"\bprofile?\b|anforderung|voraussetzung|qualifi|mitbring|bringst|bringen sie|you bring|you.?ll bring|requirement|"
            r"looking for|suchen wir|wir suchen|your background|^skills$|skill.?set|(your|deine|key|required|technical) skills|"
            r"überzeug|begeisterst|auszeichne|zeichnet|expect|erwarten wir|wir erwarten|uns wünschen|must.have|who you are|about you")]]
NICE = re.compile(r"nice.to.have|\ba plus\b|\bein plus\b|von vorteil|wünschenswert|\bideal(ly|erweise)\b|preferred|desirable|"
                  r"\bbonus\b|advantage|vorteilhaft|pluspunkt|beneficial|gerne gesehen|\boptional\b|wäre schön|would be great", re.I)
SENTENCE = re.compile(r"(?<=[.!?;])\s+(?=[A-ZÄÖÜ0-9])")


def heading(line: str, stop: bool = False) -> str:
    """The kind of section a short line opens ("Dein Profil" -> req, "Wir bieten" -> about), '' for any other line.
    stop: a full stop may end it too, on a line of at most 4 words (postings whose headings end with one: "Deine Aufgaben.";
    "Kenntnisse in Docker sind von Vorteil." stays a line)."""
    bare = line.strip().rstrip(" :?!" + ("." if stop else "")).strip()
    if not bare or len(bare) > 70 or len(bare.split()) > (4 if stop else 7) or bare.endswith(".") or "," in bare:
        return ""
    return next((kind for kind, rx in HEADINGS if rx.search(bare)), "")


def units(desc: str) -> list[tuple[float, str]]:
    """(weight, line) for what a posting asks and tells, from its raw text: under a requirements heading 1, tasks and
    nice-to-haves 0.5 (a "nice to have" line anywhere too), company story and benefits 0; a posting without such headings
    0.8 a line. With requirement or task headings, what comes before the first one is the company's story. Long lines
    are split into sentences; the same line counts once; at most MAX_UNITS, the heaviest first."""
    lines = [re.sub(r"^[\s\-–•·*▪◦●✓✔►>#]+|\*\*", "", line).strip() for line in str(desc or "").splitlines()]
    kinds = [heading(line) for line in lines]
    dotted = [heading(line, stop=True) if line.endswith(".") else k for line, k in zip(lines, kinds)]
    stops = sum(a != b for a, b in zip(dotted, kinds)) >= 2  # its headings end with a full stop: else "Warum wir?" would
    kinds = dotted if stops else kinds                         # swallow the rest as company story ("Deine Aufgaben.")
    section = "about" if {"req", "task"} & set(kinds) else "none"
    out, seen = [], set()
    for line, kind in zip(lines, kinds):
        if kind and not (stops and line.endswith(".") and kind == section):  # "Du bringst Erfahrung mit." under "Dein
            section = kind                                                  # Profil." is a requirement, not a heading
            continue
        for s in SENTENCE.split(line) if len(line) > 300 else [line]:
            key = " ".join(score.norm(s).split())
            w = WEIGHT[section]
            if len(key) < 2 or key in seen or not w:
                continue
            seen.add(key)
            out.append((min(w, WEIGHT["nice"]) if NICE.search(s) else w, s))
    return sorted(out, key=lambda u: -u[0])[:MAX_UNITS]
