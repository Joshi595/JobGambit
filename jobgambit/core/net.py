"""Fetching pages for the readers: public addresses only (no redirect into the local network), a browser's name,
StepStone through a browser-like client, JSON, and HTML to plain text. Tests replace net.http."""
import gzip
import html
import ipaddress
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from http.client import HTTPException

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
# Sites whose bot shield stalls any client that doesn't connect like a browser, whatever its User-Agent
# (StepStone's job pages since 2026-10: every request hung until the timeout). These go through curl_cffi as Chrome.
BROWSER_ONLY = re.compile(r"^https?://([^/]+\.)?stepstone\.", re.I)


# ---------------------------------------------------------------- http + text
def web(url) -> str:
    """The link if it is a web link (http/https), else "". Links come from other people's pages: a javascript: link
    shown on the Board would run inside JobGambit when clicked, a file: link would read this computer's files."""
    url = str(url or "").strip()
    return url if re.match(r"https?://", url, re.I) else ""


def public(url) -> bool:
    """A web link to the internet, not to this computer or the local network (router, other local apps).
    ponytail: checks the name once before the request; a DNS-rebinding host could still answer differently next time."""
    host = urllib.parse.urlsplit(web(url)).hostname
    if not host:
        return False
    try:
        addrs = {a[4][0] for a in socket.getaddrinfo(host, None)}
    except (socket.gaierror, UnicodeError):
        return True  # unresolvable here (e.g. only a proxy knows the name): the request itself will fail or go via the proxy
    return all(ipaddress.ip_address(a.split("%")[0]).is_global for a in addrs)


class _PublicRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect is followed only to another public web link."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not public(newurl):
            raise urllib.error.URLError(f"redirect to a non-public address refused: {newurl[:80]}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OPENER = urllib.request.build_opener(_PublicRedirects)


def http(url, data=None, headers=None, timeout=25):
    h = {"User-Agent": UA, "Accept-Language": "en,de;q=0.8", "Accept-Encoding": "gzip", **(headers or {})}
    url = urllib.parse.quote(url, safe="%/:=&?~#+!$,;'@()*[]")
    if BROWSER_ONLY.match(url):
        from curl_cffi import requests as browser
        h = {k: v for k, v in h.items() if k not in ("User-Agent", "Accept-Encoding")}  # its own, matching Chrome's
        try:
            r = browser.request("POST" if data is not None else "GET", url, json=data, headers=h, timeout=timeout, impersonate="chrome")
        except Exception:  # slow or unreachable: no answer, never a crash
            return 0, "", url
        # ponytail: checks where the redirects ended, not each hop; the answer from a private address is never used
        return (r.status_code, r.text, r.url) if public(r.url) else (0, "", url)
    if not public(url):  # file:, ftp:, this computer, the local network: never fetched
        return 0, "", url
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None, headers=h)
    try:
        with OPENER.open(req, timeout=timeout) as r:
            body = r.read()
            body = gzip.decompress(body) if "gzip" in (r.headers.get("Content-Encoding") or "") else body
            return r.status, body.decode("utf-8", "replace"), r.url
    except urllib.error.HTTPError as e:
        return e.code, "", url
    # slow, unreachable or cut off mid-answer (IncompleteRead): no answer, never a crash
    except (urllib.error.URLError, TimeoutError, ConnectionError, HTTPException):
        return 0, "", url


def get_json(url, data=None, headers=None):
    status, body, _ = http(url, data=data, headers={"accept": "application/json",
                                                    **({"content-type": "application/json"} if data else {}), **(headers or {})})
    if status != 200:
        raise RuntimeError(f"HTTP {status}")
    return json.loads(body)


def plain(text):
    """Markup as readable text with paragraphs and bullets."""
    text = re.sub(r"(?is)<(script|style|nav|header|footer)\b.*?</\1>", " ", str(text or ""))
    text = re.sub(r"(?i)<li\b[^>]*>", "\n• ", text)
    text = re.sub(r"(?i)<(br|/?p|/?div|/?h\d|/?ul|/?ol|/li|/?tr)\b[^>]*>", "\n", text)
    lines = (" ".join(line.split()) for line in html.unescape(re.sub(r"<[^>]+>", " ", text)).splitlines())
    return "\n".join(line for line in lines if line.strip("• "))
