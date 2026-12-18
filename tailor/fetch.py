"""Step 0: turn a job link into job-description text.

The fetched page is untrusted, exactly like a pasted JD: its text goes only to
the extraction step (which strips hidden markup again and keeps only short
terms the JD really contains). Nothing fetched is ever sent with your resume.

Order of attempts:

1. Known job boards through their public JSON APIs: Greenhouse, Lever, Ashby,
   Workday, SmartRecruiters.
2. The page itself (httpx): a schema.org JobPosting block if it has one, else the
   main visible text. Hidden elements are dropped.
3. If that finds too little (a page built by JavaScript), the page is rendered in
   your installed Chrome through Playwright and read again.

Sites that need you to sign in (LinkedIn, Indeed, Glassdoor) and pages that
block automated visits are marked "needs paste": copy the posting text in by
hand. No login is ever attempted.
"""

from __future__ import annotations

import html as htmllib
import ipaddress
import json
import re
from dataclasses import dataclass
from typing import Callable, Literal
from urllib.parse import parse_qs, urlparse

import httpx
import lxml.html

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0 Safari/537.36")
MIN_TEXT = 400  # characters; less than this is not a job description
MAX_BYTES = 3_000_000
MAX_TEXT = 60_000
TIMEOUT = 20.0

# Sites that show postings only to signed-in visitors, or block automated visits.
SIGN_IN_SITES = {
    "linkedin.com": "LinkedIn", "indeed.com": "Indeed", "glassdoor.com": "Glassdoor",
    "ziprecruiter.com": "ZipRecruiter", "wellfound.com": "Wellfound", "handshake.com": "Handshake",
    "joinhandshake.com": "Handshake",
}
_JOB_WORDS = re.compile(r"\b(responsibilit|requirement|qualification|experience|skills|duties|about the role|"
                        r"what you('ll| will)|who you are)", re.IGNORECASE)
_SIGN_IN_WORDS = re.compile(r"\b(sign in|log in|login|create an account|join now) to (view|see|apply|continue)",
                            re.IGNORECASE)


@dataclass
class Fetched:
    url: str
    status: Literal["ok", "needs_paste"]
    text: str = ""
    title: str = ""
    company: str = ""
    location: str = ""
    source: str = ""  # greenhouse, lever, ashby, workday, smartrecruiters, jsonld, page, browser
    reason: str = ""  # why it needs pasting


Renderer = Callable[[str], tuple[str, str]]  # url -> (final url, html)


# ---------- helpers ----------


def _label(text: object, n: int = 120) -> str:
    """A short single-line label (title, company, location) from untrusted text."""
    if not isinstance(text, str):
        return ""
    return re.sub(r"[\x00-\x1f\x7f\s]+", " ", htmllib.unescape(text)).strip()[:n]


def _pretty_slug(slug: str) -> str:
    return " ".join(w.capitalize() for w in re.split(r"[-_]+", slug) if w)


def check_url(url: str) -> str | None:
    """None if the link can be fetched, else the reason it cannot."""
    try:
        u = urlparse(url.strip())
    except ValueError:
        return "That is not a valid link."
    if u.scheme not in ("http", "https") or not u.hostname:
        return "Only http and https links can be fetched."
    host = u.hostname.lower()
    if host == "localhost" or host.endswith((".local", ".internal", ".localhost")):
        return "Links to this computer or a local network are not fetched."
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return "Links to this computer or a local network are not fetched."
    except ValueError:
        pass
    return None


class BlockedLink(httpx.RequestError):
    """A request (often a redirect) to an address that is never fetched."""


def _guard(request: httpx.Request) -> None:
    """Runs before every request, redirects included, so a local address is never contacted."""
    if (why := check_url(str(request.url))) is not None:
        raise BlockedLink(why, request=request)


def _sign_in_site(host: str) -> str | None:
    host = host.lower()
    for domain, name in SIGN_IN_SITES.items():
        if host == domain or host.endswith("." + domain):
            return name
    return None


_BLOCKS = ("p", "div", "section", "article", "main", "br", "h1", "h2", "h3", "h4", "h5", "h6", "tr",
           "ul", "ol", "table", "header", "blockquote", "dd", "dt")
_DROP = ("script", "style", "noscript", "template", "svg", "iframe", "head", "nav", "footer", "button",
         "select", "option", "form", "dialog")
_HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0", re.IGNORECASE)


def _parse(html: str):
    try:
        return lxml.html.fromstring(html)
    except (ValueError, lxml.etree.ParserError):
        return None


