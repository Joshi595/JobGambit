"""Is a posting still open? Its page read for the signs of a closed posting (adapted from career-ops' liveness rules,
MIT), a bot check told apart from an answer, and LinkedIn's own address for a posting."""
import re
import unicodedata
import urllib.parse

from jobgambit.core import net

# ---------------------------------------------------------------- liveness (career-ops liveness-core)
EXPIRED = [r"diese stelle (ist )?(nicht mehr|bereits) (verfugbar|besetzt|vergeben|aktiv)",
           r"(stellenangebot|stellenanzeige) (ist )?nicht mehr (verfugbar|aktiv|online)",
           r"\bjob nicht mehr verfugbar", r"stellenanzeige wurde nicht gefunden",
           r"bewerbungsfrist (ist )?(abgelaufen|vorbei)", r"no longer accepting applications", r"nicht (mehr|langer) vakant",
           r"(job|position|posting|role|vacancy) (is )?no longer (available|open|active)",
           r"this (job|role|position|vacancy) (has been|is) closed", r"applications? (are|is|have been) closed",
           r"has (already )?been filled", r"\bjob expired\b", r"offre (n'est plus|expiree|pourvue)", r"oferta (caducada|cerrada|expirada)"]
CONDITIONAL = r"\b(until|once|when|after|if|sobald|bis|wenn|nachdem)\b"
CHALLENGE = r"just a moment|verify you are human|ray id|captcha|access denied"
APPLY = r"\b(apply now|apply for this|jetzt bewerben|online bewerben|bewerben|postuler|aplicar|candidatar)\b"


def fold(text):
    return " ".join(unicodedata.normalize("NFKD", net.plain(text)).encode("ascii", "ignore").decode().lower().split())


def expiry(text: str) -> str:
    """The words that say a posting is gone, or '': never inside a condition ("until the position is filled")."""
    t = fold(text)
    for pat in EXPIRED:
        m = re.search(pat, t)
        if m and not re.search(CONDITIONAL, " ".join(t[:m.start()].split()[-10:])):
            return m.group(0)
    return ""


def classify(status, text, url="", final_url=""):
    """(verdict, reason), verdict active | expired | uncertain. Unclear is never 'expired'."""
    if status in (404, 410):
        return "expired", f"HTTP {status}"
    if re.search(r"error(page|type)?\W*=?\W*404|/404\b|not-?found|nicht-mehr-verfuegbar|[?&]error=true", final_url.lower()):
        return "expired", "redirected to an error page"
    job_id = re.search(r"\d{5,}", url)
    if final_url and job_id and job_id.group(0) not in final_url:
        return "uncertain", "job id lost in a redirect"
    t = fold(text)
    if status in (403, 429) or status >= 500 or re.search(CHALLENGE, t):
        return "uncertain", f"HTTP {status} or a bot check"
    gone = expiry(text)
    if gone:
        return "expired", gone
    if re.search(APPLY, t):
        return "active", "apply button found"
    return ("uncertain", "short page") if len(t) < 300 else ("active", "no expiry text")


LINKEDIN_JOB = r"linkedin\.com/jobs/view/(?:[^/?#]*-)?(\d{6,})"


def check_url(url: str) -> str:
    """The page that tells whether a posting is open: LinkedIn's public one (no login wall, says "No longer accepting
    applications") for a LinkedIn job, else the posting itself."""
    jid = re.search(LINKEDIN_JOB, url or "")
    return f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{jid[1]}" if jid else url


def alive(url):
    try:
        status, page, final = net.http(check_url(url), timeout=20)
    except (urllib.error.URLError, TimeoutError) as e:
        return "uncertain", f"network: {e}"
    return classify(status, page, url, final)
