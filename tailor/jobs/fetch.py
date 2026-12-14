"""Safe public job-posting retrieval and structured page extraction."""

from __future__ import annotations

import ipaddress
import json
import re
import socket
from html.parser import HTMLParser
from typing import Callable
from urllib.parse import urljoin, urlparse

import httpx
from pydantic import BaseModel

from tailor.pipeline.extract import sanitize_jd

MAX_BYTES = 2_000_000
PLATFORMS = {
    "greenhouse.io": "greenhouse", "lever.co": "lever", "myworkdayjobs.com": "workday",
    "ashbyhq.com": "ashby", "icims.com": "icims",
}


class FetchError(RuntimeError):
    pass


class NeedsPaste(FetchError):
    pass


class FetchedPosting(BaseModel):
    text: str
    title: str = ""
    company: str = ""
    location: str = ""
    platform: str = "careers"


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.title: list[str] = []
        self.skip = 0
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript", "svg"}:
            self.skip += 1
        if tag == "title":
            self.in_title = True
        if tag in {"p", "div", "li", "br", "section", "article", "h1", "h2", "h3", "tr"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript", "svg"} and self.skip:
            self.skip -= 1
        if tag == "title":
            self.in_title = False
        if tag in {"p", "div", "li", "section", "article", "h1", "h2", "h3", "tr"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)
            if self.in_title:
                self.title.append(data)


def _validate_url(url: str, dns_check: bool) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise FetchError("Only public HTTP and HTTPS job URLs are supported.")
    if parsed.username or parsed.password:
        raise FetchError("URLs with embedded credentials are not accepted.")
    if not dns_check:
        return
    try:
        addresses = {item[4][0] for item in socket.getaddrinfo(parsed.hostname, parsed.port or 443)}
    except socket.gaierror as e:
        raise NeedsPaste("The job site could not be resolved. Paste the posting instead.") from e
    for value in addresses:
        address = ipaddress.ip_address(value)
        if not address.is_global:
            raise FetchError("Private and local network URLs are not allowed.")


def _job_dict(value) -> dict:
    if isinstance(value, dict):
        if str(value.get("@type", "")).casefold() == "jobposting":
            return value
        for child in value.values():
            found = _job_dict(child)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _job_dict(child)
            if found:
                return found
    return {}


def _location(value) -> str:
    if isinstance(value, list):
        return _location(value[0]) if value else ""
    if not isinstance(value, dict):
        return ""
    address = value.get("address", {})
    if isinstance(address, dict):
        return ", ".join(str(address.get(key, "")) for key in ("addressLocality", "addressRegion", "addressCountry")
                         if address.get(key))
    return str(address)


def parse_posting(content: str, url: str, *, platform: str = "careers") -> FetchedPosting:
    posting: dict = {}
    for match in re.finditer(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", content,
                             re.IGNORECASE | re.DOTALL):
        try:
            posting = _job_dict(json.loads(match.group(1).strip()))
        except (json.JSONDecodeError, TypeError):
            continue
        if posting:
            break
    parser = _Text()
    if content.lstrip().startswith(("{", "[")):
        try:
            posting = _job_dict(json.loads(content))
            description = str(posting.get("description", ""))
            parser.feed(description)
        except json.JSONDecodeError:
            parser.feed(content)
    else:
        parser.feed(content)
    description = str(posting.get("description", "")) if posting else ""
    body_text = "".join(parser.parts)
    if description:
        nested = _Text()
        nested.feed(description)
        description_text = "".join(nested.parts)
        text = body_text if re.sub(r"\s+", " ", description_text).strip() in re.sub(r"\s+", " ", body_text) \
            else f"{description_text}\n{body_text}"
    else:
        text = body_text
    text, _ = sanitize_jd(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    organization = posting.get("hiringOrganization", {})
    company = organization.get("name", "") if isinstance(organization, dict) else str(organization)
    title = str(posting.get("title", ""))
    if not title and parser.title:
        title = re.sub(r"\s+", " ", "".join(parser.title)).strip()
    return FetchedPosting(text=text, title=title, company=company,
                          location=_location(posting.get("jobLocation")), platform=platform)


def _playwright(url: str) -> str:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise NeedsPaste("This page needs JavaScript. Paste the job description instead.") from e
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=20_000)
            page.wait_for_timeout(1200)
            return page.content()
        finally:
            browser.close()


def fetch_posting(url: str, *, client: httpx.Client | None = None, dns_check: bool = True,
                  js_fetch: Callable[[str], str] | None = None) -> FetchedPosting:
    owns = client is None
    client = client or httpx.Client(follow_redirects=False, headers={"User-Agent": "ResumeTailor/2.0"})
    current = url
    try:
        for _ in range(4):
            _validate_url(current, dns_check)
            response = client.get(current, timeout=15)
            if response.status_code in {401, 403, 407, 429}:
                raise NeedsPaste("The job site blocked retrieval or requires login. Paste the posting instead.")
            if response.status_code in {301, 302, 303, 307, 308}:
                current = urljoin(current, response.headers["location"])
                continue
            if response.status_code != 200:
                raise FetchError(f"The job site returned HTTP {response.status_code}.")
            if len(response.content) > MAX_BYTES:
                raise FetchError("The job page is too large to process safely.")
            content = response.text
            host = urlparse(current).hostname or ""
            platform = next((name for domain, name in PLATFORMS.items() if host.endswith(domain)), "careers")
            posting = parse_posting(content, current, platform=platform)
            if len(posting.text) < 500 and "javascript" in content.casefold():
                html = (js_fetch or _playwright)(current)
                posting = parse_posting(html, current, platform=platform)
            if len(posting.text) < 40:
                raise NeedsPaste("No readable job description was found. Paste it instead.")
            if re.search(r"sign in to (view|continue)|log in to (view|continue)", posting.text, re.IGNORECASE):
                raise NeedsPaste("This job requires login. Paste the public description instead.")
            return posting
        raise FetchError("The job URL redirected too many times.")
    except httpx.HTTPError as e:
        raise NeedsPaste("The job site could not be reached. Paste the posting instead.") from e
    finally:
        if owns:
            client.close()
