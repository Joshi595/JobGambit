"""Career sites without a hiring system the app knows: a plain page whose links are job titles (or, with a
"<url>#re:<regex>" ref, every link matching the pattern), and job pages listed in a site's sitemap."""
import html
import re
import urllib.parse

from jobgambit.core import net, sources

GENERIC = {"pdf", "download", "herunterladen", "datei", "file", "kb", "mb", "mehr", "more", "details", "detail", "info", "infos",
           "weiter", "weiterlesen", "lesen", "erfahren", "read", "learn", "view", "ansehen", "hier", "here", "link", "zur", "zum", "stellenausschreibung",
           "ausschreibung", "ausschreibungstext", "seite", "seiten", "stellenanzeige", "deutsch", "english", "englisch", "engl", "de", "en", "jetzt", "bewerben", "apply", "now"}


def generic(text) -> bool:
    """A link text that is no title: "PDF", "Download (120 KB)", "mehr", "Details", a reference number, or nothing."""
    return not {w for w in re.findall(r"[^\W\d_]+", text.lower()) if len(w) > 3} - GENERIC  # "a45/26", a reference number, is no title either


TAG_END = r"""(?:[^>'"]|"[^"]*"|'[^']*')*>"""  # the end of a tag: a ">" inside an attribute value does not count


def around(body, start, end):
    """The text of the list item, table row or paragraph that a link (body[start:end]) sits in, without the link; if that
    says nothing (only "mehr" or "Ausschreibungstext (160 KB)"), the blocks around it, inner to outer (four at most)."""
    before, after = body[max(0, start - 8000):start], body[end:end + 3000]  # class-heavy markup (Freiburg) needs the room
    text = lambda a, b: " ".join(html.unescape(re.sub("<" + TAG_END, " ", a + " " + b)).split())
    best = None
    for tag in ("li", "tr", "p"):
        opened = [m.end() for m in re.finditer(rf"<{tag}\b" + TAG_END, before, re.I)]
        closed = [m.start() for m in re.finditer(rf"</{tag}\s*>", before, re.I)]
        close = re.search(rf"</{tag}\s*>", after, re.I)
        if opened and close and (not closed or closed[-1] < opened[-1]) and (not best or opened[-1] > best[0]):
            best = opened[-1], close.start()  # the innermost one still open at the link
    if best and not generic(text(before[best[0]:], after[:best[1]])):
        return text(before[best[0]:], after[:best[1]])
    stack = []  # the divs open at the link, outer to inner
    for m in re.finditer(r"<div\b" + TAG_END + r"|</div\s*>", before, re.I):
        if m[0][1] != "/":
            stack.append(m.end())
        elif stack:
            stack.pop()
    depth, ends = 0, []
    for m in re.finditer(r"<div\b" + TAG_END + r"|</div\s*>", after, re.I):
        if m[0][1] != "/":
            depth += 1
        elif depth:
            depth -= 1
        else:
            ends.append(m.start())
    found = ""
    for opened_at, closed_at in list(zip(reversed(stack), ends))[:6]:
        block = text(before[opened_at:], after[:closed_at])
        heading = re.findall(r"<h\d\b" + TAG_END + r"(.*?)</h\d\s*>", before[opened_at:], re.S | re.I)
        if heading:  # the last heading above the link in this block is the posting's title (TU Freiberg)
            title = text(heading[-1], "")
            return block if block.startswith(title) else f"{title} {block}"
        found = found or ("" if generic(block) else block)
    return found