def html_to_text(html_or_el) -> str:
    """Visible text with paragraph and list breaks. Hidden elements are dropped."""
    doc = _parse(html_or_el) if isinstance(html_or_el, str) else html_or_el
    if doc is None:
        return ""
    for el in list(doc.iter()):
        if not isinstance(el.tag, str):
            continue
        hidden = (el.tag in _DROP or el.get("hidden") is not None or el.get("aria-hidden") == "true"
                  or _HIDDEN_STYLE.search(el.get("style") or "") or el.get("type") == "hidden")
        if hidden and el.getparent() is not None:
            el.drop_tree()
    for el in doc.iter():
        if not isinstance(el.tag, str):
            continue
        if el.tag == "li":
            el.text = "\n- " + (el.text or "")
        elif el.tag in _BLOCKS:
            el.tail = "\n" + (el.tail or "")
            if el.tag != "br":
                el.text = "\n" + (el.text or "")
    text = doc.text_content()
    lines = [re.sub(r"[ \t ]+", " ", ln).strip() for ln in text.splitlines()]
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return out[:MAX_TEXT]


def _compose(title: str, company: str, location: str, body: str, setup: str = "") -> str:
    head = [x for x in (title, company) if x]
    if location or setup:
        head.append("Location: " + ", ".join(x for x in (location, setup) if x))
    return ("\n".join(head) + "\n\n" + body).strip()[:MAX_TEXT]


def _ok(url: str, source: str, title: str, company: str, location: str, body: str, setup: str = "") -> Fetched:
    title, company, location = _label(title), _label(company, 80), _label(location, 80)
    text = _compose(title, company, location, body, setup)
    if len(body) < MIN_TEXT // 2:
        return Fetched(url, "needs_paste", title=title, company=company, location=location, source=source,
                       reason="The posting was found but its description is nearly empty. Paste it instead.")
    return Fetched(url, "ok", text=text, title=title, company=company, location=location, source=source)


# ---------- job boards with public APIs ----------


def _get_json(client: httpx.Client, url: str) -> object:
    r = client.get(url, headers={"Accept": "application/json"})
    r.raise_for_status()
    return r.json()


def _greenhouse(client: httpx.Client, url: str, board: str, job_id: str) -> Fetched:
    data = _get_json(client, f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}")
    company = data.get("company_name") or ""
    if not company:
        try:
            company = _get_json(client, f"https://boards-api.greenhouse.io/v1/boards/{board}").get("name", "")
        except (httpx.HTTPError, ValueError, AttributeError):
            company = _pretty_slug(board)
    body = html_to_text(htmllib.unescape(data.get("content") or ""))
    return _ok(url, "greenhouse", data.get("title", ""), company, (data.get("location") or {}).get("name", ""), body)


def _lever(client: httpx.Client, url: str, host: str, company: str, job_id: str) -> Fetched:
    api = "api.eu.lever.co" if ".eu." in host else "api.lever.co"
    data = _get_json(client, f"https://{api}/v0/postings/{company}/{job_id}")
    parts = [data.get("descriptionPlain") or html_to_text(data.get("description") or "")]
    for lst in data.get("lists") or []:
        parts.append(f"{lst.get('text', '')}\n{html_to_text(lst.get('content') or '')}")
    parts.append(data.get("additionalPlain") or "")
    cats = data.get("categories") or {}
    setup = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "On-site"}.get(data.get("workplaceType") or "", "")
    return _ok(url, "lever", data.get("text", ""), _pretty_slug(company), cats.get("location", ""),
               "\n\n".join(p for p in parts if p), setup)


def _ashby(client: httpx.Client, url: str, org: str, job_id: str) -> Fetched:
    data = _get_json(client, f"https://api.ashbyhq.com/posting-api/job-board/{org}")
    job = next((j for j in data.get("jobs", []) if j.get("id") == job_id), None)
    if job is None:
        return Fetched(url, "needs_paste", source="ashby", reason="That job is no longer on the company's job board.")
    body = job.get("descriptionPlain") or html_to_text(job.get("descriptionHtml") or "")
    setup = {"Remote": "Remote", "Hybrid": "Hybrid", "OnSite": "On-site"}.get(job.get("workplaceType") or "", "")
    if not setup and job.get("isRemote"):
        setup = "Remote"
    return _ok(url, "ashby", job.get("title", ""), _pretty_slug(org), job.get("location", ""), body, setup)


def _workday(client: httpx.Client, url: str, host: str, path: str) -> Fetched | None:
    segs = [s for s in path.split("/") if s]
    if segs and re.fullmatch(r"[a-z]{2}-[A-Z]{2}", segs[0]):
        segs = segs[1:]
    if len(segs) < 3 or "job" not in segs[1:]:
        return None
    site = segs[0]
    rest = "/".join(segs[segs.index("job", 1):])
    tenant = host.split(".")[0]
    data = _get_json(client, f"https://{host}/wday/cxs/{tenant}/{site}/{rest}")
    info = data.get("jobPostingInfo") or {}
    company = (data.get("hiringOrganization") or {}).get("name") or _pretty_slug(tenant)
    company = re.sub(r"^[A-Z]{2}\d{2,}\s+", "", company)  # Workday entity codes, e.g. "IL00 Mellanox ..."
    setup = info.get("remoteType") or ""
    return _ok(url, "workday", info.get("title", ""), company, info.get("location", ""),
               html_to_text(info.get("jobDescription") or ""), setup)


