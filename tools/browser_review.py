"""Open every screen in Chromium with a demo resume and check it.

Run from the repo root:  uv run python -m tools.browser_review [--docs]

Fails on a JavaScript error, a server error (5xx), or a page wider than the
window. Screenshots go to data/quality/browser/ (git-ignored); with --docs they
replace the README pictures in docs/screenshots/. Only the synthetic resume from
tests/fixtures and a fake model are used: no real resume, no API key, no network.

Adapted from the browser review on Sanket's v2 (main).
"""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path

import httpx
import uvicorn
from playwright.sync_api import sync_playwright

from tailor import ROOT
from tailor.api import create_app
from tailor.config import load_settings
from tailor.llm.base import CachedLLM
from tailor.llm.fake import FakeProvider
from tests.fixtures.build_docx import build
from tests.fixtures.jds import CLEAN_JD

PORT = 8767
BASE = f"http://127.0.0.1:{PORT}"


def _extract(step, messages):
    return {"tools": ["Splunk", "Python", "Kubernetes"], "skills": ["incident triage"],
            "frameworks": ["PCI DSS"], "industry": "fintech"}


def _rewrite(step, messages):
    items = json.loads(messages[1]["content"])["bullets"]
    return {"bullets": [{"id": b["id"], "text": b["text"]} for b in items]}


def _settle(page) -> None:
    """Top of the page, toasts gone, so the sticky header is captured in place."""
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(300)
    page.wait_for_function("!document.querySelector('.toast')", timeout=10_000)


_WIDEST = """(() => { const w = document.documentElement.clientWidth;
  return [...document.querySelectorAll('body *')].filter(e => e.getBoundingClientRect().right > w + 1)
    .filter(e => !e.parentElement || e.parentElement.getBoundingClientRect().right <= w + 1)
    .slice(0, 6).map(e => e.tagName.toLowerCase() + (e.className ? '.' + String(e.className).split(' ').join('.') : '')
      + ' right=' + Math.round(e.getBoundingClientRect().right)).join('; '); })()"""


def _fits(page) -> bool:
    return page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")


def main(argv: list[str]) -> int:
    to_docs = "--docs" in argv
    out_dir = ROOT / "docs" / "screenshots" if to_docs else ROOT / "data" / "quality" / "browser"
    out_dir.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="tailor-browser-"))
    docx = build(work / "data" / "master" / "Master.docx")
    settings = replace(load_settings(), master_docx=docx,
                       master_json=work / "data" / "master" / "master_resume.json",
                       runs_dir=work / "data" / "runs", cache_dir=work / "data" / "cache",
                       db_path=work / "data" / "tailor.db")
    provider = FakeProvider({"extract": _extract, "rewrite": _rewrite})
    app = create_app(settings, llm_factory=lambda s: CachedLLM(provider, s.cache_dir))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    problems: list[str] = []
    shots: list[dict] = []
    try:
        for _ in range(100):
            try:
                httpx.get(f"{BASE}/api/status", timeout=0.2)
                break
            except httpx.HTTPError:
                time.sleep(0.1)
        with httpx.Client(base_url=BASE, timeout=300) as c:
            for path in ("/api/master/import", "/api/master/accept-draft"):
                r = c.post(path)
                assert r.status_code == 200, f"{path}: {r.text}"
            run = c.post("/api/runs", json={"jd": CLEAN_JD, "company": "Acme Pay", "role_title": "SOC Analyst"})
            assert run.status_code == 200, run.text
            run_id = run.json()["run_id"]
            for step in ("rewrite", "export"):
                r = c.post(f"/api/runs/{run_id}/{step}")
                assert r.status_code == 200, f"{step}: {r.text}"

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1400, "height": 950})
            page.on("pageerror", lambda e: problems.append(f"JavaScript error: {e}"))
            page.on("response", lambda r: problems.append(f"{r.status} from {r.url}") if r.status >= 500 else None)

            def shot(name: str, route: str) -> None:
                _settle(page)
                if not _fits(page):
                    problems.append(f"{name}: page is wider than the window; widest: " + page.evaluate(_WIDEST))
                page.screenshot(path=str(out_dir / f"{name}.png"), full_page=True)
                size = page.viewport_size
                shots.append({"file": f"{name}.png", "route": route, "data": "synthetic",
                              "viewport": f"{size['width']}x{size['height']}"})

            screens = [("master", "#/master"), ("skills", "#/skills"), ("new", "#/new"),
                       ("jobs", "#/jobs"), ("history", "#/history"),
                       ("fit", f"#/run/{run_id}/fit"), ("review", f"#/run/{run_id}/review")]
            for name, route in screens:
                page.goto(f"{BASE}/ui/{route}")
                page.wait_for_load_state("networkidle")
                shot(name, route)

            export = f"#/run/{run_id}/export"
            page.goto(f"{BASE}/ui/{export}")
            page.wait_for_load_state("networkidle")
            shot("export", export)
            for label in ("Chat", "History", "Download and audit", "Edit"):
                page.locator("button.tab", has_text=label).first.click()
                page.wait_for_load_state("networkidle")
                if not _fits(page):
                    problems.append(f"export, {label} tab: page is wider than the window")
                if label == "Download and audit":
                    # Layer A and Layer C cards load after the tab draws.
                    page.wait_for_selector(".score-card .pill", timeout=30000)
                    page.locator("details.rawtext summary").first.click()
                    shot("export-audit", export)

            page.locator("#themeToggle").click()
            page.wait_for_timeout(300)
            shot("export-dark", export)
            page.locator("#themeToggle").click()

            page.set_viewport_size({"width": 390, "height": 900})
            page.goto(f"{BASE}/ui/{export}")
            page.wait_for_load_state("networkidle")
            shot("export-mobile", export)
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)

    (out_dir / "manifest.json").write_text(json.dumps(shots, indent=2), encoding="utf-8")
    if problems:
        print("Browser review FAILED:")
        for p in problems:
            print("  -", p)
        return 1
    print(f"Browser review passed: {len(shots)} screenshots in {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