def page(name, ref, ctx):
    """A plain career page whose links are job titles (check with source-test first): every link that reads like one.
    A ref "<url>#re:<regex>" keeps every link whose href matches the regex instead (pages full of navigation, e.g.
    universities, where many postings share a title such as "Wissenschaftliche*r Mitarbeiter*in"). Such a link that
    only says "PDF" or "Download" (universities' lists of PDF postings) takes its title from its list item or row."""
    url, _, want = ref.partition("#re:")
    status, body, final = net.http(url)
    if status != 200:
        raise RuntimeError(f"HTTP {status}")
    out, named = {}, set()
    for m in re.finditer(r'<a\b[^>]*?href="([^"#][^"]*)"[^>]*>(.*?)</a>', body, re.S | re.I):
        href, text = m.groups()
        title = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())
        link = urllib.parse.urljoin(final, html.unescape(href))
        if want:
            if not re.search(want, link):
                continue
            if link in named:  # a posting linked again: its department or reference number joins the title, "Mehr erfahren" adds nothing
                if not generic(title) and sources.clean_title(title) not in out[link]["title"]:
                    out[link]["title"] = sources.clean_title(f"{out[link]['title']}, {title}")[:200]
                    out[link]["key"] = sources.job_key(out[link]["company"], out[link]["title"])
                continue
            if generic(title):
                if link in out:  # "Jetzt bewerben" after the posting's own link: its title came first
                    continue
                text = title = around(body, m.start(), m.end())
            # A card-style link (FAU, stellenwerk): the first block is the title; a second block "Employer · Place" is
            # the employer and the location.
            blocks = [x for x in (" ".join(html.unescape(re.sub(r"<[^>]+>", " ", b)).split())
                                  for b in re.split(r"</?(?:div|p|h\d|li|br)\b[^>]*>", text, flags=re.I)) if x]
            heading = re.search(r"<h\d[^>]*>(.*?)</h\d>", text, re.S | re.I)  # a heading in the card is the title (Bremen: the deadline comes first)
            head = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", heading[1])).split()) if heading else blocks[0] if blocks else title
            if len(head) < 5:
                continue
            head = head[:200]  # a table row's whole text can be long: its start is the title
            if any(o["title"] == sources.clean_title(head) for l, o in out.items() if l != link):  # another posting's title: the Board keeps one of a kind
                last = urllib.parse.unquote(urllib.parse.urlparse(link).path.rstrip("/").rsplit("/", 1)[-1])  # told apart by the card's next line or a numbered file name
                extra = blocks[1] if len(blocks) > 1 and sources.clean_title(blocks[1]).lower() != sources.clean_title(head).lower() else last.rsplit(".", 1)[0] if "." in last and re.search(r"\d", last) else ""
                head = f"{head}, {extra}"[:200] if extra else head
            who, where = (blocks[1].split("·", 1) if len(blocks) > 1 and "·" in blocks[1] and len(blocks[1]) < 200 else (name, ""))
            out[link] = sources.job(head, who.strip(), where.strip(), link, "career site")
            if title and not generic(title):
                named.add(link)
        elif 15 <= len(title) <= 200 and re.search(r"(?i)(m/w/d|w/m/d|\(all genders\)|engineer|manager|developer|scientist|mitarbeiter|"
                                    r"ingenieur|entwickler|nurse|assistant|specialist|analyst|research|praktik|werkstud|intern)", title):
            out[title] = sources.job(title, name, "", link, "career site")
    return list(out.values())


JOB_PATH = re.compile(r"/(?:jobs?|careers?|karriere|stellen\w*|jobpostings?|job-postings?|positions?|vacanc\w*|openings?|"
                      r"stellenangebote|offene-stellen)/[^/?#]+/?$", re.I)  # a job page's address, in a sitemap


def sitemap_links(url, follow=10) -> list[str]:
    """Every page address in a sitemap; an index's child sitemaps are read too (at most follow of them)."""
    links, todo, i = [], [url], 0
    while i < min(len(todo), follow + 1):
        sm, i = todo[i], i + 1
        status, body, _ = net.http(sm)
        if status != 200:
            if i == 1:
                raise RuntimeError(f"HTTP {status}")
            continue
        locs = [html.unescape(x) for x in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body)]
        (todo if "<sitemapindex" in body else links).extend(locs)
    return links


def sitemap(name, ref, ctx):
    """A career site with no hiring system whose job pages are listed in its sitemap (Wix, Webflow, WordPress sites of
    small firms: Spleenlab). ref "<sitemap url>#re:<regex the job pages match>". Each page (60 at most) gives its title
    from its JobPosting data, else its <h1>, else og:title; its text and date from the JobPosting data."""
    from jobgambit.core import posting
    url, _, want = ref.partition("#re:")
    out = []
    for link in list(dict.fromkeys(l for l in sitemap_links(url) if re.search(want, l)))[:60]:
        status, body, _ = net.http(link)
        if status != 200:
            continue
        jp = posting.job_posting(body)
        f = posting.from_jsonld(jp) if jp else {}
        h1 = re.search(r"<h1\b[^>]*>(.*?)</h1>", body, re.S | re.I)
        og = re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"', body, re.I)
        title = f.get("title") or (" ".join(html.unescape(re.sub(r"<[^>]+>", " ", h1[1])).split()) if h1 else "") or (html.unescape(og[1]) if og else "")
        if title:
            out.append(sources.job(title, name, f.get("location", ""), link, "career site", f.get("posted", ""), desc=f.get("description", "")))
    return out