def _smartrecruiters(client: httpx.Client, url: str, company: str, job_id: str) -> Fetched:
    data = _get_json(client, f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{job_id}")
    sections = (data.get("jobAd") or {}).get("sections") or {}
    parts = []
    for key in ("companyDescription", "jobDescription", "qualifications", "additionalInformation"):
        sec = sections.get(key) or {}
        if sec.get("text"):
            parts.append(f"{sec.get('title', '')}\n{html_to_text(sec['text'])}")
    loc = data.get("location") or {}
    where = ", ".join(x for x in (loc.get("city"), loc.get("region")) if x)
    return _ok(url, "smartrecruiters", data.get("name", ""), (data.get("company") or {}).get("name", ""), where,
               "\n\n".join(parts), "Remote" if loc.get("remote") else "")


def _board(client: httpx.Client, url: str) -> Fetched | None:
    """A known job board's API, or None when the link is not one of them."""
    u = urlparse(url)
    host, segs = (u.hostname or "").lower(), [s for s in u.path.split("/") if s]
    if host.endswith("greenhouse.io"):
        q = parse_qs(u.query)
        if "for" in q and "token" in q:  # embedded application frame
            return _greenhouse(client, url, q["for"][0], q["token"][0])
        if len(segs) >= 3 and segs[1] == "jobs" and segs[2].isdigit():
            return _greenhouse(client, url, segs[0], segs[2])
    if host.endswith("lever.co") and host.startswith("jobs.") and len(segs) >= 2:
        return _lever(client, url, host, segs[0], segs[1])
    if host == "jobs.ashbyhq.com" and len(segs) >= 2:
        return _ashby(client, url, segs[0], segs[1])
    if host.endswith(".myworkdayjobs.com"):
        return _workday(client, url, host, u.path)
    if host in ("jobs.smartrecruiters.com", "careers.smartrecruiters.com") and len(segs) >= 2:
        return _smartrecruiters(client, url, segs[0], segs[1].split("-")[0])
    return None


# ---------- any other page ----------


def _jsonld_posting(doc) -> dict | None:
    for script in doc.xpath('//script[@type="application/ld+json"]'):
        try:
            data = json.loads(script.text_content() or "")
        except ValueError:
            continue
        stack = [data]
        while stack:
            item = stack.pop()
            if isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, dict):
                kind = item.get("@type")
                if kind == "JobPosting" or (isinstance(kind, list) and "JobPosting" in kind):
                    return item
                stack.extend(v for k, v in item.items() if k == "@graph")
    return None


def _jsonld_location(posting: dict) -> tuple[str, str]:
    setup = "Remote" if posting.get("jobLocationType") == "TELECOMMUTE" else ""
    locs = posting.get("jobLocation")
    locs = locs if isinstance(locs, list) else [locs]
    names = []
    for loc in locs:
        addr = (loc or {}).get("address") if isinstance(loc, dict) else None
        if isinstance(addr, dict):
            names.append(", ".join(x for x in (addr.get("addressLocality"), addr.get("addressRegion")) if x))
        elif isinstance(addr, str):
            names.append(addr)
    return "; ".join(n for n in names if n), setup


def _meta(doc, prop: str) -> str:
    hits = doc.xpath(f'//meta[@property="{prop}" or @name="{prop}"]/@content')
    return hits[0] if hits else ""


def _main_text(doc) -> str:
    candidates = doc.xpath('//main | //article | //*[@role="main"] | //*[contains(@id, "job") and '
                           'contains(@id, "desc")] | //*[contains(@class, "job-description") or '
                           'contains(@class, "jobDescription") or contains(@class, "job_description") or '
                           'contains(@class, "posting")]')
    texts = [html_to_text(c) for c in candidates]
    best = max(texts, key=len, default="")
    if len(best) >= MIN_TEXT:
        return best
    body = doc.find("body")
    return html_to_text(body if body is not None else doc)


