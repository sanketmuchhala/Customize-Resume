"""Exercise every UI screen in Chromium and save sanitized screenshots."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import replace

import httpx
import uvicorn
from playwright.sync_api import sync_playwright

from tailor import ROOT
from tailor.api import create_app
from tailor.config import load_settings
from tailor.importer.docx_import import import_docx
from tailor.llm.base import CachedLLM
from tailor.llm.fake import FakeProvider
from tailor.store import Store
from tests.fixtures.build_docx import build
from tests.fixtures.jds import CLEAN_JD


def _settle(page) -> None:
    """Scroll to the top so the sticky header is captured in place, and let transient toasts clear."""
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(300)
    page.wait_for_function("!document.querySelector('.toast')", timeout=10_000)


def main() -> int:
    base = load_settings()
    work = ROOT / "data" / "quality" / "browser"
    work.mkdir(parents=True, exist_ok=True)
    docx = build(work / "master.docx")
    settings = replace(base, master_docx=docx, master_json=work / "master_resume.json",
                       runs_dir=work / "runs", cache_dir=work / "cache",
                       database_path=work / "tailor.db", worker_enabled=False)
    master = import_docx(docx, settings.lexicon(), settings.lint_rules()).master
    Store(settings.master_json, settings.runs_dir).save_master(master, from_import=True)
    target_id = None

    def rewrite(step, messages):
        items = json.loads(messages[1]["content"])["bullets"]
        return {"bullets": [{"id": item["id"], "text": item["text"]} for item in items]}

    def structured(step, messages):
        return {"operations": [{"op": "rewrite_bullet", "source_id": target_id, "text": master.all_bullets()[target_id].text}]}

    provider = FakeProvider({
        "extract": {"tools": ["Splunk", "Python"], "skills": ["incident triage"]},
        "rewrite": rewrite,
        "skill-placement": {"placements": []},
        "structured-edit": structured,
    })
    app = create_app(settings, llm_factory=lambda s: CachedLLM(provider, None))
    config = uvicorn.Config(app, host="127.0.0.1", port=8766, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    errors = []
    manifest = []
    try:
        for _ in range(50):
            try:
                httpx.get("http://127.0.0.1:8766/api/status", timeout=0.2)
                break
            except httpx.HTTPError:
                time.sleep(0.1)
        created = httpx.post("http://127.0.0.1:8766/api/jobs", json={
            "jd": CLEAN_JD, "company": "Acme Pay", "role_title": "SOC Analyst",
        }).json()[0]
        run_id = created["run_id"]
        app.state.job_worker.drain()
        target_id = app.state.editor.store.load_run(run_id)[0].bullets[0].source_id
        exported = httpx.post(f"http://127.0.0.1:8766/api/runs/{run_id}/export")
        assert exported.status_code == 200, exported.text

        routes = [
            ("master", "#/master"), ("skills", "#/skills"), ("new", "#/new"),
            ("jobs", "#/jobs"), ("history", "#/history"),
            ("fit", f"#/run/{run_id}/fit"), ("review", f"#/run/{run_id}/review"),
            ("export", f"#/run/{run_id}/export"),
        ]
        with sync_playwright() as runtime:
            browser = runtime.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            page.on("pageerror", lambda error: errors.append(str(error)))
            for name, route in routes:
                page.goto(f"http://127.0.0.1:8766/ui/{route}")
                page.wait_for_timeout(600)
                if name == "export":
                    hotspots = page.locator(".edit-hotspot").count()
                    assert hotspots > 0, "No inline PDF editing hotspots"
                    page.locator(".edit-hotspot").first.click()
                    page.get_by_text("Preview change", exact=True).click()
                    page.get_by_text("Preview of your change", exact=True).wait_for()
                    page.get_by_role("button", name="Apply", exact=True).click()
                    page.wait_for_timeout(700)
                    page.get_by_role("button", name="Propose change", exact=True).scroll_into_view_if_needed()
                    page.locator("textarea[name=message]").fill("Keep the first bullet concise")
                    page.get_by_role("button", name="Propose change", exact=True).click()
                    page.get_by_text("Preview of your change", exact=True).wait_for()
                    page.get_by_role("button", name="Apply", exact=True).click()
                    page.get_by_role("button", name="Applying").wait_for(state="detached")
                _settle(page)
                assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth"), name
                path = ROOT / "docs" / "screenshots" / f"{name}.png"
                path.parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(path), full_page=True)
                manifest.append({"file": path.name, "route": route, "data": "synthetic", "viewport": "1440x1000"})
            page.set_viewport_size({"width": 320, "height": 900})
            page.goto(f"http://127.0.0.1:8766/ui/#/run/{run_id}/export")
            page.wait_for_timeout(500)
            _settle(page)
            assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
            path = ROOT / "docs" / "screenshots" / "export-mobile.png"
            page.screenshot(path=str(path), full_page=True)
            manifest.append({"file": path.name, "route": f"#/run/{run_id}/export", "data": "synthetic", "viewport": "320x900"})
            browser.close()
        (ROOT / "docs" / "screenshots" / "manifest.json").write_text(json.dumps(manifest, indent=2))
        assert not errors, errors
        print(f"Browser review passed: {len(manifest)} screenshots, inline edit and chat approval exercised")
        return 0
    finally:
        server.should_exit = True
        thread.join(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