def _from_page(url: str, html: str, source: str) -> Fetched | None:
    """Read a job posting from page HTML. None when the page holds too little."""
    doc = _parse(html)
    if doc is None:
        return None
    posting = _jsonld_posting(doc)
    if posting:
        body = html_to_text(htmllib.unescape(str(posting.get("description") or "")))
        if len(body) >= MIN_TEXT // 2:
            org = posting.get("hiringOrganization")
            company = org.get("name", "") if isinstance(org, dict) else (org if isinstance(org, str) else "")
            where, setup = _jsonld_location(posting)
            return _ok(url, "jsonld" if source == "page" else source, str(posting.get("title") or ""),
                       company or _meta(doc, "og:site_name"), where, body, setup)
    if doc.xpath('//input[@type="password"]'):
        return Fetched(url, "needs_paste", source=source,
                       reason="The link opens a sign-in page. Paste the posting instead.")
    body = _main_text(doc)
    if len(body) < MIN_TEXT or not _JOB_WORDS.search(body):
        if _SIGN_IN_WORDS.search(body):
            return Fetched(url, "needs_paste", source=source,
                           reason="The posting is only shown after signing in. Paste it instead.")
        return None
    title = _meta(doc, "og:title") or (doc.findtext(".//title") or "")
    return _ok(url, source, title, _meta(doc, "og:site_name"), "", body)


def render_with_chrome(url: str, timeout_ms: int = 30000) -> tuple[str, str]:
    """Render a page in your installed Chrome (headless) and return (final url, html)."""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome", headless=True)
        except PlaywrightError:
            browser = p.chromium.launch(headless=True)  # Playwright's own browser, if installed
        try:
            page = browser.new_page(user_agent=USER_AGENT)
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            try:
                page.wait_for_load_state("networkidle", timeout=8000)
            except PlaywrightError:
                pass
            return page.url, page.content()
        finally:
            browser.close()


def fetch_job(url: str, client: httpx.Client | None = None, renderer: Renderer | None = render_with_chrome) -> Fetched:
    """Fetch one job link. Never raises for a bad page: it returns needs_paste with a reason."""
    url = url.strip()
    if (why := check_url(url)) is not None:
        return Fetched(url, "needs_paste", reason=why)
    host = (urlparse(url).hostname or "").lower()
    if (site := _sign_in_site(host)) is not None:
        return Fetched(url, "needs_paste", source=site.lower(),
                       reason=f"{site} shows postings only to signed-in visitors. Paste the posting text instead.")
    own = client is None
    client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=True,
                                    headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"})
    if _guard not in client.event_hooks["request"]:
        client.event_hooks["request"] = [*client.event_hooks["request"], _guard]
    try:
        try:
            got = _board(client, url)
            if got is not None:
                return got
        except BlockedLink as e:
            return Fetched(url, "needs_paste", reason=f"The link redirects somewhere that is not fetched: {e}")
        except (httpx.HTTPError, ValueError, KeyError, AttributeError, TypeError):
            pass  # the API changed or refused; fall back to the page itself

        blocked = ""
        try:
            r = client.get(url)
            final = str(r.url)
            if (why := check_url(final)) is not None:
                return Fetched(url, "needs_paste", reason=why)
            if (site := _sign_in_site(urlparse(final).hostname or "")) is not None:
                return Fetched(url, "needs_paste", reason=f"The link leads to {site}, which needs signing in.")
            if re.search(r"/(login|signin|sign-in|auth|sso)\b", urlparse(final).path, re.IGNORECASE):
                return Fetched(url, "needs_paste", reason="The link opens a sign-in page. Paste the posting instead.")
            if r.status_code in (401, 407):
                return Fetched(url, "needs_paste", reason="The page needs signing in. Paste the posting instead.")
            if r.status_code in (403, 429, 503):
                blocked = f"The site refused automated visits (HTTP {r.status_code})."
            elif r.status_code >= 400:
                return Fetched(url, "needs_paste", reason=f"The page could not be loaded (HTTP {r.status_code}). "
                                                          "Check the link or paste the posting.")
            elif len(r.content) > MAX_BYTES:
                return Fetched(url, "needs_paste", reason="The page is too large to read. Paste the posting instead.")
            else:
                got = _from_page(url, r.text, "page")
                if got is not None:
                    return got
        except BlockedLink as e:
            return Fetched(url, "needs_paste", reason=f"The link redirects somewhere that is not fetched: {e}")
        except httpx.HTTPError as e:
            blocked = f"The page could not be reached ({type(e).__name__})."

        if renderer is not None:
            try:
                final, html = renderer(url)
                if check_url(final) is None and len(html) <= MAX_BYTES * 3:
                    got = _from_page(url, html, "browser")
                    if got is not None:
                        return got
            except Exception as e:  # noqa: BLE001 - a browser failure must not stop the batch
                blocked = blocked or f"The page needs a browser and Chrome could not load it ({type(e).__name__})."
        return Fetched(url, "needs_paste",
                       reason=(blocked + " Paste the posting instead.") if blocked else
                       "No job description was found on that page. Paste the posting instead.")
    finally:
        if own:
            client.close()
